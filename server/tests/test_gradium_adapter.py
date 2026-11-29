import asyncio

import gradium

from app.store import settings
from app.voice.gradium_adapter import GradiumSpeechAdapter


def test_live_transcript_waits_for_the_last_words_before_finalizing(monkeypatch):
    active = {"type": "step", "vad": [{"horizon_s": 2.0, "inactivity_prob": 0.1}]}
    silent = {"type": "step", "vad": [{"horizon_s": 2.0, "inactivity_prob": 0.92}]}
    first = "The gas boiler is showing error"
    rest = "F.28 and the radiators are cold."
    finals = []

    class Realtime:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def send_eos(self):
            pass

        async def send_flush(self, flush_id):
            self.flush_id = flush_id

        async def __aiter__(self):
            yield {"type": "text", "text": first}
            for _ in range(3):
                yield silent
            yield active
            for _ in range(6):
                yield silent
            yield {"type": "text", "text": rest}
            yield {"type": "flushed", "flush_id": self.flush_id}
            yield {"type": "end_of_stream"}

    class Client:
        def __init__(self, **_):
            pass

        def stt_realtime(self, **_):
            return Realtime()

    async def exercise():
        audio = asyncio.Queue()
        await audio.put(None)

        async def segment(text, final):
            if final:
                finals.append(text)

        await GradiumSpeechAdapter().run_stt_stream(audio, segment)

    monkeypatch.setattr(settings, "gradium_api_key", "unused-test-key")
    monkeypatch.setattr(gradium, "GradiumClient", Client)
    asyncio.run(exercise())
    assert finals == [f"{first} {rest}"]
