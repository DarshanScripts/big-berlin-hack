from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator, Awaitable, Callable

from app.store import settings

VONAGE_PCM_CHUNK_BYTES = 640
GRADIUM_STT_CHUNK_BYTES = VONAGE_PCM_CHUNK_BYTES * 4
TURN_SILENCE_STEPS = 6
log = logging.getLogger(__name__)


class GradiumSpeechAdapter:
    @property
    def is_configured(self) -> bool:
        return bool(settings.gradium_api_key)

    async def synthesize_pcm16k_chunks(self, text: str) -> AsyncIterator[bytes]:
        if not text.strip():
            return
        if not self.is_configured:
            yield bytes(VONAGE_PCM_CHUNK_BYTES)
            return
        try:
            import gradium

            client = gradium.GradiumClient(api_key=settings.gradium_api_key)
            setup: dict[str, object] = {"output_format": "pcm_16000"}
            if settings.gradium_voice_id:
                setup["voice_id"] = settings.gradium_voice_id
            stream = await client.tts_stream(setup, text)
            buf = bytearray()
            async for chunk in stream.iter_bytes():
                buf.extend(chunk)
                while len(buf) >= VONAGE_PCM_CHUNK_BYTES:
                    frame = bytes(buf[:VONAGE_PCM_CHUNK_BYTES])
                    del buf[:VONAGE_PCM_CHUNK_BYTES]
                    yield frame
            if buf:
                buf.extend(bytes(VONAGE_PCM_CHUNK_BYTES - len(buf)))
                yield bytes(buf)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Gradium TTS stream error: %s", exc)
            return

    async def run_stt_stream(
        self,
        audio_queue: asyncio.Queue[bytes | None],
        on_segment: Callable[[str, bool], Awaitable[None]],
        *,
        language: str | None = None,
    ) -> None:
        if not self.is_configured:
            while True:
                item = await audio_queue.get()
                if item is None:
                    return
        try:
            import gradium

            client = gradium.GradiumClient(api_key=settings.gradium_api_key)
            async with client.stt_realtime(
                model_name="default",
                input_format="pcm_16000",
                json_config={"language": language or settings.gradium_language or "en"},
            ) as stream:
                segments: asyncio.Queue[tuple[str, bool] | None] = asyncio.Queue()

                async def send_audio() -> None:
                    buffer = bytearray()
                    while (chunk := await audio_queue.get()) is not None:
                        buffer.extend(chunk)
                        while len(buffer) >= GRADIUM_STT_CHUNK_BYTES:
                            await stream.send_audio(bytes(buffer[:GRADIUM_STT_CHUNK_BYTES]))
                            del buffer[:GRADIUM_STT_CHUNK_BYTES]
                    if buffer:
                        await stream.send_audio(bytes(buffer))
                    await stream.send_eos()

                async def deliver_segments() -> None:
                    while (segment := await segments.get()) is not None:
                        try:
                            await on_segment(*segment)
                        except Exception as exc:
                            log.exception("STT callback failed (%s)", type(exc).__name__)

                async with asyncio.TaskGroup() as tasks:
                    producer = tasks.create_task(send_audio())
                    tasks.create_task(deliver_segments())
                    words: list[str] = []
                    silence_steps = 0
                    flush_id = 0
                    awaiting_flush = False
                    async for event in stream:
                        if event["type"] == "text" and (piece := event["text"].strip()):
                            words.append(piece)
                            silence_steps = 0
                            segments.put_nowait((" ".join(words), False))
                        elif event["type"] == "step" and not awaiting_flush:
                            inactive = any(
                                entry["horizon_s"] == 2.0 and entry["inactivity_prob"] >= 0.75
                                for entry in event["vad"]
                            )
                            silence_steps = silence_steps + 1 if inactive else 0
                            if words and silence_steps >= TURN_SILENCE_STEPS:
                                flush_id += 1
                                awaiting_flush = True
                                await stream.send_flush(flush_id)
                        elif event["type"] == "flushed" and awaiting_flush and event["flush_id"] == flush_id:
                            segments.put_nowait((" ".join(words), True))
                            words.clear()
                            silence_steps = 0
                            awaiting_flush = False
                        elif event["type"] == "end_of_stream":
                            break
                    if words:
                        segments.put_nowait((" ".join(words), True))
                    segments.put_nowait(None)
                    producer.cancel()
        except Exception as exc:
            log.warning("Gradium STT stream error: %s", type(exc).__name__)
