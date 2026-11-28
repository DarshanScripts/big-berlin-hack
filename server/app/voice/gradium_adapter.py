from __future__ import annotations

import asyncio
from typing import AsyncIterator, Awaitable, Callable

from app.config import Settings

VONAGE_PCM_CHUNK_BYTES = 640  # 20ms of 16 kHz mono 16-bit PCM


class GradiumSpeechAdapter:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def is_configured(self) -> bool:
        return bool(self.settings.gradium_api_key)

    async def synthesize_pcm16k_chunks(self, text: str) -> AsyncIterator[bytes]:
        if not text.strip():
            return
        if not self.is_configured:
            yield bytes(VONAGE_PCM_CHUNK_BYTES)
            return
        try:
            import gradium

            client = gradium.GradiumClient(api_key=self.settings.gradium_api_key)
            setup: dict[str, object] = {
                "output_format": "pcm_16000",
            }
            if self.settings.gradium_voice_id:
                setup["voice_id"] = self.settings.gradium_voice_id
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
        except Exception:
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
        try:
            import gradium

            client = gradium.GradiumClient(api_key=self.settings.gradium_api_key)

            async def _audio_gen() -> AsyncIterator[bytes]:
                while True:
                    chunk = await audio_queue.get()
                    if chunk is None:
                        return
                    yield chunk

            setup: dict[str, object] = {
                "input_format": "pcm_16000",
                "json_config": {"language": self.settings.gradium_language or "en"},
            }
            stream = await client.stt_stream(setup, _audio_gen())
            async for event in stream.iter_text():
                text = str(event.text if hasattr(event, "text") else event).strip()
                if not text:
                    continue
                is_final = bool(getattr(event, "is_final", True))
                await on_segment(text, is_final)
        except asyncio.CancelledError:
            raise
        except Exception:
            return
