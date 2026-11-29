from __future__ import annotations

import asyncio
import hashlib
import json
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from fastapi.testclient import TestClient

from app.enroll import issue
from app.import_pack import import_pack
from app.main import app, voice_service
from app.store import settings

ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
S01 = "rsv-3eeb36b503f1"
S09 = "rsv-c3c3c18f9dec"
BROWSER = {"origin": "http://127.0.0.1:5173"}
VONAGE_SECRET = "test-vonage-webhook-signature-secret-32bytes"


def _sign_vonage(raw: bytes) -> str:
    tok = jwt.encode(
        {
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
            "payload_hash": hashlib.sha256(raw).hexdigest(),
        },
        VONAGE_SECRET,
        algorithm="HS256",
    )
    return f"Bearer {tok}"


@pytest.fixture
def live_env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", tmp_path / "voice_int.sqlite3")
    monkeypatch.setattr(settings, "app_origin", "http://127.0.0.1:5173")
    monkeypatch.setattr(settings, "public_webhook_base_url", "https://demo.arbio.example")
    monkeypatch.setattr(settings, "voice_service_token", "shared-voice-secret-token")
    monkeypatch.setattr(settings, "vonage_voice_number", "+12018751194")
    monkeypatch.setattr(settings, "vonage_webhook_signature_secret", VONAGE_SECRET)
    monkeypatch.setattr(settings, "vonage_application_id", "")
    monkeypatch.setattr(settings, "vonage_private_key_path", "")
    monkeypatch.setattr(settings, "gradium_api_key", "")
    monkeypatch.setattr(settings, "google_api_key", "")
    monkeypatch.setattr(settings, "clickhouse_host", "")
    monkeypatch.setattr(settings, "enable_voice_worker", False)
    voice_service.sessions.clear()
    voice_service.by_leg_token.clear()
    voice_service.by_leg_uuid.clear()
    voice_service.enable_llm = False
    import_pack(settings.arbio_pack_path)


def _login(client: TestClient, role: str, reservation: str | None = None) -> None:
    link = issue(
        role,
        reservation,
        ORG,
        "Guest Communication",
        "+4915510030840" if role == "staff" else None,
    )
    token = parse_qs(urlparse(link).query)["token"][0]
    assert client.post("/api/session/enroll", headers=BROWSER, json={"token": token}).status_code == 204


def test_s01_two_phone_handoff_via_shared_voice_contract(live_env) -> None:
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S01)
        _login(staff, "staff")

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={
                "requestId": "s01-web-1",
                "issueType": "heating",
                "text": "Gas boiler shows F.28 again after reset; radiators are cold.",
            },
        )
        assert created.status_code == 201
        case_id = created.json()["caseId"]

        # Process initial assistant_turn job through /api/internal/voice/jobs/claim
        assert asyncio.run(voice_service.process_next_job()) is True
        case_after_asst = staff.get(f"/api/ops/cases/{case_id}").json()
        assert len(case_after_asst["messages"]) == 2
        assert "F.28" in case_after_asst["messages"][1]["text"]

        # Guest generates 6-digit phone verification code bound to S01 case
        pcode = guest.post("/api/guest/phone-code", headers=BROWSER, json={"caseId": case_id}).json()
        assert pcode["dialNumber"] == "+12018751194"

        # 1. Inbound Vonage answer -> keypad code -> consent=1 -> external WSS
        ans_body = json.dumps({"uuid": "ext-s01-1"}).encode()
        ans = hook.post(
            "/webhooks/vonage/answer",
            content=ans_body,
            headers={"Authorization": _sign_vonage(ans_body), "Content-Type": "application/json"},
        )
        assert ans.status_code == 200
        leg_token = ans.json()[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]

        code_body = json.dumps({"uuid": "ext-s01-1", "dtmf": {"digits": pcode["code"]}}).encode()
        r_code = hook.post(
            f"/webhooks/vonage/input/{leg_token}?step=code",
            content=code_body,
            headers={"Authorization": _sign_vonage(code_body), "Content-Type": "application/json"},
        )
        assert r_code.status_code == 200
        assert "step=consent" in r_code.json()[1]["eventUrl"][0]

        c_body = json.dumps({"uuid": "ext-s01-1", "dtmf": {"digits": "1"}}).encode()
        r_con = hook.post(
            f"/webhooks/vonage/input/{leg_token}?step=consent",
            content=c_body,
            headers={"Authorization": _sign_vonage(c_body), "Content-Type": "application/json"},
        )
        assert r_con.status_code == 200
        ep = next(a for a in r_con.json() if a["action"] == "connect")["endpoint"][0]
        assert ep["content-type"] == "audio/l16;rate=16000"
        ext_media_token = ep["uri"].split("/webhooks/vonage/media/")[1]
        ext_headers = ep["headers"]
        call_id = ext_headers["x-arbio-call-id"]

        with hook.websocket_connect(f"/webhooks/vonage/media/{ext_media_token}", headers=ext_headers) as ext_ws:
            # Caller requests a person -> handoff offer appears in /ops/queue (/api/ops/calls)
            ext_ws.send_text(json.dumps({"event": "transcript", "text": "Please connect me to a human about the boiler.", "isFinal": True}))
            offer = None
            for _ in range(30):
                items = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
                offer = next((o for o in items if o["callId"] == call_id), None)
                if offer:
                    break
                time.sleep(0.05)
            assert offer is not None
            assert offer["caseId"] == case_id

            # Staff accepts call from /ops/queue with live assist enabled
            acc = staff.post(
                f"/api/ops/calls/{call_id}/accept",
                headers=BROWSER,
                json={"requestId": "acc-s01-1", "expectedVersion": offer["version"], "allowLiveAssist": True},
            )
            assert acc.status_code == 202
            assert acc.json()["state"] == "ringing"

            # Voice worker claims accept_call job and dials staff phone
            assert asyncio.run(voice_service.process_next_job()) is True
            staff_token = voice_service.sessions[call_id].staff_leg_token
            assert staff_token is not None

            # Staff presses 1 on second phone -> connects staff WS, clears guest buffer, bridges PCM
            s_body = json.dumps({"uuid": "staff-s01-1", "dtmf": {"digits": "1"}}).encode()
            r_s = hook.post(
                f"/webhooks/vonage/input/{staff_token}?step=staff_accept",
                content=s_body,
                headers={"Authorization": _sign_vonage(s_body), "Content-Type": "application/json"},
            )
            assert r_s.status_code == 200
            sep = next(a for a in r_s.json() if a["action"] == "connect")["endpoint"][0]
            s_media = sep["uri"].split("/webhooks/vonage/media/")[1]

            with hook.websocket_connect(
                f"/webhooks/vonage/media/{s_media}", subprotocols=["WSBRIDGE"]
            ) as staff_ws:
                assert staff_ws.accepted_subprotocol == "WSBRIDGE"
                staff_ws.send_json({"event": "websocket:connected", **sep["headers"]})
                assert json.loads(ext_ws.receive_text()) == {"action": "clear"}
                pcm = b"\x11\x22" * 320
                ext_ws.send_bytes(pcm)
                assert staff_ws.receive_bytes() == pcm
                staff_ws.send_bytes(pcm)
                assert ext_ws.receive_bytes() == pcm

                # Final caller turn during staff_assist -> transcript + cited suggestion appear in case!
                ext_ws.send_text(json.dumps({"event": "transcript", "text": "What did the technician find on the last boiler repair?", "isFinal": True}))
                ops_snap = None
                for _ in range(30):
                    snap = staff.get(f"/api/ops/cases/{case_id}").json()
                    if snap["latestSuggestion"] is not None:
                        ops_snap = snap
                        break
                    time.sleep(0.05)
                assert ops_snap is not None
                assert ops_snap["activeCall"]["mode"] == "staff_assist"
                assert ops_snap["latestSuggestion"]["evidenceIds"]
                assert ops_snap["status"] == "open"
                assert ops_snap["workItems"][0]["kind"] == "Heating repair"
                assert ops_snap["workItems"][0]["status"] == "open"
                events = staff.get("/api/ops/situations/S01").json()["events"]
                assert any(
                    event["kind"] == "transcript"
                    and event["detail"] == "What did the technician find on the last boiler repair?"
                    for event in events
                )


                # Pause assist keeps human audio relay working & allows manual request_lookup
                p = staff.post(
                    f"/api/ops/calls/{call_id}/pause-assist",
                    headers=BROWSER,
                    json={"requestId": "pause-s01-1", "expectedVersion": ops_snap["activeCall"]["version"]},
                )
                assert p.status_code == 200
                assert p.json()["mode"] == "staff_only"
                assert asyncio.run(voice_service.process_next_job()) is True
                ext_ws.send_bytes(pcm)
                assert staff_ws.receive_bytes() == pcm
