from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import jwt
from fastapi.testclient import TestClient
from svix.webhooks import Webhook

from app.import_pack import import_pack
from tests.conftest import ORG_ID, enroll_client, seed_s09_and_s01


def _sign_vonage(raw_body: bytes, secret: str) -> str:
    payload = {
        "iat": int(time.time()),
        "exp": int(time.time()) + 300,
        "payload_hash": hashlib.sha256(raw_body).hexdigest(),
    }
    return "Bearer " + jwt.encode(payload, secret, algorithm="HS256")


def _sign_svix(raw_body: str, secret: str, msg_id: str) -> dict[str, str]:
    ts = datetime.now(timezone.utc)
    sig = Webhook(secret).sign(msg_id, ts, raw_body)
    return {
        "svix-id": msg_id,
        "svix-timestamp": str(int(ts.timestamp())),
        "svix-signature": sig,
        "content-type": "application/json",
    }


def test_vonage_signed_inbound_handoff_dual_leg_relay_and_pause_assist(make_app) -> None:
    app = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="", GRADIUM_API_KEY="")
    import_pack(
        Path(app.state.settings.resolved_pack_path),
        app.state.settings,
        db=app.state.db,
        verify_revision=True,
        use_clickhouse=False,
        use_embeddings=False,
    )
    seed_s09_and_s01(app)
    app.state.engine.enable_llm = False
    secret = app.state.settings.vonage_webhook_signature_secret

    guest = enroll_client(app, role="guest", reservation_id="rsv-c3c3c18f9dec")
    staff = enroll_client(app, role="staff", staff_id="cnt_staff_lena", team="Guest Communication")

    created = guest.post(
        "/api/guest/cases",
        json={"requestId": "v-case-1", "issueType": "wifi", "text": "Internet down"},
        headers={"Origin": "http://localhost:3000"},
    ).json()
    case_id = created["caseId"]
    phone_code = guest.post(
        "/api/guest/phone-code",
        json={"caseId": case_id},
        headers={"Origin": "http://localhost:3000"},
    ).json()["code"]

    raw_client = TestClient(app)

    # Unsigned webhook rejected
    unsigned = raw_client.post("/webhooks/vonage/answer", json={"uuid": "ext-leg-1"})
    assert unsigned.status_code == 401

    # Signed answer returns disclosure + keypad input NCCO
    answer_body = json.dumps({"uuid": "ext-leg-1", "to": "+49300000000"}).encode("utf-8")
    ans = raw_client.post(
        "/webhooks/vonage/answer",
        content=answer_body,
        headers={
            "Authorization": _sign_vonage(answer_body, secret),
            "Content-Type": "application/json",
        },
    )
    assert ans.status_code == 200
    ncco = ans.json()
    assert ncco[1]["action"] == "input"
    input_url = ncco[1]["eventUrl"][0]
    leg_token = input_url.split("/webhooks/vonage/input/")[1].split("?")[0]

    # Step 1: submit 6-digit portal code -> returns distinct consent prompt
    code_body = json.dumps({"uuid": "ext-leg-1", "dtmf": {"digits": phone_code}}).encode("utf-8")
    step_code = raw_client.post(
        f"/webhooks/vonage/input/{leg_token}?step=code",
        content=code_body,
        headers={
            "Authorization": _sign_vonage(code_body, secret),
            "Content-Type": "application/json",
        },
    )
    assert step_code.status_code == 200
    assert "step=consent" in step_code.json()[1]["eventUrl"][0]

    # Step 2: consent=1 -> returns 16 kHz WSS connect NCCO with leg-bound media token
    consent_body = json.dumps({"uuid": "ext-leg-1", "dtmf": {"digits": "1"}}).encode("utf-8")
    step_consent = raw_client.post(
        f"/webhooks/vonage/input/{leg_token}?step=consent",
        content=consent_body,
        headers={
            "Authorization": _sign_vonage(consent_body, secret),
            "Content-Type": "application/json",
        },
    )
    assert step_consent.status_code == 200
    connect_action = next(a for a in step_consent.json() if a["action"] == "connect")
    endpoint = connect_action["endpoint"][0]
    assert endpoint["content-type"] == "audio/l16;rate=16000"
    ext_media_token = endpoint["uri"].split("/webhooks/vonage/media/")[1]
    ext_ws_headers = endpoint["headers"]

    call_id = ext_ws_headers["x-arbio-call-id"]

    # Connect external leg WebSocket
    with raw_client.websocket_connect(
        f"/webhooks/vonage/media/{ext_media_token}",
        headers=ext_ws_headers,
    ) as ext_ws:
        # Caller asks for a human -> moves to handoff_pending while keeping guest connected
        ext_ws.send_text(
            json.dumps(
                {
                    "event": "transcript",
                    "text": "Please let me speak to a person about my Wi-Fi.",
                    "isFinal": True,
                }
            )
        )
        offer = None
        for _ in range(30):
            offers = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
            offer = next((o for o in offers if o["callId"] == call_id), None)
            if offer is not None:
                break
            time.sleep(0.05)
        assert offer is not None
        assert offer["caseId"] == case_id

        # Staff accepts the call with live assist enabled
        accepted = staff.post(
            f"/api/ops/calls/{call_id}/accept",
            json={
                "requestId": "req-accept-1",
                "expectedVersion": offer["version"],
                "allowLiveAssist": True,
            },
            headers={"Origin": "http://localhost:3000"},
        )
        assert accepted.status_code == 202
        assert accepted.json()["mode"] == "staff_assist"

        with app.state.db.read() as conn:
            staff_leg_token = conn.execute(
                "SELECT leg_token_staff FROM calls WHERE call_id = ?", (call_id,)
            ).fetchone()["leg_token_staff"]
        assert staff_leg_token is not None

        # Staff presses 1 to accept on second phone -> gets staff WSS media token
        s_body = json.dumps({"uuid": "staff-leg-1", "dtmf": {"digits": "1"}}).encode("utf-8")
        s_input = raw_client.post(
            f"/webhooks/vonage/input/{staff_leg_token}?step=staff_accept",
            content=s_body,
            headers={
                "Authorization": _sign_vonage(s_body, secret),
                "Content-Type": "application/json",
            },
        )
        assert s_input.status_code == 200
        s_connect = next(a for a in s_input.json() if a["action"] == "connect")
        s_endpoint = s_connect["endpoint"][0]
        staff_media_token = s_endpoint["uri"].split("/webhooks/vonage/media/")[1]
        staff_ws_headers = s_endpoint["headers"]

        with raw_client.websocket_connect(
            f"/webhooks/vonage/media/{staff_media_token}",
            headers=staff_ws_headers,
        ) as staff_ws:
            # External WS receives {"action":"clear"} immediately on handoff cutover
            clear_msg = json.loads(ext_ws.receive_text())
            assert clear_msg == {"action": "clear"}

            # Bidirectional human audio relay (only opposite person's PCM audio)
            caller_pcm = b"\x01\x02" * 320
            staff_pcm = b"\x03\x04" * 320
            ext_ws.send_bytes(caller_pcm)
            assert staff_ws.receive_bytes() == caller_pcm
            staff_ws.send_bytes(staff_pcm)
            assert ext_ws.receive_bytes() == staff_pcm

            # Caller asks which router is installed -> private ClickHouse suggestion pushed to staff!
            ext_ws.send_text(
                json.dumps(
                    {
                        "event": "transcript",
                        "text": "Which router model is supposed to be in the cupboard?",
                        "isFinal": True,
                    }
                )
            )
            ops_case = None
            for _ in range(30):
                candidate = staff.get(f"/api/ops/cases/{case_id}").json()
                if candidate["latestSuggestion"] is not None:
                    ops_case = candidate
                    break
                time.sleep(0.05)
            assert ops_case is not None
            assert ops_case["latestSuggestion"] is not None
            assert "FRITZ!Box 5590 Fiber" in ops_case["latestSuggestion"]["summary"]
            assert len(ops_case["latestSuggestion"]["evidenceIds"]) >= 1

            # Guest projection NEVER leaks private suggestions or staff evidence
            guest_proj = guest.get(f"/api/guest/cases/{case_id}").json()
            assert "latestSuggestion" not in guest_proj
            assert "evidence" not in guest_proj

            # Pause assist switches to staff_only while human audio relay keeps working
            paused = staff.post(
                f"/api/ops/calls/{call_id}/pause-assist",
                json={
                    "requestId": "req-pause-1",
                    "expectedVersion": ops_case["activeCall"]["version"],
                },
                headers={"Origin": "http://localhost:3000"},
            )
            assert paused.status_code == 200
            assert paused.json()["mode"] == "staff_only"

            ext_ws.send_bytes(caller_pcm)
            assert staff_ws.receive_bytes() == caller_pcm

            # Manual staff lookup still works during staff_only call
            lookup = staff.post(
                f"/api/ops/cases/{case_id}/actions",
                json={
                    "requestId": "req-lookup-1",
                    "expectedVersion": ops_case["version"],
                    "type": "request_lookup",
                    "data": {"callId": call_id, "question": "What router replaced the Vodafone Station?"},
                },
                headers={"Origin": "http://localhost:3000"},
            )
            assert lookup.status_code == 202
            sse = staff.get(f"/api/ops/cases/{case_id}/events?once=true").text
            assert "event: suggestion.updated" in sse


def test_decline_transcription_unverified_caller_and_staff_no_answer(make_app) -> None:
    app = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="", GRADIUM_API_KEY="")
    seed_s09_and_s01(app)
    secret = app.state.settings.vonage_webhook_signature_secret
    guest = enroll_client(app, role="guest", reservation_id="rsv-c3c3c18f9dec")
    staff = enroll_client(app, role="staff", staff_id="cnt_staff_lena", team="Guest Communication")
    raw_client = TestClient(app)

    # 1) Unverified caller pressing 0 gets null caseId and generic brief
    b0 = json.dumps({"uuid": "unv-1"}).encode("utf-8")
    n0 = raw_client.post(
        "/webhooks/vonage/answer",
        content=b0,
        headers={"Authorization": _sign_vonage(b0, secret), "Content-Type": "application/json"},
    ).json()
    lt0 = n0[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]
    d0 = json.dumps({"uuid": "unv-1", "dtmf": {"digits": "0"}}).encode("utf-8")
    r0 = raw_client.post(
        f"/webhooks/vonage/input/{lt0}?step=code",
        content=d0,
        headers={"Authorization": _sign_vonage(d0, secret), "Content-Type": "application/json"},
    )
    assert r0.status_code == 200
    offers = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
    unv_offer = next(o for o in offers if o["caseId"] is None)
    assert unv_offer["evidenceIds"] == []

    # 2) Verified caller declining transcription (digit 2) gets staff_only on accept, and staff no-answer creates callback
    case_id = guest.post(
        "/api/guest/cases",
        json={"requestId": "c-dec-1", "issueType": "wifi", "text": "Need help"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]
    code = guest.post(
        "/api/guest/phone-code",
        json={"caseId": case_id},
        headers={"Origin": "http://localhost:3000"},
    ).json()["code"]

    b1 = json.dumps({"uuid": "dec-1"}).encode("utf-8")
    n1 = raw_client.post(
        "/webhooks/vonage/answer",
        content=b1,
        headers={"Authorization": _sign_vonage(b1, secret), "Content-Type": "application/json"},
    ).json()
    lt1 = n1[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]
    dc = json.dumps({"uuid": "dec-1", "dtmf": {"digits": code}}).encode("utf-8")
    raw_client.post(
        f"/webhooks/vonage/input/{lt1}?step=code",
        content=dc,
        headers={"Authorization": _sign_vonage(dc, secret), "Content-Type": "application/json"},
    )
    dd = json.dumps({"uuid": "dec-1", "dtmf": {"digits": "2"}}).encode("utf-8")
    rc = raw_client.post(
        f"/webhooks/vonage/input/{lt1}?step=consent",
        content=dd,
        headers={"Authorization": _sign_vonage(dd, secret), "Content-Type": "application/json"},
    )
    assert rc.status_code == 200
    call_id = next(a for a in rc.json() if a["action"] == "connect")["endpoint"][0]["headers"]["x-arbio-call-id"]

    # Staff accepts with allowLiveAssist=True, but caller declined -> enforced as staff_only!
    offer = next(o for o in staff.get("/api/ops/calls").json()["items"] if o["callId"] == call_id)
    acc = staff.post(
        f"/api/ops/calls/{call_id}/accept",
        json={"requestId": "acc-dec", "expectedVersion": offer["version"], "allowLiveAssist": True},
        headers={"Origin": "http://localhost:3000"},
    )
    assert acc.status_code == 202
    assert acc.json()["mode"] == "staff_only"

    # Staff phone times out -> creates tracked callback task
    with app.state.db.read() as conn:
        s_tok = conn.execute("SELECT leg_token_staff FROM calls WHERE call_id = ?", (call_id,)).fetchone()["leg_token_staff"]
    ev_body = json.dumps({"uuid": "staff-noans", "status": "timeout"}).encode("utf-8")
    ev = raw_client.post(
        f"/webhooks/vonage/events/{s_tok}",
        content=ev_body,
        headers={"Authorization": _sign_vonage(ev_body, secret), "Content-Type": "application/json"},
    )
    assert ev.status_code == 200
    ops = staff.get(f"/api/ops/cases/{case_id}").json()
    assert any(w["kind"] == "guest_callback" for w in ops["workItems"])


def test_resend_email_lifecycle_out_of_order_bounce_and_inbound_reply(make_app) -> None:
    app = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="", RESEND_API_KEY="")
    seed_s09_and_s01(app)
    app.state.engine.enable_llm = False
    wh_secret = app.state.settings.resend_webhook_secret

    guest = enroll_client(app, role="guest", reservation_id="rsv-c3c3c18f9dec")
    staff = enroll_client(app, role="staff", staff_id="cnt_staff_lena", team="Guest Communication")
    raw_client = TestClient(app)

    case_id = guest.post(
        "/api/guest/cases",
        json={"requestId": "em-1", "issueType": "wifi", "text": "Internet down"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]
    # Drain initial playbook job
    asyncio.run(app.state.worker.run_once())
    ops = staff.get(f"/api/ops/cases/{case_id}").json()

    # Staff takes over, records verified fix + marks work done, then sends closing email
    staff.post(
        f"/api/ops/cases/{case_id}/actions",
        json={
            "requestId": "em-takeover",
            "expectedVersion": ops["version"],
            "type": "take_over",
            "data": {},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    ops = staff.get(f"/api/ops/cases/{case_id}").json()
    obs = staff.post(
        f"/api/ops/cases/{case_id}/actions",
        json={
            "requestId": "em-fix",
            "expectedVersion": ops["version"],
            "type": "record_observation",
            "data": {"kind": "fix_confirmed", "sourceRef": "isp-restored", "summary": "Fiber line restored"},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    ops2 = staff.get(f"/api/ops/cases/{case_id}").json()
    wid = ops2["workItems"][0]["workId"]
    staff.post(
        f"/api/ops/cases/{case_id}/actions",
        json={
            "requestId": "em-work-done",
            "expectedVersion": ops2["version"],
            "type": "update_work",
            "data": {
                "workId": wid,
                "status": "done",
                "ownerTeam": "Guest Communication",
                "dueAt": ops2["workItems"][0]["dueAt"],
                "evidenceIds": [],
            },
        },
        headers={"Origin": "http://localhost:3000"},
    )
    ops3 = staff.get(f"/api/ops/cases/{case_id}").json()
    # Send closing update via email
    sent_act = staff.post(
        f"/api/ops/cases/{case_id}/actions",
        json={
            "requestId": "em-send-close",
            "expectedVersion": ops3["version"],
            "type": "send_update",
            "data": {"channel": "email", "text": "Your internet is confirmed back."},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    assert sent_act.status_code == 202
    comm_id = sent_act.json()["communicationId"]

    # Process outreach job -> status becomes accepted (NOT yet closed!)
    while asyncio.run(app.state.worker.run_once()):
        pass
    ops4 = staff.get(f"/api/ops/cases/{case_id}").json()
    assert ops4["status"] != "closed"
    comm = next(c for c in ops4["communications"] if c["communicationId"] == comm_id)
    assert comm["status"] == "accepted"
    provider_id = comm["providerId"]

    # Unsigned webhook rejected
    assert raw_client.post("/webhooks/resend", json={"type": "email.delivered"}).status_code == 401

    # Delivered webhook closes the case
    deliv_payload = json.dumps({"type": "email.delivered", "data": {"email_id": provider_id}})
    r_del = raw_client.post(
        "/webhooks/resend",
        content=deliv_payload,
        headers=_sign_svix(deliv_payload, wh_secret, "msg_deliv_1"),
    )
    assert r_del.status_code == 200
    assert staff.get(f"/api/ops/cases/{case_id}").json()["status"] == "closed"

    # Delayed out-of-order email.sent & duplicate webhook do NOT regress delivered state
    sent_payload = json.dumps({"type": "email.sent", "data": {"email_id": provider_id}})
    r_ooo = raw_client.post(
        "/webhooks/resend",
        content=sent_payload,
        headers=_sign_svix(sent_payload, wh_secret, "msg_ooo_1"),
    )
    assert r_ooo.status_code == 200
    assert r_ooo.json()["ignoredOutOfOrder"] is True
    r_dup = raw_client.post(
        "/webhooks/resend",
        content=deliv_payload,
        headers=_sign_svix(deliv_payload, wh_secret, "msg_deliv_1"),
    )
    assert r_dup.json()["duplicate"] is True

    # Inbound email from unknown sender is queued for staff review
    unmatched = json.dumps(
        {
            "type": "email.received",
            "data": {
                "email_id": "in_unknown_1",
                "from": "stranger@outside.example",
                "to": [f"case+{case_id}@reply.arbio.example"],
                "subject": "Re: update",
                "text": "Random message",
            },
        }
    )
    r_unm = raw_client.post(
        "/webhooks/resend",
        content=unmatched,
        headers=_sign_svix(unmatched, wh_secret, "msg_unm_1"),
    )
    assert r_unm.status_code == 200
    assert r_unm.json()["queuedForReview"] is True

    # Verified guest inbound email reply to case alias matches, redacts PII, and confirms fix
    c3 = guest.post(
        "/api/guest/cases",
        json={"requestId": "em-inreply-case", "issueType": "wifi", "text": "Internet down again"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]
    while asyncio.run(app.state.worker.run_once()):
        pass
    inbound_ok = json.dumps(
        {
            "type": "email.received",
            "data": {
                "email_id": "in_guest_fix_1",
                "from": "Henrik <henrik.test@arbio.example>",
                "to": [f"case+{c3}@reply.arbio.example"],
                "subject": "Re: Arbio Wi-Fi update",
                "text": "It is back now! Reach me at +49 151 99998888 if needed.",
            },
        }
    )
    r_in = raw_client.post(
        "/webhooks/resend",
        content=inbound_ok,
        headers=_sign_svix(inbound_ok, wh_secret, "msg_in_ok_1"),
    )
    assert r_in.status_code == 200
    assert r_in.json()["matched"] is True
    c3_ops = staff.get(f"/api/ops/cases/{c3}").json()
    assert c3_ops["status"] == "closed"
    assert any("[redacted-phone]" in m["text"] for m in c3_ops["messages"])

    # Bounce on a new case leaves the case waiting (never closes)
    c2 = guest.post(
        "/api/guest/cases",
        json={"requestId": "em-bounce-case", "issueType": "wifi", "text": "Wifi issue 2"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]
    while asyncio.run(app.state.worker.run_once()):
        pass
    o2 = staff.get(f"/api/ops/cases/{c2}").json()
    send2 = staff.post(
        f"/api/ops/cases/{c2}/actions",
        json={
            "requestId": "em-send-2",
            "expectedVersion": o2["version"],
            "type": "send_update",
            "data": {"channel": "email", "text": "Update"},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    cid2 = send2.json()["communicationId"]
    while asyncio.run(app.state.worker.run_once()):
        pass
    pid2 = next(
        c["providerId"]
        for c in staff.get(f"/api/ops/cases/{c2}").json()["communications"]
        if c["communicationId"] == cid2
    )
    b_payload = json.dumps({"type": "email.bounced", "data": {"email_id": pid2}})
    rb = raw_client.post(
        "/webhooks/resend",
        content=b_payload,
        headers=_sign_svix(b_payload, wh_secret, "msg_bounce_1"),
    )
    assert rb.status_code == 200
    assert staff.get(f"/api/ops/cases/{c2}").json()["status"] == "waiting"
