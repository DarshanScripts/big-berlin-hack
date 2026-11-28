from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.enroll import issue
from app.import_pack import import_pack
from app.main import app
from app.store import settings

ORIGIN = "http://127.0.0.1:5173"
ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
S01 = "rsv-3eeb36b503f1"
S09 = "rsv-c3c3c18f9dec"
BROWSER = {"Origin": ORIGIN}
VOICE = {"Authorization": "Bearer local-test-voice-service"}


@pytest.fixture
def imported(tmp_path, monkeypatch):
    if not settings.arbio_pack_path.is_dir():
        pytest.skip("Clone the pinned Arbio pack into var/arbio-pack.")
    monkeypatch.setattr(settings, "database_path", tmp_path / "cases.sqlite3")
    monkeypatch.setattr(settings, "app_origin", ORIGIN)
    monkeypatch.setattr(settings, "voice_service_token", "local-test-voice-service")
    monkeypatch.setattr(settings, "resend_api_key", "")
    import_pack(settings.arbio_pack_path)
    import_pack(settings.arbio_pack_path)


def login(client, role, reservation=None):
    token = parse_qs(urlparse(issue(role, reservation, ORG, "Guest Communication", "+12025550100" if role == "staff" else None)).query)["token"][0]
    assert client.post("/api/session/enroll", headers=BROWSER, json={"token": token}).status_code == 204
    assert client.post("/api/session/enroll", headers=BROWSER, json={"token": token}).status_code == 403


def report(client, issue_type):
    payload = {"requestId": "new-report", "issueType": issue_type, "text": "The issue returned."}
    result = client.post("/api/guest/cases", headers=BROWSER, json=payload)
    assert result.status_code == 201, result.text
    assert client.post("/api/guest/cases", headers=BROWSER, json=payload).json() == result.json()
    payload["text"] = "A different issue."
    assert client.post("/api/guest/cases", headers=BROWSER, json=payload).status_code == 409
    return result.json()["caseId"]


def update(staff, path, request_id, action, data):
    current = staff.get(path).json()
    result = staff.post(path + "/actions", headers=BROWSER, json={
        "requestId": request_id, "expectedVersion": current["version"], "type": action, "data": data,
    })
    assert result.status_code == 202, result.text


def test_s09_closure_is_scoped_and_survives_restart(imported):
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as unrelated:
        assert staff.get("/api/ops/history").status_code == 401
        login(guest, "guest", S09)
        login(unrelated, "guest", S01)
        login(staff, "staff")
        assert staff.get("/api/ops/history").json()["reservations"] == 95
        case_id = report(guest, "internet")
        assert unrelated.get(f"/api/guest/cases/{case_id}").status_code == 404
        path = f"/api/ops/cases/{case_id}"
        work = staff.get(path).json()["workItems"][0]
        update(staff, path, "repaired", "update_work", {
            "workId": work["workId"], "status": "done", "ownerTeam": work["ownerTeam"],
            "dueAt": work["dueAt"], "evidenceIds": [],
        })
        update(staff, path, "confirmation", "record_observation", {
            "kind": "guest_confirmation", "sourceRef": "guest reply", "summary": "Guest confirmed that service works.",
        })
        assert staff.get(path).json()["status"] == "open"
        update(staff, path, "close", "send_update", {"channel": "web", "text": "Your Internet service is restored."})
        assert guest.get(f"/api/guest/cases/{case_id}").json()["status"] == "closed"
        cookie = staff.cookies["arbio_session"]

    with TestClient(app) as restarted:
        restarted.cookies.set("arbio_session", cookie)
        assert restarted.get(path).json()["status"] == "closed"


def test_s01_voice_handoff_keeps_case_open(imported):
    with TestClient(app) as guest, TestClient(app) as staff:
        login(guest, "guest", S01)
        login(staff, "staff")
        case = report(guest, "heating")
        path = f"/api/ops/cases/{case}"
        item = staff.get(path).json()
        assert item["evidence"]
        job = staff.post("/api/internal/voice/jobs/claim", headers=VOICE).json()
        assert job["kind"] == "assistant_turn" and job["caseId"] == case
        event = {"orgId": ORG, "event": {
            "eventId": "handoff-1", "type": "handoff.requested", "caseId": case,
            "occurredAt": "2026-11-28T09:00:00Z", "data": {
                "callId": "call-1", "caseId": case, "version": 1, "mode": "handoff_pending",
                "summary": "Heating support", "evidenceIds": [],
            },
        }}
        assert staff.post("/api/internal/voice/events", headers=VOICE, json=event).status_code == 204
        accept = {"requestId": "accept-1", "expectedVersion": 1, "allowLiveAssist": True}
        response = staff.post("/api/ops/calls/call-1/accept", headers=BROWSER, json=accept)
        assert response.status_code == 202, response.text
        assert response.json()["state"] == "ringing"
        assert staff.post("/api/internal/voice/jobs/claim", headers=VOICE).json()["kind"] == "accept_call"
        assert staff.get(path).json()["status"] == "open"


def test_scenario_board_loads_scoped_history(imported):
    with TestClient(app) as staff, TestClient(app) as guest:
        login(staff, "staff")
        login(guest, "guest", S01)
        assert guest.get("/api/ops/situations").status_code == 403
        scenarios = staff.get("/api/ops/situations").json()
        assert len(scenarios) == 14
        assert {item["cluster"] for item in scenarios} == {"arrivals", "repairs", "stay", "bookings"}
        s01 = staff.get("/api/ops/situations/S01").json()
        assert s01["title"] == "The heating stops on a cold Saturday"
        assert {event["kind"] for event in s01["events"]} == {"message", "repair", "reservation"}
        assert all(event["timestamp"] <= s01["snapshotAt"] for event in s01["events"])
        assert staff.get("/api/ops/situations/unknown").status_code == 404
