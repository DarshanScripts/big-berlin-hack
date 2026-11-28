import pytest

from app.store import settings


@pytest.fixture(autouse=True)
def _disable_background_voice_polling(monkeypatch):
    monkeypatch.setattr(settings, "enable_voice_worker", False)
