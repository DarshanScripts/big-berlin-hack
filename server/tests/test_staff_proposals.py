from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.contacts import register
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
    monkeypatch.setattr(settings, "google_api_key", "")
    monkeypatch.setattr(settings, "enable_voice_worker", False)
    import_pack(settings.arbio_pack_path)


def login(client, role, reservation=None):
    token = parse_qs(
        urlparse(issue(role, reservation, ORG, "Guest Communication", "+12025550100" if role == "staff" else None)).query
    )["token"][0]
    assert client.post("/api/session/enroll", headers=BROWSER, json={"token": token}).status_code == 204


def post_voice_event(client, case_id, event_id, event_type, data, at="2026-11-28T10:00:00Z"):
    resp = client.post(
        "/api/internal/voice/events",
        headers=VOICE,
        json={
            "orgId": ORG,
            "event": {
                "eventId": event_id,
                "type": event_type,
                "caseId": case_id,
                "occurredAt": at,
                "data": data,
            },
        },
    )
    assert resp.status_code == 204, resp.text


def test_s01_transcript_proposals_execute_cleanly(imported):
    register(S01, "contractor-heating", None, "+4915510030840")
    register(S01, "guest", None, "+4915560798341")

    with TestClient(app) as guest, TestClient(app) as staff:
        login(guest, "guest", S01)
        login(staff, "staff")
        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={
                "requestId": "prop-s01-open",
                "issueType": "heating",
                "text": "The gas boiler shows F.28 and radiators are freezing.",
            },
        )
        assert created.status_code == 201
        case_id = created.json()["caseId"]

        post_voice_event(
            staff,
            case_id,
            "ev-ho-1",
            "handoff.requested",
            {
                "callId": "call-p1",
                "caseId": case_id,
                "mode": "handoff_pending",
                "version": 1,
                "summary": "Guest needs human help for F.28 boiler fault.",
                "evidenceIds": [],
            },
        )
        post_voice_event(
            staff,
            case_id,
            "ev-conn-2",
            "call.state",
            {
                "callId": "call-p1",
                "caseId": case_id,
                "mode": "staff_assist",
                "version": 2,
                "state": "connected",
                "summary": "Guest needs human help for F.28 boiler fault.",
                "evidenceIds": [],
            },
            at="2026-11-28T10:01:00Z",
        )
        post_voice_event(
            staff,
            case_id,
            "ev-seg-1",
            "transcript.segment",
            {
                "segmentId": "seg-1",
                "callId": "call-p1",
                "speaker": "caller",
                "sequence": 1,
                "occurredAt": "2026-11-28T10:01:10Z",
                "text": "The boiler is still locked on F.28 after the reset and a replacement part is still needed. Can you move us to a hotel tonight?",
                "isFinal": True,
            },
            at="2026-11-28T10:01:10Z",
        )
        post_voice_event(
            staff,
            case_id,
            "ev-seg-2",
            "transcript.segment",
            {
                "segmentId": "seg-2",
                "callId": "call-p1",
                "speaker": "staff",
                "sequence": 2,
                "occurredAt": "2026-11-28T10:01:30Z",
                "text": "I will check with our heating contractor for the part ETA and escalate a relocation check to Central Ops.",
                "isFinal": True,
            },
            at="2026-11-28T10:01:30Z",
        )
        post_voice_event(
            staff,
            case_id,
            "ev-end-3",
            "call.state",
            {
                "callId": "call-p1",
                "caseId": case_id,
                "mode": "ended",
                "version": 3,
                "state": "ended",
                "terminalReason": "normal_hangup",
                "summary": "Guest needs human help for F.28 boiler fault.",
                "evidenceIds": [],
            },
            at="2026-11-28T10:02:00Z",
        )

        resp = staff.post(f"/api/ops/cases/{case_id}/proposals", headers=BROWSER, json={})
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["caseId"] == case_id
        assert payload["source"] == "derived"
        assert payload["transcriptCount"] == 2
        assert len(payload["proposals"]) >= 3
        contact_ids = {entry["contactId"] for entry in payload["verifiedContacts"]}
        assert {"contractor-heating", "guest"} <= contact_ids

        action_types = {p["actionType"] for p in payload["proposals"]}
        assert "record_observation" in action_types or "update_work" in action_types
        assert "contact_party" in action_types

        for index, proposal in enumerate(payload["proposals"]):
            current = staff.get(f"/api/ops/cases/{case_id}").json()
            exec_resp = staff.post(
                f"/api/ops/cases/{case_id}/actions",
                headers=BROWSER,
                json={
                    "requestId": f"approve-{index}-{proposal['proposalId']}",
                    "expectedVersion": current["version"],
                    "type": proposal["actionType"],
                    "data": proposal["data"],
                },
            )
            assert exec_resp.status_code == 202, f"Proposal {proposal['proposalId']} failed: {exec_resp.text}"

        final_case = staff.get(f"/api/ops/cases/{case_id}").json()
        assert final_case["replyOwner"] == "staff"
        assert any(w["status"] == "waiting" for w in final_case["workItems"]) or any(
            e["sourceType"] == "technician_finding" for e in final_case["evidence"]
        )


def test_resolved_call_proposes_confirmation_and_completion(imported):
    with TestClient(app) as guest, TestClient(app) as staff:
        login(guest, "guest", S09)
        login(staff, "staff")
        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={
                "requestId": "prop-s09-open",
                "issueType": "internet",
                "text": "The Wi-Fi dropped right before my meeting.",
            },
        )
        assert created.status_code == 201
        case_id = created.json()["caseId"]

        post_voice_event(
            staff,
            case_id,
            "ev-s09-conn",
            "call.state",
            {
                "callId": "call-s09",
                "caseId": case_id,
                "mode": "staff_assist",
                "version": 1,
                "state": "connected",
                "summary": "Internet troubleshooting call.",
                "evidenceIds": [],
            },
        )
        post_voice_event(
            staff,
            case_id,
            "ev-s09-seg",
            "transcript.segment",
            {
                "segmentId": "seg-s09-1",
                "callId": "call-s09",
                "speaker": "caller",
                "sequence": 1,
                "occurredAt": "2026-11-28T10:05:00Z",
                "text": "Great, after restarting the FRITZ!Box the internet is back and wifi works now.",
                "isFinal": True,
            },
            at="2026-11-28T10:05:00Z",
        )

        resp = staff.post(f"/api/ops/cases/{case_id}/proposals", headers=BROWSER, json={})
        assert resp.status_code == 200, resp.text
        proposals = resp.json()["proposals"]
        types = [p["actionType"] for p in proposals]
        assert "record_observation" in types
        assert "update_work" in types
        assert "send_update" in types

        for index, proposal in enumerate(proposals):
            current = staff.get(f"/api/ops/cases/{case_id}").json()
            exec_resp = staff.post(
                f"/api/ops/cases/{case_id}/actions",
                headers=BROWSER,
                json={
                    "requestId": f"s09-approve-{index}",
                    "expectedVersion": current["version"],
                    "type": proposal["actionType"],
                    "data": proposal["data"],
                },
            )
            assert exec_resp.status_code == 202, exec_resp.text

        assert staff.get(f"/api/ops/cases/{case_id}").json()["status"] == "closed"


def test_proposals_security_and_isolation(imported):
    with TestClient(app) as anon, TestClient(app) as guest, TestClient(app) as staff:
        login(guest, "guest", S01)
        login(staff, "staff")
        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "sec-open", "issueType": "heating", "text": "No heat."},
        )
        case_id = created.json()["caseId"]

        assert anon.post(f"/api/ops/cases/{case_id}/proposals", headers=BROWSER, json={}).status_code == 401
        assert guest.post(f"/api/ops/cases/{case_id}/proposals", headers=BROWSER, json={}).status_code == 403
        assert staff.post(f"/api/ops/cases/{case_id}/proposals", json={}).status_code == 403
        assert staff.post("/api/ops/cases/does-not-exist/proposals", headers=BROWSER, json={}).status_code == 404
