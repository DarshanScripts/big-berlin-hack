from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import AsyncIterator, Awaitable, Callable

from app.store import settings

VONAGE_PCM_CHUNK_BYTES = 640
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
    ) -> None:
        if not self.is_configured:
            while True:
                item = await audio_queue.get()
                if item is None:
                    return
        flush_task: asyncio.Task[None] | None = None
        words: list[str] = []
        flush_lock = asyncio.Lock()

        async def flush_utterance() -> None:
            async with flush_lock:
                if not words:
                    return
                utterance = " ".join(words).strip()
                words.clear()
            if utterance:
                try:
                    await on_segment(utterance, True)
                except Exception as exc:
                    log.exception("STT final callback error: %s", exc)

        async def schedule_flush(delay: float) -> None:
            try:
                await asyncio.sleep(delay)
                await flush_utterance()
            except asyncio.CancelledError:
                return

        try:
            import gradium

            client = gradium.GradiumClient(api_key=settings.gradium_api_key)

            async def _audio_gen() -> AsyncIterator[bytes]:
                while True:
                    chunk = await audio_queue.get()
                    if chunk is None:
                        return
                    yield chunk

            setup: dict[str, object] = {
                "model_name": "default",
                "input_format": "pcm_16000",
                "json_config": {"language": settings.gradium_language or "en"},
            }
            stream = await client.stt_stream(setup, _audio_gen())
            async for event in stream.iter_text():
                piece = str(event.text if hasattr(event, "text") else event).strip()
                if not piece:
                    continue
                async with flush_lock:
                    words.append(piece)
                    interim = " ".join(words)
                await on_segment(interim, False)
                if flush_task and not flush_task.done():
                    flush_task.cancel()
                delay = 0.65 if piece.endswith((".", "?", "!")) and len(words) >= 3 else 1.25
                flush_task = asyncio.create_task(schedule_flush(delay))
            if flush_task and not flush_task.done():
                flush_task.cancel()
            await flush_utterance()
        except asyncio.CancelledError:
            if flush_task and not flush_task.done():
                flush_task.cancel()
            raise
        except Exception as exc:
            log.warning("Gradium STT stream error: %s", exc)
            with suppress(Exception):
                await flush_utterance()
            return
