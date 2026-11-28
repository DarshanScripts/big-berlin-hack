from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.enroll import issue
from app.import_pack import import_pack
from app.intelligence import classify_cluster
from app.main import app
from app.store import settings

ORIGIN = "http://127.0.0.1:5173"
ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
S01 = "rsv-3eeb36b503f1"
S01_UNIT = "unt-a80ad179fd0b"
BROWSER = {"Origin": ORIGIN}


@pytest.fixture
def live_db(tmp_path, monkeypatch):
    if not settings.arbio_pack_path.is_dir():
        pytest.skip("Clone the pinned Arbio pack into var/arbio-pack.")
    monkeypatch.setattr(settings, "database_path", tmp_path / "intel.sqlite3")
    monkeypatch.setattr(settings, "app_origin", ORIGIN)
    monkeypatch.setattr(settings, "google_api_key", "")
    monkeypatch.setattr(settings, "enable_voice_worker", False)
    import_pack(settings.arbio_pack_path)


def _login(client: TestClient, role: str, reservation: str | None = None) -> None:
    link = issue(role, reservation, ORG, "Guest Communication", "+12025550100" if role == "staff" else None)
    token = parse_qs(urlparse(link).query)["token"][0]
    assert client.post("/api/session/enroll", headers=BROWSER, json={"token": token}).status_code == 204


def test_dynamic_cluster_classification_handles_new_topics():
    assert classify_cluster("Broken dishwasher in studio 4") == "repairs"
    assert classify_cluster("Guest wants to extend stay by 3 nights") == "bookings"
    assert classify_cluster("Smart lock keypad dead on late arrival") == "arrivals"
    assert classify_cluster("Request for extra pillows and baby cot") == "stay"


def test_live_feed_ingest_updates_case_situation_and_synthesized_brief(live_db):
    with TestClient(app) as guest, TestClient(app) as staff:
        _login(guest, "guest", S01)
        _login(staff, "staff")

        baseline = staff.get("/api/ops/situations/S01").json()
        assert baseline["brief"]
        assert baseline["nextAction"]
        assert baseline["briefSource"] == "derived"
        assert baseline["liveCaseIds"] == []
        assert all(ev.get("snap") and ev.get("state") and ev.get("channel") for ev in baseline["events"])

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "feed-case-1", "issueType": "heating", "text": "Radiators went completely cold again."},
        )
        assert created.status_code == 201
        case_id = created.json()["caseId"]

        cases_list = staff.get("/api/ops/cases").json()["items"]
        matched = next(item for item in cases_list if item["caseId"] == case_id)
        assert matched["title"] == "Heating repair"
        assert matched["cluster"] == "repairs"

        ingested = staff.post(
            "/api/ops/feeds/ingest",
            headers=BROWSER,
            json={
                "kind": "message",
                "unitId": S01_UNIT,
                "reservationId": S01,
                "channel": "email",
                "direction": "inbound",
                "title": "Contractor Gmail update",
                "text": "Heating technician confirmed burner electrode will arrive Monday at 09:00.",
            },
        )
        assert ingested.status_code == 201
        assert case_id in ingested.json()["linkedCaseIds"]

        updated_case = staff.get(f"/api/ops/cases/{case_id}").json()
        assert any(comm["channel"] == "email" and comm["status"] == "received" for comm in updated_case["communications"])

        updated_sit = staff.get("/api/ops/situations/S01").json()
        assert case_id in updated_sit["liveCaseIds"]
        assert updated_sit["liveCaseCount"] == 1
        assert any(ev["channel"] == "gmail" and "electrode" in ev["detail"] for ev in updated_sit["events"])
        assert updated_sit["brief"] != baseline["brief"]

        intel = staff.post(
            "/api/ops/timeline-intel",
            headers=BROWSER,
            json={
                "scopeId": case_id,
                "title": "Heating repair",
                "caseId": case_id,
                "events": [
                    {
                        "id": "e-1",
                        "kind": "update",
                        "title": "Contractor Gmail update",
                        "detail": "Burner electrode replacement scheduled Monday morning.",
                        "channel": "gmail",
                    }
                ],
            },
        )
        assert intel.status_code == 200
        body = intel.json()
        assert body["brief"]
        assert body["nextAction"]
        assert body["events"]["e-1"]["channel"] == "gmail"
        assert len(body["events"]["e-1"]["snap"].split()) <= 2
