import asyncio
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app import enroll, import_pack
from app.main import app, voice_service
from app.store import initialize, now, settings, transaction
from app.voice.livekit_bridge import LiveKitSipBridge
from app.voice.vonage import VonageVoiceClient

ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
S01_RESV = "rsv-3eeb36b503f1"
BROWSER = {"Origin": "http://127.0.0.1:5173"}
VOICE_SECRET = "livekit-test-secret-0123456789abcdef"


def _sign_vonage(body: bytes) -> str:
    tok = jwt.encode(
        {
            "payload_hash": hashlib.sha256(body).hexdigest(),
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
        },
        VOICE_SECRET,
        algorithm="HS256",
    )
    return f"Bearer {tok}"


def _login(client: TestClient, role: str, reservation: str | None = None, phone: str | None = None) -> None:
    link = (
        enroll.issue("guest", reservation=reservation)
        if role == "guest"
        else enroll.issue("staff", org=ORG, team="Guest Communication", phone=phone or "+4915510030840")
    )
    tok = parse_qs(urlparse(link).query)["token"][0]
    assert client.post("/api/session/enroll", headers=BROWSER, json={"token": tok}).status_code == 204


@pytest.fixture()
def lk_env(tmp_path, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_path = tmp_path / "vonage-test.key"
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    monkeypatch.setattr(settings, "database_path", tmp_path / "lk.sqlite3")
    monkeypatch.setattr(settings, "voice_service_token", "lk-voice-token-secret")
    monkeypatch.setattr(settings, "enable_voice_worker", False)
    monkeypatch.setattr(settings, "enable_vonage_sip", True)
    monkeypatch.setattr(settings, "livekit_url", "wss://unit-test.livekit.cloud")
    monkeypatch.setattr(settings, "livekit_api_key", "lk-test-key")
    monkeypatch.setattr(settings, "livekit_api_secret", "lk-test-secret-0123456789abcdef0123456789")
    monkeypatch.setattr(settings, "livekit_sip_host", "unit.sip.livekit.cloud")
    monkeypatch.setattr(settings, "livekit_agent_name", "bbh-phone-agent")
    monkeypatch.setattr(settings, "vonage_voice_number", "+12018751226")
    monkeypatch.setattr(settings, "vonage_application_id", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setattr(settings, "vonage_private_key_path", str(key_path))
    monkeypatch.setattr(settings, "vonage_webhook_signature_secret", VOICE_SECRET)
    monkeypatch.setattr(settings, "public_webhook_base_url", "https://arbio.example")
    monkeypatch.setattr(settings, "google_api_key", "")
    monkeypatch.setattr(settings, "clickhouse_host", "")

    initialize()
    import_pack.import_pack(settings.arbio_pack_path)
    with transaction(write=True) as db:
        db.execute(
            "INSERT OR REPLACE INTO cases_contacts(org, reservation, id, email, phone) VALUES (?,?,?,?,?)",
            (ORG, S01_RESV, "guest", "guest@example.test", "+4915560798341"),
        )
        db.execute(
            "INSERT OR REPLACE INTO cases_contacts(org, reservation, id, email, phone) VALUES (?,?,?,?,?)",
            (ORG, S01_RESV, "contractor-heating", "heating@example.test", "+4915510030840"),
        )

    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        url = str(request.url)
        calls.append({"url": url, "body": body, "auth": request.headers.get("Authorization", "")})
        if url.endswith("/CreateSIPInboundTrunk"):
            return httpx.Response(200, json={"sip_trunk_id": f"ST_{len(calls)}"})
        if url.endswith("/CreateSIPDispatchRule"):
            return httpx.Response(200, json={"sip_dispatch_rule_id": f"SDR_{len(calls)}"})
        if url.endswith("/DeleteSIPDispatchRule") or url.endswith("/DeleteSIPTrunk") or url.endswith("/SendData"):
            return httpx.Response(200, json={})
        if url == "https://api.nexmo.com/v1/calls":
            return httpx.Response(201, json={"uuid": f"von-call-{len(calls)}", "status": "started"})
        return httpx.Response(404, json={"error": "unexpected"})

    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    old_bridge = voice_service.livekit
    old_vonage = voice_service.vonage
    old_llm = voice_service.enable_llm
    voice_service.livekit = LiveKitSipBridge(http_client=mock_http)
    voice_service.vonage = VonageVoiceClient(http_client=mock_http)
    voice_service.enable_llm = False
    voice_service.sessions.clear()
    voice_service.by_leg_token.clear()
    voice_service.by_leg_uuid.clear()
    voice_service._seen_events.clear()
    yield calls
    voice_service.livekit = old_bridge
    voice_service.vonage = old_vonage
    voice_service.enable_llm = old_llm
    asyncio.run(mock_http.aclose())


def test_scenario1_livekit_inbound_resolve_register_and_autonomous_s01_flow(lk_env):
    vhdr = {"Authorization": f"Bearer {settings.voice_service_token}"}
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as worker:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff")

        res = worker.post("/api/internal/voice/caller/resolve", headers=vhdr, json={"callerPhone": "+4915560798341"})
        assert res.status_code == 200
        info = res.json()
        assert info["matched"] is True
        assert info["reservationId"] == S01_RESV
        assert len(info["facts"]) > 0

        reg = worker.post(
            "/api/internal/voice/calls/register",
            headers=vhdr,
            json={
                "callId": "sip-bbh-s01-room",
                "livekitRoom": "sip-bbh-s01-room",
                "orgId": info["orgId"],
                "reservationId": info["reservationId"],
                "mode": "autonomous",
                "callerConsented": True,
            },
        )
        assert reg.status_code == 200
        assert reg.json()["livekitRoom"] == "sip-bbh-s01-room"

        created = worker.post(
            "/api/internal/voice/cases",
            headers=vhdr,
            json={
                "orgId": ORG,
                "reservationId": S01_RESV,
                "requestId": "lk-s01-open-1",
                "issueType": "heating",
                "text": "The gas boiler is showing error F.28 and the radiators are cold.",
                "replyInCall": True,
            },
        )
        assert created.status_code == 201
        case_id = created.json()["caseId"]

        ev = worker.post(
            f"/api/internal/voice/cases/{case_id}/evidence",
            headers=vhdr,
            json={"orgId": ORG, "query": "gas boiler F.28 electric heater"},
        )
        assert ev.status_code == 200
        version = ev.json()["version"]

        rep = worker.post(
            f"/api/internal/voice/cases/{case_id}/reply",
            headers=vhdr,
            json={
                "orgId": ORG,
                "requestId": "lk-s01-rep-1",
                "expectedVersion": version,
                "text": "We logged boiler fault F.28 with Berlin Property Management. There is an electric heater in the unit.",
            },
        )
        assert rep.status_code == 200

        staff_case = staff.get(f"/api/ops/cases/{case_id}").json()
        guest_case = guest.get(f"/api/guest/cases/{case_id}").json()
        assert len(staff_case["messages"]) == 2
        assert "F.28" in guest_case["messages"][1]["text"]
        assert "evidence" not in guest_case


@pytest.mark.parametrize("outcome", ["human", "machine", "unanswered", "completed"])
def test_scenario2_livekit_two_phone_handoff_bridge_suggest_pause_and_cleanup(lk_env, outcome):
    calls = lk_env
    vhdr = {"Authorization": f"Bearer {settings.voice_service_token}"}
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as worker:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff", phone="+4915510030840")

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "lk-h-1", "issueType": "heating", "text": "Boiler F.28 failed again, want human."},
        )
        case_id = created.json()["caseId"]
        room_name = "sip-bbh-handoff-42"

        worker.post(
            "/api/internal/voice/calls/register",
            headers=vhdr,
            json={
                "callId": room_name,
                "livekitRoom": room_name,
                "orgId": ORG,
                "reservationId": S01_RESV,
                "caseId": case_id,
                "mode": "handoff_pending",
                "callerConsented": True,
                "summary": "Caller requested human regarding boiler F.28.",
            },
        )
        assert worker.post(
            "/api/internal/voice/events",
            headers=vhdr,
            json={
                "orgId": ORG,
                "event": {
                    "eventId": "lk-hoff-1",
                    "type": "handoff.requested",
                    "caseId": case_id,
                    "occurredAt": now().isoformat(),
                    "data": {
                        "callId": room_name,
                        "caseId": case_id,
                        "mode": "handoff_pending",
                        "version": 2,
                        "state": None,
                        "terminalReason": None,
                        "summary": "Caller requested human regarding boiler F.28.",
                        "evidenceIds": [],
                    },
                },
            },
        ).status_code == 204

        offers = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
        offer = next(o for o in offers if o["callId"] == room_name)
        acc = staff.post(
            f"/api/ops/calls/{room_name}/accept",
            headers=BROWSER,
            json={"requestId": "lk-acc-1", "expectedVersion": offer["version"], "allowLiveAssist": True},
        )
        assert acc.status_code == 202

        while asyncio.run(voice_service.process_next_job()):
            if any(c["url"] == "https://api.nexmo.com/v1/calls" for c in calls):
                break

        trunk_call = next(c for c in calls if c["url"].endswith("/CreateSIPInboundTrunk"))
        rule_call = next(c for c in calls if c["url"].endswith("/CreateSIPDispatchRule"))
        data_call = next(c for c in calls if c["url"].endswith("/SendData"))
        vonage_call = next(c for c in calls if c["url"] == "https://api.nexmo.com/v1/calls")

        assert rule_call["body"]["dispatch_rule"]["rule"]["dispatch_rule_direct"]["room_name"] == room_name
        assert trunk_call["body"]["trunk"]["allowed_numbers"] == ["+12018751226"]
        decoded_ctrl = json.loads(base64.b64decode(data_call["body"]["data"]).decode("utf-8"))
        assert decoded_ctrl["type"] == "staff_accepting"
        assert decoded_ctrl["allowLiveAssist"] is True
        assert vonage_call["body"]["to"] == [{"type": "phone", "number": "4915510030840"}]
        assert vonage_call["body"]["machine_detection"] == "hangup"
        assert "ncco" not in vonage_call["body"]
        assert vonage_call["body"]["answer_method"] == "POST"
        answer_url = urlparse(vonage_call["body"]["answer_url"][0]).path
        event_url = urlparse(vonage_call["body"]["event_url"][0]).path
        session = voice_service.sessions[room_name]
        assert session.staff_leg_uuid
        body = json.dumps({"uuid": session.staff_leg_uuid}).encode()
        if outcome != "human":
            uuid_field = "call_uuid" if outcome == "machine" else "uuid"
            event = json.dumps({uuid_field: session.staff_leg_uuid, "status": outcome}).encode()
            assert worker.post(event_url, content=event, headers={"Authorization": _sign_vonage(event)}).status_code == 200
            snapshot = staff.get(f"/api/ops/cases/{case_id}").json()
            assert snapshot["activeCall"]["state"] == "callback"
            assert any(c["url"].endswith("/DeleteSIPTrunk") for c in calls)
            late_answer = worker.post(answer_url, content=body, headers={"Authorization": _sign_vonage(body)})
            assert late_answer.status_code == 200
            assert all(a["action"] != "connect" for a in late_answer.json())
            return

        assert worker.post(answer_url, content=body).status_code == 401
        accepted = worker.post(answer_url, content=body, headers={"Authorization": _sign_vonage(body)})
        assert accepted.status_code == 200
        assert [a["action"] for a in accepted.json()] == ["connect"]
        sip_ep = accepted.json()[0]["endpoint"][0]
        assert sip_ep["type"] == "sip"
        assert sip_ep["uri"].endswith("@unit.sip.livekit.cloud")
        repeated = worker.post(answer_url, content=body, headers={"Authorization": _sign_vonage(body)})
        assert repeated.json() == accepted.json()

        state = worker.get(f"/api/internal/voice/calls/{room_name}/state", headers=vhdr).json()
        assert state["allowLiveAssist"] is True
        assert state["staffDialed"] is True

        assert worker.post(
            "/api/internal/voice/events",
            headers=vhdr,
            json={
                "orgId": ORG,
                "event": {
                    "eventId": "lk-conn-1",
                    "type": "call.state",
                    "caseId": case_id,
                    "occurredAt": now().isoformat(),
                    "data": {
                        "callId": room_name,
                        "caseId": case_id,
                        "mode": "staff_assist",
                        "version": 4,
                        "state": "connected",
                        "terminalReason": None,
                        "summary": "Staff joined live room.",
                        "evidenceIds": [],
                    },
                },
            },
        ).status_code == 204

        assert worker.post(
            f"/api/internal/voice/calls/{room_name}/suggest",
            headers=vhdr,
            json={"orgId": ORG, "caseId": case_id, "question": "What boiler repair happened earlier?", "segmentId": "seg-lk-1"},
        ).status_code == 204

        snap = staff.get(f"/api/ops/cases/{case_id}").json()
        assert snap["latestSuggestion"] is not None
        assert any(c["purpose"] == "Auto RAG info text" for c in snap["communications"])
        guest_snap = guest.get(f"/api/guest/cases/{case_id}").json()
        assert "latestSuggestion" not in guest_snap

        pause = staff.post(
            f"/api/ops/calls/{room_name}/pause-assist",
            headers=BROWSER,
            json={"requestId": "lk-pause-1", "expectedVersion": snap["activeCall"]["version"]},
        )
        assert pause.status_code == 200
        asyncio.run(voice_service.process_next_job())

        assert worker.post(f"/api/internal/voice/calls/{room_name}/cleanup", headers=vhdr).status_code == 204
        assert any(c["url"].endswith("/DeleteSIPDispatchRule") for c in calls)
        assert any(c["url"].endswith("/DeleteSIPTrunk") for c in calls)


def test_scenario3_livekit_outbound_contractor_call_and_no_answer_cleanup(lk_env):
    calls = lk_env
    vhdr = {"Authorization": f"Bearer {settings.voice_service_token}"}
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff")

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "lk-out-1", "issueType": "heating", "text": "Boiler F.28 no heat."},
        )
        case_id = created.json()["caseId"]
        snap = staff.get(f"/api/ops/cases/{case_id}").json()

        act = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "lk-out-call-1",
                "expectedVersion": snap["version"],
                "type": "contact_party",
                "data": {
                    "contactId": "contractor-heating",
                    "channel": "phone",
                    "purpose": "Boiler F.28 dispatch",
                    "message": "Loft 31 boiler shows F.28. Please confirm ETA.",
                },
            },
        )
        assert act.status_code == 202

        while asyncio.run(voice_service.process_next_job()):
            if any(c["url"] == "https://api.nexmo.com/v1/calls" for c in calls):
                break

        rule_call = next(c for c in calls if c["url"].endswith("/CreateSIPDispatchRule"))
        vonage_call = next(c for c in calls if c["url"] == "https://api.nexmo.com/v1/calls")
        agent_cfg = rule_call["body"]["dispatch_rule"]["room_config"]["agents"][0]
        assert agent_cfg["agent_name"] == "bbh-phone-agent"
        meta = json.loads(agent_cfg["metadata"])
        assert meta["mode"] == "outbound_case"
        assert meta["caseId"] == case_id
        assert meta["purpose"] == "Boiler F.28 dispatch"
        assert vonage_call["body"]["to"] == [{"type": "phone", "number": "4915510030840"}]
        assert vonage_call["body"]["ncco"][0]["endpoint"][0]["type"] == "sip"

        job_id = meta["jobId"]
        assert hook.post(
            f"/api/internal/voice/jobs/{job_id}/progress",
            headers=vhdr,
            json={"orgId": ORG, "requestId": "lk-p-conn", "status": "connected"},
        ).status_code == 204
        assert hook.post(
            f"/api/internal/voice/jobs/{job_id}/progress",
            headers=vhdr,
            json={"orgId": ORG, "requestId": "lk-p-conv", "status": "update_conveyed"},
        ).status_code == 204

        after = staff.get(f"/api/ops/cases/{case_id}").json()
        assert any(c["channel"] == "phone" and c["status"] == "update_conveyed" for c in after["communications"])

        call_id = meta["callId"]
        leg_tok = voice_service.sessions[call_id].external_leg_token
        comp_body = json.dumps({"uuid": voice_service.sessions[call_id].external_leg_uuid, "status": "completed", "timestamp": "2026-11-29T04:00:00Z"}).encode()
        assert hook.post(
            f"/webhooks/vonage/events/{leg_tok}",
            content=comp_body,
            headers={"Authorization": _sign_vonage(comp_body)},
        ).status_code == 200
        assert any(c["url"].endswith("/DeleteSIPTrunk") for c in calls)


def test_scenario4_livekit_internal_auth_and_unverified_caller_isolation(lk_env):
    vhdr = {"Authorization": f"Bearer {settings.voice_service_token}"}
    with TestClient(app) as anon, TestClient(app) as staff, TestClient(app) as worker:
        _login(staff, "staff")

        assert anon.post("/api/internal/voice/caller/resolve", json={"callerPhone": "+4915560798341"}).status_code == 401
        assert anon.get("/api/internal/voice/calls/any/state").status_code == 401
        assert anon.post("/api/internal/voice/calls/any/cleanup").status_code == 401

        unmatched = worker.post(
            "/api/internal/voice/caller/resolve",
            headers=vhdr,
            json={"callerPhone": "+499990001111"},
        )
        assert unmatched.status_code == 200
        assert unmatched.json()["matched"] is False

        worker.post(
            "/api/internal/voice/calls/register",
            headers=vhdr,
            json={
                "callId": "sip-bbh-unverified-9",
                "livekitRoom": "sip-bbh-unverified-9",
                "orgId": ORG,
                "mode": "handoff_pending",
                "callerConsented": False,
                "summary": "Caller requested assistance (unverified_caller).",
            },
        )
        offers = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
        assert any(o["callId"] == "sip-bbh-unverified-9" and o["caseId"] is None for o in offers)
