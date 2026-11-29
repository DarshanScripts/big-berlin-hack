from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.case_context import build_spoken_whisper_brief
from app.contacts import register
from app.enroll import issue
from app.import_pack import import_pack
from app.main import app
from app.store import settings

ORIGIN = "http://127.0.0.1:5173"
ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
S01 = "rsv-3eeb36b503f1"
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


def test_handoff_calls_and_case_context_include_guest_unit_stay_and_already_covered(imported):
    register(S01, "guest", None, "+4915560798341")
    with TestClient(app) as anon, TestClient(app) as guest, TestClient(app) as staff:
        login(guest, "guest", S01)
        login(staff, "staff")

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={
                "requestId": "ctx-s01-open",
                "issueType": "heating",
                "text": "The boiler is showing F.28 again and the radiators are freezing.",
            },
        )
        assert created.status_code == 201
        case_id = created.json()["caseId"]
        ver = staff.get(f"/api/ops/cases/{case_id}").json()["version"]

        reply = staff.post(
            f"/api/internal/voice/cases/{case_id}/reply",
            headers=VOICE,
            json={
                "orgId": ORG,
                "requestId": "ctx-ai-reply",
                "expectedVersion": ver,
                "text": "I checked the prior technician reset on your Vaillant boiler and kept Heating repair open.",
            },
        )
        assert reply.status_code == 200

        handoff = staff.post(
            "/api/internal/voice/events",
            headers=VOICE,
            json={
                "orgId": ORG,
                "event": {
                    "eventId": "ev-ctx-ho",
                    "type": "handoff.requested",
                    "caseId": case_id,
                    "occurredAt": "2026-11-28T11:00:00Z",
                    "data": {
                        "callId": "call-ctx-1",
                        "caseId": case_id,
                        "mode": "handoff_pending",
                        "version": 1,
                        "summary": "Heating F.28 escalation.",
                        "evidenceIds": [],
                    },
                },
            },
        )
        assert handoff.status_code == 204

        calls = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
        offer = next(c for c in calls if c["callId"] == "call-ctx-1")
        ctx = offer["callerContext"]
        assert ctx is not None
        assert ctx["guestName"]
        assert ctx["unitName"]
        assert ctx["arrivalDate"] == "2026-11-26"
        assert ctx["departureDate"] == "2026-12-01"
        assert "F.28" in ctx["problemSummary"]
        assert any("Guest already reported" in line for line in ctx["alreadyCovered"])
        assert any("AI assistant already replied" in line for line in ctx["alreadyCovered"])

        whisper = build_spoken_whisper_brief(ctx)
        assert ctx["guestName"] in whisper
        assert ctx["unitName"] in whisper
        assert "2026-11-26" in whisper

        direct = staff.get(f"/api/ops/cases/{case_id}/context")
        assert direct.status_code == 200
        dctx = direct.json()
        assert dctx["guestName"] == ctx["guestName"]
        assert dctx["openWork"]
        assert dctx["equipmentHighlights"] or dctx["priorRepairs"]

        assert anon.get(f"/api/ops/cases/{case_id}/context").status_code == 401
        assert guest.get(f"/api/ops/cases/{case_id}/context").status_code == 403
        assert staff.get("/api/ops/cases/missing-case/context").status_code == 404

        resolved = staff.post(
            "/api/internal/voice/caller/resolve",
            headers=VOICE,
            json={"callerPhone": "+4915560798341"},
        )
        assert resolved.status_code == 200
        rdata = resolved.json()
        assert rdata["matched"] is True
        assert rdata["guestName"] == ctx["guestName"]
        assert rdata["arrivalDate"] == "2026-11-26"
        assert rdata["departureDate"] == "2026-12-01"


def test_mid_call_rag_chat_searches_reservation_transcript_knowledge_and_roster(imported):
    with TestClient(app) as guest, TestClient(app) as staff:
        login(guest, "guest", S01)
        login(staff, "staff")

        case_id = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "rag-s01", "issueType": "heating", "text": "No heating in our apartment."},
        ).json()["caseId"]

        for eid, etype, edata in (
            (
                "rag-conn",
                "call.state",
                {
                    "callId": "call-rag-1",
                    "caseId": case_id,
                    "mode": "staff_assist",
                    "version": 1,
                    "state": "connected",
                    "summary": "Heating call",
                    "evidenceIds": [],
                },
            ),
            (
                "rag-seg-1",
                "transcript.segment",
                {
                    "segmentId": "seg-rag-1",
                    "callId": "call-rag-1",
                    "speaker": "caller",
                    "sequence": 1,
                    "occurredAt": "2026-11-28T11:10:00Z",
                    "text": "The thermostat displays 15 degrees and our toddler is very cold.",
                    "isFinal": True,
                },
            ),
        ):
            assert staff.post(
                "/api/internal/voice/events",
                headers=VOICE,
                json={
                    "orgId": ORG,
                    "event": {
                        "eventId": eid,
                        "type": etype,
                        "caseId": case_id,
                        "occurredAt": "2026-11-28T11:10:00Z",
                        "data": edata,
                    },
                },
            ).status_code == 204

        r1 = staff.post(
            "/api/ops/agent/chat",
            headers=BROWSER,
            json={
                "scopeType": "case",
                "scopeId": case_id,
                "message": "What did the caller just say about the thermostat and toddler on the call transcript?",
            },
        )
        assert r1.status_code == 200, r1.text
        body1 = r1.json()
        assert "15 degrees" in body1["reply"] or any("15 degrees" in c["excerpt"] for c in body1["citations"])
        transcript_source = next(c["document"] for c in body1["citations"] if c["sourceType"] == "transcript")
        assert transcript_source["excerptOnly"] is False
        assert "caller: The thermostat displays 15 degrees" in transcript_source["text"]
        assert any("15 degrees" in passage for passage in transcript_source["passages"])

        case_path = f"/api/ops/cases/{case_id}"
        case = staff.get(case_path).json()
        source_evidence = next(e for e in case["evidence"] if e["sourceType"] in {"repair", "equipment"})
        source_path = case_path + f"/evidence/{source_evidence['evidenceId']}/source"
        source = staff.get(source_path)
        assert source.status_code == 200
        assert source.json()["excerptOnly"] is False
        assert source.json()["passages"]
        assert all(passage in source.json()["text"] for passage in source.json()["passages"])
        assert guest.get(source_path).status_code == 403

        r2 = staff.post(
            "/api/ops/agent/chat",
            headers=BROWSER,
            json={
                "scopeType": "case",
                "scopeId": case_id,
                "message": "Who is on duty for Guest Communication shifts?",
            },
        )
        assert r2.status_code == 200, r2.text
        body2 = r2.json()
        assert any(c["sourceType"] == "people" for c in body2["citations"])

        r3 = staff.post(
            "/api/ops/agent/chat",
            headers=BROWSER,
            json={
                "scopeType": "case",
                "scopeId": case_id,
                "message": "Are shops open on Sunday in Berlin or only Hauptbahnhof?",
            },
        )
        assert r3.status_code == 200, r3.text
        body3 = r3.json()
        assert any(c["sourceType"] in {"knowledge", "property_notes"} for c in body3["citations"])
