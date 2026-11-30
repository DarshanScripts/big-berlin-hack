from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app import contacts, enroll, import_pack, knowledge, main, outreach
from app.main import app, voice_service
from app.store import settings, transaction

ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
S01_RESV = "rsv-3eeb36b503f1"
S04_RESV = "rsv-03585cf0370c"
S09_RESV = "rsv-c3c3c18f9dec"
BROWSER = {"Origin": "http://127.0.0.1:5173"}
VOICE_SECRET = secrets.token_hex(24)
RESEND_SECRET_RAW = secrets.token_bytes(32)
RESEND_SECRET = "whsec_" + base64.b64encode(RESEND_SECRET_RAW).decode()
SEND_CREDENTIAL = f"mock-send-{secrets.token_hex(6)}"
RECEIVE_CREDENTIAL = f"mock-recv-{secrets.token_hex(6)}"


def _sign_vonage(body: bytes, secret: str = VOICE_SECRET) -> str:
    payload_hash = hashlib.sha256(body).hexdigest()
    tok = jwt.encode(
        {"payload_hash": payload_hash, "iat": int(time.time()), "exp": int(time.time()) + 300},
        secret,
        algorithm="HS256",
    )
    return f"Bearer {tok}"


def _sign_svix(svix_id: str, body: bytes, secret_raw: bytes = RESEND_SECRET_RAW) -> dict[str, str]:
    ts = str(int(time.time()))
    signed_content = f"{svix_id}.{ts}.".encode() + body
    sig = base64.b64encode(hmac.new(secret_raw, signed_content, hashlib.sha256).digest()).decode()
    return {
        "svix-id": svix_id,
        "svix-timestamp": ts,
        "svix-signature": f"v1,{sig}",
        "Content-Type": "application/json",
    }


def _issue_token(role: str, reservation: str | None = None, phone: str | None = None) -> str:
    link = enroll.issue(
        role,
        reservation=reservation,
        org=ORG if role == "staff" else None,
        team="Guest Communication" if role == "staff" else None,
        phone=phone,
    )
    return parse_qs(urlparse(link).query)["token"][0]


def _login(client: TestClient, role: str, reservation: str | None = None, phone: str | None = None) -> str:
    tok = _issue_token(role, reservation=reservation, phone=phone)
    res = client.post("/api/session/enroll", headers=BROWSER, json={"token": tok})
    assert res.status_code == 204
    return tok


@pytest.fixture()
def deep_env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", tmp_path / "deep.sqlite3")
    monkeypatch.setattr(settings, "voice_service_token", "deep-voice-token")
    monkeypatch.setattr(settings, "vonage_webhook_signature_secret", VOICE_SECRET)
    monkeypatch.setattr(settings, "public_webhook_base_url", "https://arbio.example.test")
    monkeypatch.setattr(settings, "enable_voice_worker", False)
    monkeypatch.setattr(settings, "vonage_application_id", "")
    monkeypatch.setattr(settings, "vonage_private_key_path", "")
    monkeypatch.setattr(settings, "vonage_voice_number", "+12018751194")
    monkeypatch.setattr(settings, "gradium_api_key", "")
    monkeypatch.setattr(settings, "google_api_key", "")
    monkeypatch.setattr(settings, "clickhouse_host", "")
    monkeypatch.setattr(settings, "resend_api_key", SEND_CREDENTIAL)
    monkeypatch.setattr(settings, "resend_webhook_secret", RESEND_SECRET)
    monkeypatch.setattr(settings, "email_from", "support@arbio.example")
    monkeypatch.setattr(settings, "email_reply_domain", "reply.arbio.example")

    knowledge.invalidate_cache()
    voice_service.sessions.clear()
    voice_service.by_leg_token.clear()
    voice_service.by_leg_uuid.clear()
    voice_service._seen_events.clear()
    voice_service.enable_llm = False

    import_pack.import_pack(settings.arbio_pack_path)
    contacts.register(S09_RESV, "guest", "henrik@example.com", "+491550000101")
    contacts.register(S01_RESV, "guest", "guest-s01@example.com", "+491550000102")
    contacts.register(S01_RESV, "contractor-heating", "tech@example.com", "+491550000199")


def test_security_isolation_idempotency_and_signature_enforcement(deep_env):
    with TestClient(app) as anon, TestClient(app) as guest_a, TestClient(app) as guest_b, TestClient(app) as staff:
        assert anon.get("/api/ops/cases").status_code == 401
        assert anon.post("/api/guest/cases", headers=BROWSER, json={"requestId": "a1", "issueType": "other", "text": "Hi"}).status_code == 401

        used_token = _login(guest_a, "guest", S01_RESV)
        assert anon.post("/api/session/enroll", headers=BROWSER, json={"token": used_token}).status_code in {401, 403}

        _login(guest_b, "guest", S04_RESV)
        _login(staff, "staff", phone="+491550000999")

        assert guest_a.get("/api/ops/cases").status_code == 403
        assert guest_a.post(
            "/api/guest/cases",
            headers={"Origin": "https://evil.example"},
            json={"requestId": "csrf-1", "issueType": "heating", "text": "No heat"},
        ).status_code == 403

        created = guest_a.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "idem-1", "issueType": "heating", "text": "Radiators are cold"},
        )
        assert created.status_code == 201
        case_id = created.json()["caseId"]

        replay_same = guest_a.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "idem-1", "issueType": "heating", "text": "Radiators are cold"},
        )
        assert replay_same.status_code == 201
        assert replay_same.json()["caseId"] == case_id

        replay_diff = guest_a.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "idem-1", "issueType": "heating", "text": "Different payload"},
        )
        assert replay_diff.status_code == 409

        assert guest_b.get(f"/api/guest/cases/{case_id}").status_code == 404
        assert guest_b.post(
            f"/api/guest/cases/{case_id}/turns",
            headers=BROWSER,
            json={"requestId": "cross-1", "text": "Sneak into another stay"},
        ).status_code == 404

        snap = staff.get(f"/api/ops/cases/{case_id}").json()
        stale = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={"requestId": "stale-1", "expectedVersion": snap["version"] + 99, "type": "take_over", "data": {}},
        )
        assert stale.status_code == 409

        pcode = guest_a.post("/api/guest/phone-code", headers=BROWSER, json={"caseId": case_id}).json()["code"]
        vhdr = {"Authorization": f"Bearer {settings.voice_service_token}"}
        assert anon.post("/api/internal/voice/phone-code/consume", headers=vhdr, json={"code": pcode}).status_code == 200
        assert anon.post("/api/internal/voice/phone-code/consume", headers=vhdr, json={"code": pcode}).status_code == 404

        v_body = json.dumps({"uuid": "sig-check-1"}).encode()
        assert anon.post("/webhooks/vonage/answer", content=v_body).status_code == 401
        assert anon.post(
            "/webhooks/vonage/answer",
            content=v_body,
            headers={"Authorization": _sign_vonage(v_body, secret=secrets.token_hex(24))},
        ).status_code == 401
        assert anon.post(
            "/webhooks/vonage/answer",
            content=v_body + b" ",
            headers={"Authorization": _sign_vonage(v_body)},
        ).status_code == 401

        r_body = json.dumps({"type": "email.delivered", "data": {"email_id": "em-1"}}).encode()
        assert anon.post("/webhooks/resend", content=r_body, headers=_sign_svix("msg_bad", r_body, secrets.token_bytes(32))).status_code == 401


def test_s09_email_bounce_delivery_dedup_and_redacted_inbound_reply(deep_env, monkeypatch):
    monkeypatch.setattr(settings, "resend_receiving_api_key", RECEIVE_CREDENTIAL)
    sent_payloads: list[dict] = []

    class FakePostResp:
        def __init__(self, eid: str):
            self._eid = eid

        def raise_for_status(self):
            return None

        def json(self):
            return {"id": self._eid}

    def fake_post(url, json=None, timeout=10, headers=None):
        eid = f"re_msg_{len(sent_payloads) + 1}"
        sent_payloads.append({"url": url, "json": json, "headers": headers, "id": eid})
        return FakePostResp(eid)

    inbound_emails: dict[str, dict] = {}
    receiving_allowed = False

    class FakeGetResp:
        def __init__(self, payload: dict):
            self._p = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._p

    def fake_get(url, params=None, headers=None, timeout=10):
        assert headers["Authorization"] == f"Bearer {RECEIVE_CREDENTIAL}"
        if not receiving_allowed:
            return httpx.Response(401, request=httpx.Request("GET", url))
        eid = url.rsplit("/", 1)[-1]
        return FakeGetResp(inbound_emails[eid])

    monkeypatch.setattr(outreach.httpx, "post", fake_post)
    monkeypatch.setattr(outreach.httpx, "get", fake_get)

    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S09_RESV)
        _login(staff, "staff", phone="+491550000999")

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "s09-em-1", "issueType": "internet", "text": "Already rebooted router, still no wifi before my 11:00 call."},
        )
        assert created.status_code == 201
        case_id = created.json()["caseId"]
        snap = staff.get(f"/api/ops/cases/{case_id}").json()
        assert any("FRITZ!Box 5590 Fiber" in e["excerpt"] for e in snap["evidence"])

        v = snap["version"]
        work_id = snap["workItems"][0]["workId"]
        r_obs = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={"requestId": "s09-obs-1", "expectedVersion": v, "type": "record_observation", "data": {
                "kind": "guest_confirmation", "sourceRef": "guest-portal", "summary": "Guest confirmed Wi-Fi is restored.",
            }},
        )
        assert r_obs.status_code == 202
        v = r_obs.json()["version"]

        r_work = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={"requestId": "s09-work-1", "expectedVersion": v, "type": "update_work", "data": {
                "workId": work_id, "status": "done", "ownerTeam": "Guest Communication",
                "dueAt": snap["workItems"][0]["dueAt"], "evidenceIds": [],
            }},
        )
        assert r_work.status_code == 202
        v = r_work.json()["version"]

        r_mail1 = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={"requestId": "s09-mail-1", "expectedVersion": v, "type": "send_update", "data": {
                "channel": "email", "text": "Your FRITZ!Box connection is restored.",
            }},
        )
        assert r_mail1.status_code == 202
        v = r_mail1.json()["version"]

        job1 = outreach.claim()
        assert job1 is not None
        outreach.send(job1)
        assert len(sent_payloads) == 1
        assert sent_payloads[0]["headers"]["Authorization"] == f"Bearer {SEND_CREDENTIAL}"
        assert sent_payloads[0]["headers"]["Idempotency-Key"] == job1["payload"]["communicationId"]

        bounced_body = json.dumps({"type": "email.bounced", "data": {"email_id": "re_msg_1"}}).encode()
        assert hook.post("/webhooks/resend", content=bounced_body, headers=_sign_svix("svix_bounce_1", bounced_body)).status_code == 204
        assert hook.post("/webhooks/resend", content=bounced_body, headers=_sign_svix("svix_bounce_1", bounced_body)).status_code == 204

        after_bounce = staff.get(f"/api/ops/cases/{case_id}").json()
        assert after_bounce["status"] != "closed"
        assert any(c["status"] == "bounced" for c in after_bounce["communications"])

        inbound_emails["in_auth_1"] = {
            "from": "Henrik <henrik@example.com>",
            "to": [f"case-{case_id}@reply.arbio.example"],
            "text": "Thanks! My code: 812499 and phone +49 155 1234567 and email henrik@example.com worked.\n> On Sat Arbio wrote: old",
            "authentication": {"dmarc": "pass"},
        }
        in_body = json.dumps({"type": "email.received", "data": {"email_id": "in_auth_1"}}).encode()
        blocked = hook.post("/webhooks/resend", content=in_body, headers=_sign_svix("svix_in_1", in_body))
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "email_receiving_unauthorized"
        receiving_allowed = True
        assert hook.post("/webhooks/resend", content=in_body, headers=_sign_svix("svix_in_1", in_body)).status_code == 204
        assert hook.post("/webhooks/resend", content=in_body, headers=_sign_svix("svix_in_1", in_body)).status_code == 204

        inbound_emails["in_spoof_1"] = {
            "from": "attacker@evil.example",
            "to": [f"case-{case_id}@reply.arbio.example"],
            "text": "Spoofed email",
            "authentication": {"dmarc": "fail"},
        }
        spoof_body = json.dumps({"type": "email.received", "data": {"email_id": "in_spoof_1"}}).encode()
        assert hook.post("/webhooks/resend", content=spoof_body, headers=_sign_svix("svix_spoof_1", spoof_body)).status_code == 204

        after_in = staff.get(f"/api/ops/cases/{case_id}").json()
        guest_texts = [m["text"] for m in after_in["messages"]]
        assert any("[access detail]" in t and "[email]" in t and "[number]" in t and "812499" not in t for t in guest_texts)
        assert not any("Spoofed email" in t for t in guest_texts)
        events = staff.get("/api/ops/situations/S09").json()["events"]
        assert any("Your FRITZ!Box connection is restored." in event["detail"] for event in events)
        assert any(event["title"] == "Email received" and "[access detail]" in event["detail"] for event in events)
        assert all("Spoofed email" not in event["detail"] for event in events)

        with transaction() as db:
            review = db.execute("SELECT provider_id FROM inbound_mail_review WHERE provider_id='in_spoof_1'").fetchone()
            assert review is not None

        r_mail2 = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={"requestId": "s09-mail-2", "expectedVersion": after_in["version"], "type": "send_update", "data": {
                "channel": "email", "text": "Confirmed working, closing your case.",
            }},
        )
        assert r_mail2.status_code == 202
        job2 = outreach.claim()
        assert job2 is not None
        outreach.send(job2)

        deliv_body = json.dumps({"type": "email.delivered", "data": {"email_id": "re_msg_2"}}).encode()
        assert hook.post("/webhooks/resend", content=deliv_body, headers=_sign_svix("svix_deliv_2", deliv_body)).status_code == 204
        late_bounce = json.dumps({"type": "email.bounced", "data": {"email_id": "re_msg_2"}}).encode()
        assert hook.post("/webhooks/resend", content=late_bounce, headers=_sign_svix("svix_late_b_2", late_bounce)).status_code == 204

        closed_snap = staff.get(f"/api/ops/cases/{case_id}").json()
        assert closed_snap["status"] == "closed"
        assert closed_snap["communications"][-1]["status"] == "delivered"


@pytest.mark.parametrize("no_answer", [True, False])
def test_voice_decline_transcription_unverified_caller_and_staff_no_answer(deep_env, no_answer):
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff", phone="+491550000999")

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "vc-1", "issueType": "heating", "text": "Boiler failed again."},
        )
        case_id = created.json()["caseId"]
        pcode = guest.post("/api/guest/phone-code", headers=BROWSER, json={"caseId": case_id}).json()["code"]

        ans_unv = json.dumps({"uuid": "leg-unv-1"}).encode()
        r_unv = hook.post("/webhooks/vonage/answer", content=ans_unv, headers={"Authorization": _sign_vonage(ans_unv)})
        unv_tok = r_unv.json()[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]
        zero_body = json.dumps({"uuid": "leg-unv-1", "dtmf": {"digits": "0"}}).encode()
        assert hook.post(
            f"/webhooks/vonage/input/{unv_tok}?step=code",
            content=zero_body,
            headers={"Authorization": _sign_vonage(zero_body)},
        ).status_code == 200
        offers_unv = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
        assert any(o["caseId"] is None and "unverified_caller" in (o["summary"] or "") for o in offers_unv)

        ans_dec = json.dumps({"uuid": "leg-dec-1"}).encode()
        r_dec = hook.post("/webhooks/vonage/answer", content=ans_dec, headers={"Authorization": _sign_vonage(ans_dec)})
        dec_tok = r_dec.json()[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]
        code_body = json.dumps({"uuid": "leg-dec-1", "dtmf": {"digits": pcode}}).encode()
        assert hook.post(
            f"/webhooks/vonage/input/{dec_tok}?step=code",
            content=code_body,
            headers={"Authorization": _sign_vonage(code_body)},
        ).status_code == 200

        decline_body = json.dumps({"uuid": "leg-dec-1", "dtmf": {"digits": "2"}}).encode()
        r_con = hook.post(
            f"/webhooks/vonage/input/{dec_tok}?step=consent",
            content=decline_body,
            headers={"Authorization": _sign_vonage(decline_body)},
        )
        assert r_con.status_code == 200
        ext_ep = next(a for a in r_con.json() if a["action"] == "connect")["endpoint"][0]
        ext_media = ext_ep["uri"].split("/webhooks/vonage/media/")[1]
        call_id = ext_ep["headers"]["x-arbio-call-id"]

        offer = next(o for o in staff.get("/api/ops/calls?mode=handoff_pending").json()["items"] if o["callId"] == call_id)
        acc = staff.post(
            f"/api/ops/calls/{call_id}/accept",
            headers=BROWSER,
            json={"requestId": "dec-acc-1", "expectedVersion": offer["version"], "allowLiveAssist": True},
        )
        assert acc.status_code == 202
        while asyncio.run(voice_service.process_next_job()):
            if voice_service.sessions[call_id].staff_leg_token:
                break
        staff_tok = voice_service.sessions[call_id].staff_leg_token
        assert staff_tok is not None

        staff_uuid = voice_service.sessions[call_id].staff_leg_uuid
        s_acc = json.dumps({"uuid": staff_uuid}).encode()
        if no_answer:
            no_ans_body = json.dumps({"uuid": staff_uuid, "status": "unanswered", "timestamp": "2026-11-28T12:00:00Z"}).encode()
            ev1 = hook.post(f"/webhooks/vonage/events/{staff_tok}", content=no_ans_body, headers={"Authorization": _sign_vonage(no_ans_body)})
            assert ev1.status_code == 200
            ev2 = hook.post(f"/webhooks/vonage/events/{staff_tok}", content=no_ans_body, headers={"Authorization": _sign_vonage(no_ans_body)})
            assert ev2.json().get("duplicate") is True
            cb_snap = staff.get(f"/api/ops/cases/{case_id}").json()
            assert cb_snap["activeCall"]["state"] == "callback"
            late_accept = hook.post(f"/webhooks/vonage/staff-answer/{staff_tok}", content=s_acc, headers={"Authorization": _sign_vonage(s_acc)})
            assert late_accept.status_code == 200
            assert all(a["action"] != "connect" for a in late_accept.json())
            return

        with hook.websocket_connect(f"/webhooks/vonage/media/{ext_media}", headers=ext_ep["headers"]) as ext_ws:
            r_s = hook.post(f"/webhooks/vonage/staff-answer/{staff_tok}", content=s_acc, headers={"Authorization": _sign_vonage(s_acc)})
            s_ep = next(a for a in r_s.json() if a["action"] == "connect")["endpoint"][0]
            s_media = s_ep["uri"].split("/webhooks/vonage/media/")[1]

            with hook.websocket_connect(f"/webhooks/vonage/media/{s_media}", headers=s_ep["headers"]) as staff_ws:
                assert json.loads(ext_ws.receive_text()) == {"action": "clear"}
                assert voice_service.sessions[call_id].mode == "staff_only"

                pcm_a = b"\x01\x02" * 160
                ext_ws.send_bytes(pcm_a)
                assert staff_ws.receive_bytes() == pcm_a

                pcm_b = b"\x03\x04" * 160
                staff_ws.send_bytes(pcm_b)
                assert ext_ws.receive_bytes() == pcm_b

                ext_ws.send_text(json.dumps({"event": "transcript", "text": "Should not be recorded", "isFinal": True}))
                with transaction() as db:
                    tr_count = db.execute("SELECT COUNT(*) FROM events WHERE case_id=? AND type='transcript.segment'", (case_id,)).fetchone()[0]
                    assert tr_count == 0


def test_clickhouse_outage_fallback_and_sqlite_vector_mirror(deep_env, monkeypatch):
    monkeypatch.setattr(settings, "clickhouse_host", "unreachable.clickhouse.invalid")
    monkeypatch.setattr(settings, "google_api_key", f"mock-fallback-{secrets.token_hex(4)}")
    monkeypatch.setattr(settings, "gemini_embedding_model", "gemini-embedding-2")

    def boom(*args, **kwargs):
        raise TimeoutError("ClickHouse Cloud timeout")

    monkeypatch.setattr(knowledge, "connect", boom)
    monkeypatch.setattr(knowledge, "embedding", lambda text: [1.0, 0.0, 0.0, 0.0])

    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as voice_client:
        _login(guest, "guest", S09_RESV)
        _login(staff, "staff")

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "ch-fb-1", "issueType": "internet", "text": "No internet on Kanalblick 1.2"},
        )
        case_id = created.json()["caseId"]

        vhdr = {"Authorization": f"Bearer {settings.voice_service_token}"}
        ev_res = voice_client.post(
            f"/api/internal/voice/cases/{case_id}/evidence",
            headers=vhdr,
            json={"orgId": ORG, "query": "Which router is installed?"},
        )
        assert ev_res.status_code == 200
        assert ev_res.json()["source"] == "case"

        chat_res = staff.post(
            "/api/ops/agent/chat",
            headers=BROWSER,
            json={"scopeType": "situation", "scopeId": "S09", "message": "Which router is in Kanalblick 1.2?"},
        )
        assert chat_res.status_code == 200
        assert "FRITZ!Box" in chat_res.json()["reply"] or chat_res.json()["citations"]

        with transaction(write=True) as db:
            db.execute(
                """INSERT INTO knowledge_vectors
                   (org, revision, source_id, scope_id, effective_at, model, dimensions, excerpt, embedding)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    ORG,
                    import_pack.REVISION,
                    "kne-mirror-test",
                    "unt-467bd4d4d64f",
                    "2026-11-13T16:22:00",
                    "gemini-embedding-2",
                    4,
                    "Local mirror confirms FRITZ!Box 5590 Fiber router.",
                    json.dumps([1.0, 0.0, 0.0, 0.0]),
                ),
            )
        knowledge.invalidate_cache()
        hits = knowledge.search(ORG, import_pack.REVISION, ["unt-467bd4d4d64f"], "router")
        assert len(hits) == 1
        assert hits[0][0] == "kne-mirror-test"
        assert isinstance(hits[0][2], datetime)
        assert hits[0][2].tzinfo is not None

        ev_mirror = voice_client.post(
            f"/api/internal/voice/cases/{case_id}/evidence",
            headers=vhdr,
            json={"orgId": ORG, "query": "Which router is installed?"},
        )
        assert ev_mirror.status_code == 200
        assert ev_mirror.json()["source"] == "clickhouse"
        assert staff.get(f"/api/ops/cases/{case_id}").status_code == 200


def test_vonage_wsbridge_handshake_clock_skew_and_speech_code_fallback(deep_env):
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff", phone="+491550000999")
        pcode = guest.post("/api/guest/phone-code", headers=BROWSER, json={}).json()["code"]

        ans_body = json.dumps({"uuid": "leg-wsb-1"}).encode()
        future_iat_tok = jwt.encode(
            {"payload_hash": hashlib.sha256(ans_body).hexdigest(), "iat": int(time.time()) + 5, "exp": int(time.time()) + 300},
            VOICE_SECRET,
            algorithm="HS256",
        )
        ans = hook.post(
            "/webhooks/vonage/answer",
            content=ans_body,
            headers={"Authorization": f"Bearer {future_iat_tok}", "Content-Type": "application/json"},
        )
        assert ans.status_code == 200
        leg_token = ans.json()[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]

        empty_dtmf = json.dumps({"uuid": None, "dtmf": {"digits": "", "timed_out": True}}).encode()
        r_code = hook.post(
            f"/webhooks/vonage/input/{leg_token}?step=code",
            content=empty_dtmf,
            headers={"Authorization": _sign_vonage(empty_dtmf)},
        )
        assert r_code.status_code == 200
        assert "speak the six digits" in r_code.json()[0]["text"]
        ep = next(a for a in r_code.json() if a["action"] == "connect")["endpoint"][0]
        media_tok = ep["uri"].split("/webhooks/vonage/media/")[1]

        word_map = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine"}
        spoken = " ".join(word_map[ch] for ch in pcode)

        with hook.websocket_connect(
            f"/webhooks/vonage/media/{media_tok}",
            headers={"Sec-WebSocket-Protocol": "WSBRIDGE"},
        ) as ws:
            ws.send_text(json.dumps({
                "event": "websocket:connected",
                "content-type": "audio/l16;rate=16000",
                **ep["headers"],
            }))
            ws.send_text(json.dumps({"event": "transcript", "text": spoken, "isFinal": True}))
            assert len(ws.receive_bytes()) > 0
            ws.send_text(json.dumps({"event": "transcript", "text": "yes", "isFinal": True}))
            assert len(ws.receive_bytes()) > 0
            ws.send_text(json.dumps({
                "event": "transcript",
                "text": "The boiler shows F.28 and radiators are cold.",
                "isFinal": True,
            }))
            case_id = None
            for _ in range(50):
                items = staff.get("/api/ops/cases").json()["items"]
                if items:
                    case_id = items[0]["caseId"]
                    snap = staff.get(f"/api/ops/cases/{case_id}").json()
                    if len(snap["messages"]) >= 2:
                        break
                time.sleep(0.05)
            assert case_id is not None


def _synth_dtmf_tone(key: str, duration_ms: int = 100) -> bytes:
    import math, struct
    from app.voice.dtmf import HIGH_FREQS, KEYPAD, LOW_FREQS, SAMPLE_RATE

    f_low = f_high = 0.0
    for r, row in enumerate(KEYPAD):
        for c_idx, val in enumerate(row):
            if val == key:
                f_low = LOW_FREQS[r]
                f_high = HIGH_FREQS[c_idx]
    n = int(SAMPLE_RATE * duration_ms / 1000)
    samples = [
        int(10000 * (math.sin(2 * math.pi * f_low * i / SAMPLE_RATE) + math.sin(2 * math.pi * f_high * i / SAMPLE_RATE)))
        for i in range(n)
    ]
    return struct.pack(f"<{n}h", *samples)


def test_inband_dtmf_keypad_verification_over_websocket_audio(deep_env):
    from app.voice.dtmf import InbandDtmfDecoder

    dec = InbandDtmfDecoder()
    silence = b"\x00\x00" * 800
    all_keys = "0123456789*#"
    decoded = []
    for k in all_keys:
        decoded.extend(dec.feed(_synth_dtmf_tone(k, 100) + silence))
    assert "".join(decoded) == all_keys

    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff", phone="+491550000999")
        pcode = guest.post("/api/guest/phone-code", headers=BROWSER, json={}).json()["code"]

        ans_body = json.dumps({"uuid": "leg-inband-1"}).encode()
        ans = hook.post("/webhooks/vonage/answer", content=ans_body, headers={"Authorization": _sign_vonage(ans_body)})
        leg_token = ans.json()[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]

        empty_dtmf = json.dumps({"uuid": None, "dtmf": {"digits": "", "timed_out": True}}).encode()
        r_code = hook.post(f"/webhooks/vonage/input/{leg_token}?step=code", content=empty_dtmf, headers={"Authorization": _sign_vonage(empty_dtmf)})
        ep = next(a for a in r_code.json() if a["action"] == "connect")["endpoint"][0]
        media_tok = ep["uri"].split("/webhooks/vonage/media/")[1]
        call_id = ep["headers"]["x-arbio-call-id"]

        with hook.websocket_connect(f"/webhooks/vonage/media/{media_tok}", headers={"Sec-WebSocket-Protocol": "WSBRIDGE"}) as ws:
            ws.send_text(json.dumps({"event": "websocket:connected", "content-type": "audio/l16;rate=16000", **ep["headers"]}))
            for digit in pcode:
                ws.send_bytes(_synth_dtmf_tone(digit, 100))
                ws.send_bytes(silence)
            assert len(ws.receive_bytes()) > 0
            assert voice_service.sessions[call_id].mode == "voice_consent"

            ws.send_bytes(_synth_dtmf_tone("1", 100))
            ws.send_bytes(silence)
            assert len(ws.receive_bytes()) > 0
            assert voice_service.sessions[call_id].mode == "autonomous"
            assert voice_service.sessions[call_id].caller_consented is True


def test_instant_caller_id_fast_path_and_staff_timeout(deep_env):
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff", phone="+491550000999")
        with transaction(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO cases_contacts(org, reservation, id, email, phone) VALUES (?,?,?,?,?)",
                (ORG, S01_RESV, "guest", "guest@example.test", "+4915560798341"),
            )

        ans_body = json.dumps({"uuid": "leg-fast-1", "from": "4915560798341"}).encode()
        ans = hook.post(
            "/webhooks/vonage/answer",
            content=ans_body,
            headers={"Authorization": _sign_vonage(ans_body)},
        )
        assert ans.status_code == 200
        ep = next(a for a in ans.json() if a["action"] == "connect")["endpoint"][0]
        media_tok = ep["uri"].split("/webhooks/vonage/media/")[1]
        call_id = ep["headers"]["x-arbio-call-id"]
        assert voice_service.sessions[call_id].mode == "autonomous"
        assert voice_service.sessions[call_id].caller_consented is True
        assert voice_service.sessions[call_id].reservation_id == S01_RESV

        with hook.websocket_connect(f"/webhooks/vonage/media/{media_tok}", headers={"Sec-WebSocket-Protocol": "WSBRIDGE"}) as ext_ws:
            ext_ws.send_text(json.dumps({"event": "websocket:connected", "content-type": "audio/l16;rate=16000", **ep["headers"]}))
            ext_ws.send_text(json.dumps({"event": "transcript", "text": "hello", "isFinal": True}))
            assert len(ext_ws.receive_bytes()) > 0
            assert voice_service.sessions[call_id].case_id is None

            ext_ws.send_text(json.dumps({
                "event": "transcript",
                "text": "The boiler is showing error F.28 and we need a human agent right now.",
                "isFinal": True,
            }))
            offer = None
            for _ in range(40):
                items = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
                offer = next((o for o in items if o["callId"] == call_id), None)
                if offer:
                    break
                time.sleep(0.05)
            assert offer is not None

            acc = staff.post(
                f"/api/ops/calls/{call_id}/accept",
                headers=BROWSER,
                json={"requestId": "fast-acc-1", "expectedVersion": offer["version"], "allowLiveAssist": True},
            )
            assert acc.status_code == 202
            while asyncio.run(voice_service.process_next_job()):
                if voice_service.sessions[call_id].staff_leg_token:
                    break
            staff_tok = voice_service.sessions[call_id].staff_leg_token
            assert staff_tok is not None

            staff_uuid = voice_service.sessions[call_id].staff_leg_uuid
            timed_out_staff = json.dumps({"uuid": staff_uuid, "status": "timeout"}).encode()
            r_s = hook.post(
                f"/webhooks/vonage/events/{staff_tok}",
                content=timed_out_staff,
                headers={"Authorization": _sign_vonage(timed_out_staff)},
            )
            assert r_s.status_code == 200
            snapshot = staff.get(f"/api/ops/cases/{offer['caseId']}").json()
            assert snapshot["activeCall"]["state"] == "callback"
