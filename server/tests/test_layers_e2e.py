from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from fastapi.testclient import TestClient

from app import outreach
from app.enroll import issue
from app.import_pack import import_pack
from app.main import app, voice_service
from app.situations import warm_all_apartments
from app.store import now, settings, transaction

ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
S01_RESV = "rsv-3eeb36b503f1"
S04_RESV = "rsv-03585cf0370c"
S02_RESV = "rsv-198d6c3f0eda"
S09_RESV = "rsv-c3c3c18f9dec"
BROWSER = {"Origin": "http://127.0.0.1:5173"}
VONAGE_SECRET = secrets.token_hex(24)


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
def layer_env(tmp_path, monkeypatch):
    if not settings.arbio_pack_path.is_dir():
        pytest.skip("Clone the pinned Arbio pack into var/arbio-pack.")
    monkeypatch.setattr(settings, "database_path", tmp_path / "layers.sqlite3")
    monkeypatch.setattr(settings, "app_origin", "http://127.0.0.1:5173")
    monkeypatch.setattr(settings, "public_webhook_base_url", "https://demo.arbio.example")
    monkeypatch.setattr(settings, "voice_service_token", "layers-shared-voice-token")
    monkeypatch.setattr(settings, "vonage_voice_number", "+12018751194")
    monkeypatch.setattr(settings, "vonage_webhook_signature_secret", VONAGE_SECRET)
    monkeypatch.setattr(settings, "vonage_application_id", "")
    monkeypatch.setattr(settings, "vonage_private_key_path", "")
    monkeypatch.setattr(settings, "gradium_api_key", "")
    monkeypatch.setattr(settings, "google_api_key", "")
    monkeypatch.setattr(settings, "clickhouse_host", "")
    monkeypatch.setattr(settings, "resend_api_key", f"mock-send-{secrets.token_hex(4)}")
    monkeypatch.setattr(settings, "email_from", "onboarding@resend.dev")
    monkeypatch.setattr(settings, "email_reply_domain", "resend.dev")
    monkeypatch.setattr(settings, "enable_voice_worker", False)
    voice_service.sessions.clear()
    voice_service.by_leg_token.clear()
    voice_service.by_leg_uuid.clear()
    voice_service.enable_llm = False
    import_pack(settings.arbio_pack_path)
    with transaction(write=True) as db:
        db.execute(
            "INSERT OR REPLACE INTO cases_contacts VALUES (?,?,?,?,?)",
            (ORG, S01_RESV, "guest", "guest@example.com", "+4915560798341"),
        )
        db.execute(
            "INSERT OR REPLACE INTO cases_contacts VALUES (?,?,?,?,?)",
            (ORG, S01_RESV, "contractor-heating", "tech@example.com", "+4915510030840"),
        )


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


def test_voice_report_defaults_to_a_background_reply(layer_env):
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {settings.voice_service_token}"}
        created = client.post("/api/internal/voice/cases", headers=headers, json={
            "orgId": ORG, "reservationId": S01_RESV, "requestId": "external-voice-report",
            "issueType": "heating", "text": "The radiators are cold.",
        })
        assert created.status_code == 201
        assert asyncio.run(voice_service.process_next_job()) is True
        case_id = created.json()["caseId"]
        case = client.get(f"/api/internal/voice/cases/{case_id}", headers=headers, params={"orgId": ORG})
        assert [m["direction"] for m in case.json()["messages"]] == ["inbound", "outbound"]


def test_layer1_client_call_ticket_eta_outreach_and_timeline(layer_env, monkeypatch):
    sent_emails: list[dict] = []
    spoken_replies: list[str] = []

    async def speak(text):
        spoken_replies.append(text)
        yield bytes(640)

    monkeypatch.setattr(voice_service.speech, "synthesize_pcm16k_chunks", speak)

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"id": "resend-email-001"}

    def fake_post(url, json=None, timeout=10, headers=None):
        sent_emails.append({"url": url, "json": json, "headers": headers})
        return FakeResp()

    monkeypatch.setattr(outreach.httpx, "post", fake_post)

    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff")

        pcode = guest.post("/api/guest/phone-code", headers=BROWSER, json={}).json()
        ans_body = json.dumps({"uuid": "ext-l1-1"}).encode()
        ans = hook.post(
            "/webhooks/vonage/answer",
            content=ans_body,
            headers={"Authorization": _sign_vonage(ans_body), "Content-Type": "application/json"},
        )
        assert ans.status_code == 200
        leg_token = ans.json()[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]

        code_body = json.dumps({"uuid": "ext-l1-1", "dtmf": {"digits": pcode["code"]}}).encode()
        assert hook.post(
            f"/webhooks/vonage/input/{leg_token}?step=code",
            content=code_body,
            headers={"Authorization": _sign_vonage(code_body), "Content-Type": "application/json"},
        ).status_code == 200

        con_body = json.dumps({"uuid": "ext-l1-1", "dtmf": {"digits": "1"}}).encode()
        con = hook.post(
            f"/webhooks/vonage/input/{leg_token}?step=consent",
            content=con_body,
            headers={"Authorization": _sign_vonage(con_body), "Content-Type": "application/json"},
        )
        ep = next(a for a in con.json() if a["action"] == "connect")["endpoint"][0]
        media_tok = ep["uri"].split("/webhooks/vonage/media/")[1]

        report = "The gas boiler is showing error F.28 and the radiators are cold."
        followup = "Is the heating work already assigned?"
        with hook.websocket_connect(f"/webhooks/vonage/media/{media_tok}", headers=ep["headers"]) as ws:
            for text in (report, followup):
                ws.send_json({"event": "transcript", "text": text, "isFinal": True})
                assert len(ws.receive_bytes()) == 640
            case_id = None
            snap = None
            for _ in range(60):
                items = staff.get("/api/ops/cases").json()["items"]
                if items:
                    case_id = items[0]["caseId"]
                    snap = staff.get(f"/api/ops/cases/{case_id}").json()
                    if len(snap["messages"]) >= 4:
                        break
                time.sleep(0.05)
            assert case_id is not None

        assert case_id is not None
        snap = staff.get(f"/api/ops/cases/{case_id}").json()
        assert [m["direction"] for m in snap["messages"]] == ["inbound", "outbound"] * 2
        assert [m["text"] for m in snap["messages"][::2]] == [report, followup]
        assert [m["text"] for m in snap["messages"][1::2]] == spoken_replies
        assert all(m["channel"] == "phone" for m in snap["messages"])
        assert "F.28" in spoken_replies[0] and "radiators" in spoken_replies[0]
        assert "Berlin Property Management" in spoken_replies[0]
        assert asyncio.run(voice_service.process_next_job()) is False

        eta = (now() + timedelta(hours=3)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        create_ticket = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "l1-ticket-1",
                "expectedVersion": snap["version"],
                "type": "create_work",
                "data": {
                    "kind": "Emergency boiler electrode replacement",
                    "detail": "F.28 lockout",
                    "scope": "unit",
                    "ownerTeam": "Berlin Property Management",
                    "dueAt": eta,
                    "blocking": True,
                },
            },
        )
        assert create_ticket.status_code == 202
        v = create_ticket.json()["version"]

        email_out = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "l1-email-1",
                "expectedVersion": v,
                "type": "contact_party",
                "data": {
                    "contactId": "contractor-heating",
                    "channel": "email",
                    "purpose": "Boiler dispatch with ETA",
                    "message": f"Gas boiler F.28 fault in Loft 31. Expected completion target: {eta}.",
                },
            },
        )
        assert email_out.status_code == 202
        v = email_out.json()["version"]

        call_out = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "l1-call-1",
                "expectedVersion": v,
                "type": "contact_party",
                "data": {
                    "contactId": "contractor-heating",
                    "channel": "phone",
                    "purpose": "Urgent contractor call",
                    "message": "Confirm availability for Loft 31 boiler repair today.",
                },
            },
        )
        assert call_out.status_code == 202

        email_job = outreach.claim()
        assert email_job is not None
        outreach.send(email_job)
        assert len(sent_emails) == 1
        assert sent_emails[0]["json"]["to"] == ["tech@example.com"]
        assert "F.28" in sent_emails[0]["json"]["text"]

        processed_phone = False
        for _ in range(5):
            if not asyncio.run(voice_service.process_next_job()):
                break
            processed_phone = True
        assert processed_phone

        final_case = staff.get(f"/api/ops/cases/{case_id}").json()
        ticket = next(w for w in final_case["workItems"] if w["kind"] == "Emergency boiler electrode replacement")
        assert ticket["dueAt"] == eta and ticket["detail"] == "F.28 lockout"
        assert any(e["sourceType"] == "work_ticket" and "F.28 lockout" in e["excerpt"] for e in final_case["evidence"])
        assert any(c["channel"] == "email" and c["status"] == "accepted" for c in final_case["communications"])
        assert any(c["channel"] == "phone" for c in final_case["communications"])

        s01_timeline = staff.get("/api/ops/situations/S01").json()
        assert case_id in s01_timeline["liveCaseIds"]
        assert any("Boiler dispatch with ETA" in ev["title"] or ev["channel"] == "gmail" for ev in s01_timeline["events"])


def test_layer2_urgent_handoff_realtime_transcription_auto_rag_and_text_alert(layer_env):
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as hook:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff")

        created = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={
                "requestId": "l2-urgent-1",
                "issueType": "heating",
                "text": "Urgent: 15 degrees with toddler and boiler F.28 failed again.",
            },
        )
        case_id = created.json()["caseId"]
        pcode = guest.post("/api/guest/phone-code", headers=BROWSER, json={"caseId": case_id}).json()

        ans_body = json.dumps({"uuid": "ext-l2-1"}).encode()
        ans = hook.post(
            "/webhooks/vonage/answer",
            content=ans_body,
            headers={"Authorization": _sign_vonage(ans_body), "Content-Type": "application/json"},
        )
        leg_token = ans.json()[1]["eventUrl"][0].split("/webhooks/vonage/input/")[1].split("?")[0]
        code_body = json.dumps({"uuid": "ext-l2-1", "dtmf": {"digits": pcode["code"]}}).encode()
        hook.post(
            f"/webhooks/vonage/input/{leg_token}?step=code",
            content=code_body,
            headers={"Authorization": _sign_vonage(code_body), "Content-Type": "application/json"},
        )
        con_body = json.dumps({"uuid": "ext-l2-1", "dtmf": {"digits": "1"}}).encode()
        con = hook.post(
            f"/webhooks/vonage/input/{leg_token}?step=consent",
            content=con_body,
            headers={"Authorization": _sign_vonage(con_body), "Content-Type": "application/json"},
        )
        ep = next(a for a in con.json() if a["action"] == "connect")["endpoint"][0]
        ext_media = ep["uri"].split("/webhooks/vonage/media/")[1]
        call_id = ep["headers"]["x-arbio-call-id"]

        with hook.websocket_connect(f"/webhooks/vonage/media/{ext_media}", headers=ep["headers"]) as ext_ws:
            ext_ws.send_text(json.dumps({
                "event": "transcript",
                "text": "This is urgent, we want a hotel relocation and a human agent right now.",
                "isFinal": True,
            }))
            offer = None
            for _ in range(30):
                items = staff.get("/api/ops/calls?mode=handoff_pending").json()["items"]
                offer = next((o for o in items if o["callId"] == call_id), None)
                if offer:
                    break
                time.sleep(0.05)
            assert offer is not None

            acc = staff.post(
                f"/api/ops/calls/{call_id}/accept",
                headers=BROWSER,
                json={"requestId": "l2-acc-1", "expectedVersion": offer["version"], "allowLiveAssist": True},
            )
            assert acc.status_code == 202
            while asyncio.run(voice_service.process_next_job()):
                if voice_service.sessions[call_id].staff_leg_token:
                    break
            staff_tok = voice_service.sessions[call_id].staff_leg_token
            assert staff_tok is not None

            s_body = json.dumps({"uuid": voice_service.sessions[call_id].staff_leg_uuid}).encode()
            r_s = hook.post(
                f"/webhooks/vonage/staff-answer/{staff_tok}",
                content=s_body,
                headers={"Authorization": _sign_vonage(s_body), "Content-Type": "application/json"},
            )
            sep = next(a for a in r_s.json() if a["action"] == "connect")["endpoint"][0]
            s_media = sep["uri"].split("/webhooks/vonage/media/")[1]

            with hook.websocket_connect(f"/webhooks/vonage/media/{s_media}", headers=sep["headers"]) as staff_ws:
                assert json.loads(ext_ws.receive_text()) == {"action": "clear"}
                ext_ws.send_text(json.dumps({
                    "event": "transcript",
                    "text": "What boiler repair happened earlier and what equipment is in the apartment?",
                    "isFinal": True,
                }))
                snap = None
                for _ in range(30):
                    cur = staff.get(f"/api/ops/cases/{case_id}").json()
                    if cur["latestSuggestion"] is not None:
                        snap = cur
                        break
                    time.sleep(0.05)
                assert snap is not None
                assert snap["latestSuggestion"]["evidenceIds"]
                assert any(c["purpose"] == "Auto RAG info text" and c["status"] == "sent" for c in snap["communications"])
                assert any(e["sourceType"] == "auto_text_notification" for e in snap["evidence"])
                guest_view = guest.get(f"/api/guest/cases/{case_id}").json()
                assert "latestSuggestion" not in guest_view
                assert "evidence" not in guest_view


def test_layer3_shared_building_repair_followups_and_automation_metrics(layer_env):
    with TestClient(app) as g_s04, TestClient(app) as g_s02, TestClient(app) as g_s09, TestClient(app) as staff:
        _login(g_s04, "guest", S04_RESV)
        _login(g_s02, "guest", S02_RESV)
        _login(g_s09, "guest", S09_RESV)
        _login(staff, "staff")

        c1 = g_s04.post("/api/guest/cases", headers=BROWSER, json={"requestId": "sh-1", "issueType": "heating", "text": "No hot water in VH flat 21."}).json()["caseId"]
        c2 = g_s02.post("/api/guest/cases", headers=BROWSER, json={"requestId": "sh-2", "issueType": "heating", "text": "Cold shower in VH Studio 11 too."}).json()["caseId"]

        snap1 = staff.get(f"/api/ops/cases/{c1}").json()
        due = (now() + timedelta(hours=2)).isoformat()
        shared = staff.post(
            f"/api/ops/cases/{c1}/actions",
            headers=BROWSER,
            json={
                "requestId": "sh-work-1",
                "expectedVersion": snap1["version"],
                "type": "create_work",
                "data": {
                    "kind": "VH central heating pump repair",
                    "scope": "building",
                    "ownerTeam": "HV Brandl",
                    "dueAt": due,
                    "blocking": True,
                },
            },
        )
        assert shared.status_code == 202

        snap2 = staff.get(f"/api/ops/cases/{c2}").json()
        assert any(w["kind"] == "VH central heating pump repair" and w["scope"] == "building" for w in snap2["workItems"])

        fu = staff.post(
            f"/api/ops/cases/{c1}/actions",
            headers=BROWSER,
            json={
                "requestId": "sh-fu-1",
                "expectedVersion": shared.json()["version"],
                "type": "schedule_followup",
                "data": {"dueAt": (now() - timedelta(minutes=1)).isoformat(), "purpose": "Check HV Brandl restoration"},
            },
        )
        assert fu.status_code == 202
        outreach.process_followups()
        after_fu = staff.get(f"/api/ops/cases/{c1}").json()
        assert any(e["sourceType"] == "followup_due" for e in after_fu["evidence"])

        for idx in range(4):
            rc = g_s09.post("/api/guest/cases", headers=BROWSER, json={"requestId": f"auto-{idx}", "issueType": "internet", "text": "Wifi check"}).json()["caseId"]
            rs = staff.get(f"/api/ops/cases/{rc}").json()
            w = rs["workItems"][0]
            r1 = staff.post(f"/api/ops/cases/{rc}/actions", headers=BROWSER, json={"requestId": f"ad-{idx}", "expectedVersion": rs["version"], "type": "update_work", "data": {"workId": w["workId"], "status": "done", "ownerTeam": w["ownerTeam"], "dueAt": w["dueAt"], "evidenceIds": []}})
            r2 = staff.post(f"/api/ops/cases/{rc}/actions", headers=BROWSER, json={"requestId": f"ac-{idx}", "expectedVersion": r1.json()["version"], "type": "record_observation", "data": {"kind": "guest_confirmation", "sourceRef": "portal", "summary": "Guest confirmed wifi restored."}})
            r3 = staff.post(f"/api/ops/cases/{rc}/actions", headers=BROWSER, json={"requestId": f"au-{idx}", "expectedVersion": r2.json()["version"], "type": "send_update", "data": {"channel": "web", "text": "Glad your internet is back."}})
            assert r3.status_code == 202

        metrics = staff.get("/api/ops/metrics").json()
        assert metrics["autonomousCompleted"] >= 4
        assert metrics["totalCases"] >= 6


def test_data_ontology_11_files_prerender_and_employee_rag_chat(layer_env):
    asyncio.run(warm_all_apartments())
    with transaction() as db:
        cached_count = db.execute("SELECT COUNT(*) FROM intel_cache").fetchone()[0]
        assert cached_count >= 14

    with TestClient(app) as staff:
        _login(staff, "staff")

        s04 = staff.get("/api/ops/situations/S04").json()
        assert any(ev["channel"] == "gmail" and "Vorderhaus" in ev["title"] for ev in s04["events"])

        s02 = staff.get("/api/ops/situations/S02").json()
        assert any("9%" in ev["title"] or "9%" in ev["detail"] for ev in s02["events"])

        s08 = staff.get("/api/ops/situations/S08").json()
        assert any("Double booking" in ev["title"] for ev in s08["events"])

        rag = staff.post(
            "/api/ops/agent/chat",
            headers=BROWSER,
            json={
                "scopeType": "situation",
                "scopeId": "S04",
                "message": "Are there unread emails about heating in Vorderhaus and who is on duty Saturday in Berlin?",
            },
        )
        assert rag.status_code == 200
        body = rag.json()
        assert body["reply"]
        assert len(body["citations"]) > 0
