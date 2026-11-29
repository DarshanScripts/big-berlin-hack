import json
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app import enroll, import_pack, outreach
from app.main import app, voice_service
from app.store import initialize, new_id, now, settings, transaction

ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
S01_RESV = "rsv-3eeb36b503f1"
S09_RESV = "rsv-c3c3c18f9dec"
BROWSER = {"Origin": "http://127.0.0.1:5173"}


def _login(client: TestClient, role: str, reservation: str | None = None, phone: str | None = None) -> None:
    link = (
        enroll.issue("guest", reservation=reservation)
        if role == "guest"
        else enroll.issue("staff", org=ORG, team="Guest Communication", phone=phone or "+4915510030840")
    )
    tok = parse_qs(urlparse(link).query)["token"][0]
    assert client.post("/api/session/enroll", headers=BROWSER, json={"token": tok}).status_code == 204


@pytest.fixture()
def plan_env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", tmp_path / "plan.sqlite3")
    monkeypatch.setattr(settings, "voice_service_token", f"plan-{secrets.token_hex(8)}")
    monkeypatch.setattr(settings, "enable_voice_worker", False)
    monkeypatch.setattr(settings, "enable_vonage_sip", False)
    monkeypatch.setattr(settings, "resend_api_key", f"mock-plan-{secrets.token_hex(4)}")
    monkeypatch.setattr(settings, "email_from", "ops@arbio.test")
    monkeypatch.setattr(settings, "google_api_key", "")
    monkeypatch.setattr(settings, "clickhouse_host", "")
    monkeypatch.setattr(settings, "transcript_retention_days", 7)
    monkeypatch.setattr(settings, "max_outbound_attempts_per_contact", 2)

    initialize()
    import_pack.import_pack(settings.arbio_pack_path)
    with transaction(write=True) as db:
        db.execute(
            "INSERT OR REPLACE INTO cases_contacts(org, reservation, id, email, phone) VALUES (?,?,?,?,?)",
            (ORG, S01_RESV, "contractor-heating", "contractor@example.test", "+4915510030840"),
        )
        db.execute(
            "INSERT OR REPLACE INTO cases_contacts(org, reservation, id, email, phone) VALUES (?,?,?,?,?)",
            (ORG, S09_RESV, "guest", "guest@example.test", "+4915560798341"),
        )
    voice_service.enable_llm = False
    voice_service.sessions.clear()
    yield


def test_process_restart_reconciles_interrupted_calls_and_queues_callback(plan_env):
    with TestClient(app) as guest, TestClient(app) as staff:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff")
        case_id = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "rec-1", "issueType": "heating", "text": "No heating in Loft 31."},
        ).json()["caseId"]

        with transaction(write=True) as db:
            row = db.execute("SELECT snapshot FROM cases WHERE id=?", (case_id,)).fetchone()
            snap = json.loads(row["snapshot"])
            snap["activeCall"] = {
                "callId": "call-interrupted-1",
                "caseId": case_id,
                "mode": "staff_assist",
                "version": 3,
                "state": "connected",
                "terminalReason": None,
                "summary": "Live call active before restart.",
                "evidenceIds": [],
            }
            db.execute("UPDATE cases SET snapshot=? WHERE id=?", (json.dumps(snap), case_id))
            db.execute(
                "INSERT INTO unlinked_calls VALUES (?,?,?,?)",
                (
                    "call-unlinked-1",
                    ORG,
                    json.dumps({
                        "callId": "call-unlinked-1",
                        "caseId": None,
                        "mode": "handoff_pending",
                        "version": 1,
                        "state": None,
                        "terminalReason": None,
                        "summary": "Unverified caller waiting.",
                        "evidenceIds": [],
                    }),
                    now().isoformat(),
                ),
            )

        reconciled = outreach.reconcile_interrupted_calls()
        assert reconciled == 2

        after = staff.get(f"/api/ops/cases/{case_id}").json()
        assert after["activeCall"]["mode"] == "ended"
        assert after["activeCall"]["state"] == "callback"
        assert after["activeCall"]["terminalReason"] == "process_restarted"
        with transaction() as db:
            fu = db.execute(
                "SELECT payload FROM jobs WHERE case_id=? AND kind='followup' AND state='queued'",
                (case_id,),
            ).fetchone()
            assert fu is not None
            assert json.loads(fu["payload"])["purpose"] == "Interrupted call callback"


def test_transcript_retention_pruning_and_voice_consent_audit(plan_env):
    vhdr = {"Authorization": f"Bearer {settings.voice_service_token}"}
    with TestClient(app) as guest, TestClient(app) as staff, TestClient(app) as worker:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff")
        case_id = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "ret-1", "issueType": "heating", "text": "Cold radiators."},
        ).json()["caseId"]

        assert worker.post(
            "/api/internal/voice/calls/register",
            headers=vhdr,
            json={
                "callId": "call-consent-1",
                "livekitRoom": "call-consent-1",
                "orgId": ORG,
                "reservationId": S01_RESV,
                "caseId": case_id,
                "mode": "autonomous",
                "callerConsented": True,
            },
        ).status_code == 200

        old_ts = (now() - timedelta(days=15)).isoformat()
        fresh_ts = now().isoformat()
        with transaction(write=True) as db:
            db.execute(
                "INSERT INTO events(id, case_id, type, at, visibility, data) VALUES (?,?,?,?,?,?)",
                ("seg-old-1", case_id, "transcript.segment", old_ts, "staff", json.dumps({"text": "old"})),
            )
            db.execute(
                "INSERT INTO events(id, case_id, type, at, visibility, data) VALUES (?,?,?,?,?,?)",
                ("seg-new-1", case_id, "transcript.segment", fresh_ts, "staff", json.dumps({"text": "fresh"})),
            )

        deleted = outreach.prune_expired_transcripts()
        assert deleted == 1
        with transaction() as db:
            remaining = [
                r["id"]
                for r in db.execute("SELECT id FROM events WHERE type='transcript.segment'").fetchall()
            ]
            assert remaining == ["seg-new-1"]
            consents = db.execute("SELECT actor, purpose, granted FROM call_consents WHERE call_id='call-consent-1'").fetchall()
            assert len(consents) == 1
            assert consents[0]["purpose"] == "voice_transcription"
            assert consents[0]["granted"] == 1


def test_outbound_attempt_rate_limiting_429_and_outreach_policy_audit(plan_env):
    with TestClient(app) as guest, TestClient(app) as staff:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff")
        case_id = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "rl-1", "issueType": "heating", "text": "Boiler F.28."},
        ).json()["caseId"]

        v = staff.get(f"/api/ops/cases/{case_id}").json()["version"]
        for i in range(2):
            res = staff.post(
                f"/api/ops/cases/{case_id}/actions",
                headers=BROWSER,
                json={
                    "requestId": f"rl-mail-{i}",
                    "expectedVersion": v,
                    "type": "contact_party",
                    "data": {
                        "contactId": "contractor-heating",
                        "channel": "email",
                        "purpose": f"Dispatch {i}",
                        "message": "Please confirm ETA.",
                    },
                },
            )
            assert res.status_code == 202
            v = res.json()["version"]

        blocked = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "rl-mail-3",
                "expectedVersion": v,
                "type": "contact_party",
                "data": {
                    "contactId": "contractor-heating",
                    "channel": "email",
                    "purpose": "Dispatch 3",
                    "message": "Excess attempt.",
                },
            },
        )
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "outbound_limit"

        with transaction() as db:
            decisions = [
                r["policy_decision"]
                for r in db.execute(
                    "SELECT policy_decision FROM outreach_audit WHERE case_id=? ORDER BY occurred_at",
                    (case_id,),
                ).fetchall()
            ]
            assert decisions == ["allowed", "allowed", "rate_limited"]


def test_s09_post_closure_compensation_opens_guest_experience_review_and_reopens_case(plan_env):
    with TestClient(app) as guest, TestClient(app) as staff:
        _login(guest, "guest", S09_RESV)
        _login(staff, "staff")
        case_id = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "comp-1", "issueType": "internet", "text": "Wi-Fi down before call."},
        ).json()["caseId"]

        snap = staff.get(f"/api/ops/cases/{case_id}").json()
        v = snap["version"]
        work_id = snap["workItems"][0]["workId"]
        r1 = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "comp-obs",
                "expectedVersion": v,
                "type": "record_observation",
                "data": {"kind": "guest_confirmation", "sourceRef": "portal", "summary": "Wi-Fi restored."},
            },
        )
        v = r1.json()["version"]
        r2 = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "comp-work",
                "expectedVersion": v,
                "type": "update_work",
                "data": {"workId": work_id, "status": "done", "ownerTeam": "Guest Communication", "dueAt": snap["workItems"][0]["dueAt"], "evidenceIds": []},
            },
        )
        v = r2.json()["version"]
        staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={"requestId": "comp-close", "expectedVersion": v, "type": "send_update", "data": {"channel": "web", "text": "Confirmed fixed."}},
        )
        assert staff.get(f"/api/ops/cases/{case_id}").json()["status"] == "closed"

        followup = guest.post(
            f"/api/guest/cases/{case_id}/turns",
            headers=BROWSER,
            json={"requestId": "comp-turn-1", "text": "I missed my work call and want compensation for the outage."},
        )
        assert followup.status_code == 202

        reopened = staff.get(f"/api/ops/cases/{case_id}").json()
        assert reopened["status"] == "open"
        assert reopened["replyOwner"] == "staff"
        comp_work = next((w for w in reopened["workItems"] if w["kind"] == "Compensation review"), None)
        assert comp_work is not None
        assert comp_work["ownerTeam"] == "Guest Experience"
        assert comp_work["blocking"] is False

        metrics = staff.get("/api/ops/metrics").json()
        assert metrics["reopenedCount"] == 1
        assert metrics["reopeningRate"] > 0


def test_s01_repair_done_queues_confirmation_check_and_metrics_surface_ops_health(plan_env):
    with TestClient(app) as guest, TestClient(app) as staff:
        _login(guest, "guest", S01_RESV)
        _login(staff, "staff")
        case_id = guest.post(
            "/api/guest/cases",
            headers=BROWSER,
            json={"requestId": "s01-h-1", "issueType": "heating", "text": "Boiler F.28 again."},
        ).json()["caseId"]

        snap = staff.get(f"/api/ops/cases/{case_id}").json()
        v = snap["version"]
        r_obs = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "s01-part",
                "expectedVersion": v,
                "type": "record_observation",
                "data": {"kind": "technician_finding", "sourceRef": "visit-1", "summary": "Replacement ignition part is still needed."},
            },
        )
        assert r_obs.status_code == 202
        after_part = staff.get(f"/api/ops/cases/{case_id}").json()
        assert after_part["status"] == "waiting"

        work_id = after_part["workItems"][0]["workId"]
        r_done = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            headers=BROWSER,
            json={
                "requestId": "s01-done",
                "expectedVersion": after_part["version"],
                "type": "update_work",
                "data": {
                    "workId": work_id,
                    "status": "done",
                    "ownerTeam": "Berlin Property Management",
                    "dueAt": after_part["workItems"][0]["dueAt"],
                    "evidenceIds": [],
                },
            },
        )
        assert r_done.status_code == 202

        with transaction(write=True) as db:
            confirm_fu = db.execute(
                "SELECT payload FROM jobs WHERE case_id=? AND kind='followup' AND state='queued'",
                (case_id,),
            ).fetchone()
            assert confirm_fu is not None
            assert json.loads(confirm_fu["payload"])["purpose"] == "Confirm fix with guest"

            stale_ts = (now() - timedelta(minutes=45)).isoformat()
            db.execute(
                "INSERT INTO jobs VALUES (?,?,?,?,?,?)",
                (new_id(), "outbound_email", case_id, stale_ts, "needs_review", json.dumps({"communicationId": "comm-stuck"})),
            )
            db.execute("INSERT INTO inbound_mail_review VALUES (?,?,?)", ("in-rev-1", now().isoformat(), "unmatched"))

        metrics = staff.get("/api/ops/metrics").json()
        assert len(metrics["stuckJobs"]) == 1
        assert metrics["stuckJobs"][0]["caseId"] == case_id
        assert metrics["inboundReviewCount"] == 1
