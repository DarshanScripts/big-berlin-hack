from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.import_pack import PINNED_PACK_REVISION, import_pack
from tests.conftest import ORG_ID, enroll_client, seed_s09_and_s01


def test_import_pack_is_idempotent_and_excludes_future_events(make_app) -> None:
    app = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="")
    pack_path = Path(app.state.settings.resolved_pack_path)

    r1 = import_pack(
        pack_path,
        app.state.settings,
        db=app.state.db,
        verify_revision=True,
        use_clickhouse=False,
        use_embeddings=False,
    )
    r2 = import_pack(
        pack_path,
        app.state.settings,
        db=app.state.db,
        verify_revision=True,
        use_clickhouse=False,
        use_embeddings=False,
    )
    assert r1.pack_revision == PINNED_PACK_REVISION
    assert r1.counts == r2.counts
    assert r1.counts["reservations"] > 0
    assert r1.counts["equipment"] > 0

    facts = app.state.retrieval.lookup_facts(
        org_id=ORG_ID,
        reservation_id="rsv-c3c3c18f9dec",
        unit_id="unt-467bd4d4d64f",
    )
    record_ids = {e.source_record_id for e in facts}
    assert "ame-5bdcdd085228" in record_ids
    assert "31906841" in record_ids
    # Future whatCanStillHappen text must never appear in imported facts
    all_text = " ".join(e.excerpt for e in facts).lower()
    assert "12047 berlin neukölln, expected fix 13:00" not in all_text
    assert "fritz!box 5590 fiber" in all_text


def test_autonomous_s09_uses_fritzbox_avoids_reboot_and_tracks_one_task(make_app) -> None:
    app = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="")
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

    guest = enroll_client(app, role="guest", reservation_id="rsv-c3c3c18f9dec")
    staff = enroll_client(app, role="staff", staff_id="cnt_staff_lena", team="Guest Communication")

    created = guest.post(
        "/api/guest/cases",
        json={
            "requestId": "s09-1",
            "issueType": "wifi",
            "text": "The internet is down since 08:30 and I have a client call at 11:00. I already restarted the FRITZ!Box.",
        },
        headers={"Origin": "http://localhost:3000"},
    )
    assert created.status_code == 201
    case_id = created.json()["caseId"]

    # Execute the queued playbook job
    with app.state.db.read() as conn:
        job_row = conn.execute(
            "SELECT payload_json FROM jobs WHERE case_id = ? AND kind = 'run_playbook'",
            (case_id,),
        ).fetchone()
    assert job_row is not None
    import json

    payload = json.loads(job_row["payload_json"])
    proposal = app.state.executor.process_case_trigger(
        org_id=ORG_ID,
        case_id=case_id,
        trigger_event_id=payload["triggerEventId"],
        channel="web",
    )
    assert proposal is not None
    assert proposal.action.type == "create_work"
    assert "FRITZ!Box 5590 Fiber" in (proposal.reply_draft or "")
    assert "unplug the vodafone" not in (proposal.reply_draft or "").lower()

    ops_case = staff.get(f"/api/ops/cases/{case_id}").json()
    assert len(ops_case["workItems"]) == 1
    assert ops_case["workItems"][0]["kind"] == "connectivity_monitoring"
    assert ops_case["workItems"][0]["ownerTeam"] == "Guest Communication"

    # Verified ISP outage bulletin moves monitoring task to waiting and queues real guest email
    obs = staff.post(
        f"/api/ops/cases/{case_id}/actions",
        json={
            "requestId": "s09-bulletin",
            "expectedVersion": ops_case["version"],
            "type": "record_observation",
            "data": {
                "kind": "isp_outage_bulletin",
                "sourceRef": "isp-12047-status",
                "summary": "Fiber outage in 12047 Berlin Neukölln, expected fix 13:00.",
            },
        },
        headers={"Origin": "http://localhost:3000"},
    )
    assert obs.status_code == 202
    obs_event_id = obs.json()["eventId"]
    with app.state.db.read() as conn:
        ev_id = conn.execute(
            "SELECT evidence_id FROM evidence WHERE case_id = ? AND source_type = 'isp_outage_bulletin'",
            (case_id,),
        ).fetchone()["evidence_id"]

    p2 = app.state.executor.process_case_trigger(
        org_id=ORG_ID,
        case_id=case_id,
        trigger_event_id=obs_event_id,
        observation_kind="isp_outage_bulletin",
        observation_evidence_id=ev_id,
    )
    assert p2 is not None
    assert p2.action.type == "update_work"

    ops_after_bulletin = staff.get(f"/api/ops/cases/{case_id}").json()
    assert len(ops_after_bulletin["workItems"]) == 1
    assert ops_after_bulletin["workItems"][0]["status"] == "waiting"
    assert any(c["channel"] == "email" and c["status"] == "queued" for c in ops_after_bulletin["communications"])

    # Guest confirms "It is back." -> completes monitoring and closes case
    t_back = guest.post(
        f"/api/guest/cases/{case_id}/turns",
        json={"requestId": "s09-back", "text": "It is back."},
        headers={"Origin": "http://localhost:3000"},
    )
    assert t_back.status_code == 202
    p3 = app.state.executor.process_case_trigger(
        org_id=ORG_ID,
        case_id=case_id,
        trigger_event_id=t_back.json()["eventId"],
    )
    assert p3 is not None
    assert p3.action.type == "propose_fix"

    closed_case = staff.get(f"/api/ops/cases/{case_id}").json()
    assert closed_case["status"] == "closed"
    assert closed_case["fixEvidenceId"] is not None
    assert closed_case["closingCommunicationId"] is not None
    assert closed_case["workItems"][0]["status"] == "done"

    # Metrics reflect 1/1 autonomous eligible task (100% rate)
    metrics = staff.get("/api/ops/metrics").json()
    assert metrics["eligibleTasksStarted"] == 1
    assert metrics["autonomousCompleted"] == 1
    assert metrics["automationRate"] == 1.0

    # Later compensation request reopens / opens linked Guest Experience review
    t_comp = guest.post(
        f"/api/guest/cases/{case_id}/turns",
        json={
            "requestId": "s09-comp",
            "text": "Can I get something back for yesterday? I paid for internet.",
        },
        headers={"Origin": "http://localhost:3000"},
    )
    assert t_comp.status_code == 202
    p4 = app.state.executor.process_case_trigger(
        org_id=ORG_ID,
        case_id=case_id,
        trigger_event_id=t_comp.json()["eventId"],
    )
    assert p4 is not None
    assert p4.action.type == "create_work"
    assert p4.action.data.owner_team == "Guest Experience"
    ops_comp = staff.get(f"/api/ops/cases/{case_id}").json()
    assert ops_comp["replyOwner"] == "staff"
    assert any(w["ownerTeam"] == "Guest Experience" for w in ops_comp["workItems"])


def test_clickhouse_timeout_falls_back_gracefully(make_app) -> None:
    app = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="")
    import_pack(
        Path(app.state.settings.resolved_pack_path),
        app.state.settings,
        db=app.state.db,
        verify_revision=True,
        use_clickhouse=False,
        use_embeddings=False,
    )

    class BrokenClickHouse:
        def query(self, *args, **kwargs):
            raise TimeoutError("ClickHouse query timed out")

    app.state.retrieval._ch_client = BrokenClickHouse()
    facts = app.state.retrieval.lookup_facts(
        org_id=ORG_ID,
        reservation_id="rsv-c3c3c18f9dec",
        unit_id="unt-467bd4d4d64f",
    )
    assert any(e.source_record_id == "ame-5bdcdd085228" for e in facts)
    kn = app.state.retrieval.search_knowledge(
        org_id=ORG_ID,
        reservation_id="rsv-c3c3c18f9dec",
        unit_id="unt-467bd4d4d64f",
        query="router wifi",
    )
    assert len(kn) >= 1
