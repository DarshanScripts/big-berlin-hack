from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.import_pack import import_pack
from tests.conftest import ORG_ID, enroll_client, seed_s09_and_s01


def test_shared_building_repair_keeps_per_guest_confirmation_and_closure_independent(make_app) -> None:
    app = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="")
    seed_s09_and_s01(app)
    app.state.engine.enable_llm = False

    guest_anna = enroll_client(app, role="guest", reservation_id="rsv-3eeb36b503f1")
    guest_sarah = enroll_client(app, role="guest", reservation_id="rsv-03585cf0370c")
    guest_henrik = enroll_client(app, role="guest", reservation_id="rsv-c3c3c18f9dec")
    staff = enroll_client(app, role="staff", staff_id="cnt_staff_lena", team="Guest Communication")

    c_anna = guest_anna.post(
        "/api/guest/cases",
        json={"requestId": "bld-a", "issueType": "heating", "text": "No heating in flat 31"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]
    c_sarah = guest_sarah.post(
        "/api/guest/cases",
        json={"requestId": "bld-s", "issueType": "heating", "text": "No heating in flat 21"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]
    c_henrik = guest_henrik.post(
        "/api/guest/cases",
        json={"requestId": "bld-h", "issueType": "heating", "text": "Different building heating check"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]

    # Record same building incident on both Lindenhof front building cases + different building case
    for req_id, cid in [("obs-a", c_anna), ("obs-s", c_sarah), ("obs-h", c_henrik)]:
        ver = staff.get(f"/api/ops/cases/{cid}").json()["version"]
        resp = staff.post(
            f"/api/ops/cases/{cid}/actions",
            json={
                "requestId": req_id,
                "expectedVersion": ver,
                "type": "record_observation",
                "data": {
                    "kind": "building_repair",
                    "sourceRef": "inc-central-heating-nov28",
                    "summary": "Central heating building maintenance",
                },
            },
            headers={"Origin": "http://localhost:3000"},
        )
        assert resp.status_code == 202

    oa = staff.get(f"/api/ops/cases/{c_anna}").json()
    os_ = staff.get(f"/api/ops/cases/{c_sarah}").json()
    oh = staff.get(f"/api/ops/cases/{c_henrik}").json()

    # Anna and Sarah share the EXACT same building workId; Henrik (different building) gets a separate workId
    wa = oa["workItems"][0]
    ws = os_["workItems"][0]
    wh = oh["workItems"][0]
    assert wa["scope"] == "building"
    assert wa["workId"] == ws["workId"]
    assert wa["workId"] != wh["workId"]

    # Attempting to close Anna's case before blocking work is done does NOT close it
    staff.post(
        f"/api/ops/cases/{c_anna}/actions",
        json={
            "requestId": "anna-fix-early",
            "expectedVersion": oa["version"],
            "type": "record_observation",
            "data": {"kind": "guest_confirmed_fix", "sourceRef": "anna-msg", "summary": "Heat is back"},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    oa2 = staff.get(f"/api/ops/cases/{c_anna}").json()
    staff.post(
        f"/api/ops/cases/{c_anna}/actions",
        json={
            "requestId": "anna-close-early",
            "expectedVersion": oa2["version"],
            "type": "send_update",
            "data": {"channel": "web", "text": "Glad it is working."},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    assert staff.get(f"/api/ops/cases/{c_anna}").json()["status"] != "closed"

    # Now finish the shared building work item -> triggers confirmation checks for both Anna & Sarah
    oa3 = staff.get(f"/api/ops/cases/{c_anna}").json()
    staff.post(
        f"/api/ops/cases/{c_anna}/actions",
        json={
            "requestId": "shared-done",
            "expectedVersion": oa3["version"],
            "type": "update_work",
            "data": {
                "workId": wa["workId"],
                "status": "done",
                "ownerTeam": "Berlin Property Management",
                "dueAt": wa["dueAt"],
                "evidenceIds": [],
            },
        },
        headers={"Origin": "http://localhost:3000"},
    )
    # Run queued confirmation check jobs
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE jobs SET status = 'cancelled' WHERE kind = 'run_playbook'")
    while asyncio.run(app.state.worker.run_once()):
        pass

    # Send closing update to Anna -> Anna closes, Sarah MUST stay open (no fix confirmation yet!)
    oa4 = staff.get(f"/api/ops/cases/{c_anna}").json()
    staff.post(
        f"/api/ops/cases/{c_anna}/actions",
        json={
            "requestId": "anna-close-now",
            "expectedVersion": oa4["version"],
            "type": "send_update",
            "data": {"channel": "web", "text": "Confirmed fixed; closing your case."},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    assert staff.get(f"/api/ops/cases/{c_anna}").json()["status"] == "closed"
    assert staff.get(f"/api/ops/cases/{c_sarah}").json()["status"] != "closed"

    # Sarah independently confirms and receives closing update -> Sarah closes
    os2 = staff.get(f"/api/ops/cases/{c_sarah}").json()
    staff.post(
        f"/api/ops/cases/{c_sarah}/actions",
        json={
            "requestId": "sarah-fix",
            "expectedVersion": os2["version"],
            "type": "record_observation",
            "data": {"kind": "guest_confirmed_fix", "sourceRef": "sarah-msg", "summary": "Radiators warm now"},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    os3 = staff.get(f"/api/ops/cases/{c_sarah}").json()
    staff.post(
        f"/api/ops/cases/{c_sarah}/actions",
        json={
            "requestId": "sarah-close",
            "expectedVersion": os3["version"],
            "type": "send_update",
            "data": {"channel": "web", "text": "Thank you for confirming; closing your case."},
        },
        headers={"Origin": "http://localhost:3000"},
    )
    assert staff.get(f"/api/ops/cases/{c_sarah}").json()["status"] == "closed"


def test_s01_heating_outreach_idempotent_part_waiting_and_relocation_stays_open(make_app) -> None:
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

    guest = enroll_client(app, role="guest", reservation_id="rsv-3eeb36b503f1")
    staff = enroll_client(app, role="staff", staff_id="cnt_staff_lena", team="Guest Communication")

    case_id = guest.post(
        "/api/guest/cases",
        json={
            "requestId": "s01-open",
            "issueType": "heating",
            "text": "Gas boiler shows F.28 again after reset; no heating or hot water.",
        },
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]
    while asyncio.run(app.state.worker.run_once()):
        pass

    ops = staff.get(f"/api/ops/cases/{case_id}").json()
    assert ops["playbookId"] == "S01"
    assert ops["ownerTeam"] == "Guest Communication"
    assert any(
        w["kind"] == "boiler_repair"
        and w["ownerTeam"] == "Berlin Property Management"
        and w["scope"] == "unit"
        for w in ops["workItems"]
    )
    assert any(e["sourceRecordId"] == "31360996" for e in ops["evidence"])

    # Staff places outbound contractor phone call; identical retry creates only ONE communication/call
    for _ in range(2):
        res = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            json={
                "requestId": "s01-call-contractor",
                "expectedVersion": ops["version"],
                "type": "contact_party",
                "data": {
                    "contactId": "cnt_contractor_heating",
                    "channel": "phone",
                    "purpose": "contractor_availability_check",
                    "message": "Check emergency slot for Lindenhof Loft 31 F.28 boiler fault.",
                },
            },
            headers={"Origin": "http://localhost:3000"},
        )
        assert res.status_code == 202
    while asyncio.run(app.state.worker.run_once()):
        pass
    ops2 = staff.get(f"/api/ops/cases/{case_id}").json()
    contractor_calls = [c for c in ops2["communications"] if c["contactId"] == "cnt_contractor_heating"]
    assert len(contractor_calls) == 1
    assert contractor_calls[0]["providerId"] is not None

    # Technician reports part arrives Monday -> moves repair to waiting
    staff.post(
        f"/api/ops/cases/{case_id}/actions",
        json={
            "requestId": "s01-tech-finding",
            "expectedVersion": ops2["version"],
            "type": "record_observation",
            "data": {
                "kind": "technician_finding",
                "sourceRef": "kowalczyk-sat-1645",
                "summary": "Ignition electrode broken; part arrives Monday. No safe temporary fix.",
            },
        },
        headers={"Origin": "http://localhost:3000"},
    )
    while asyncio.run(app.state.worker.run_once()):
        pass
    ops3 = staff.get(f"/api/ops/cases/{case_id}").json()
    boiler_work = next(w for w in ops3["workItems"] if w["kind"] == "boiler_repair")
    assert boiler_work["status"] == "waiting"

    # Assign relocation check to Central Ops -> case remains open (not closed!)
    staff.post(
        f"/api/ops/cases/{case_id}/actions",
        json={
            "requestId": "s01-reloc",
            "expectedVersion": ops3["version"],
            "type": "record_observation",
            "data": {
                "kind": "relocation_requested",
                "sourceRef": "guest-reloc-req",
                "summary": "Guest requests move to another apartment for tonight.",
            },
        },
        headers={"Origin": "http://localhost:3000"},
    )
    ops4 = staff.get(f"/api/ops/cases/{case_id}").json()
    assert any(w["kind"] == "relocation_check" and w["ownerTeam"] == "Central Ops" for w in ops4["workItems"])
    assert ops4["status"] != "closed"


def test_restart_recovers_interrupted_call_and_stuck_jobs(make_app) -> None:
    app1 = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="")
    seed_s09_and_s01(app1)
    guest = enroll_client(app1, role="guest", reservation_id="rsv-c3c3c18f9dec")
    case_id = guest.post(
        "/api/guest/cases",
        json={"requestId": "rst-1", "issueType": "wifi", "text": "Wifi down"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]

    with app1.state.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO calls(
                call_id, org_id, case_id, verified_reservation_id, assigned_team,
                version, mode, consent_json, summary, evidence_ids_json, created_at, updated_at
            ) VALUES ('call_int_1', ?, ?, 'rsv-c3c3c18f9dec', 'Guest Communication',
                      2, 'staff_assist', '{}', 'Active call', '[]', '2026-11-28T10:00:00Z', '2026-11-28T10:00:00Z')
            """,
            (ORG_ID, case_id),
        )
        conn.execute("UPDATE jobs SET status = 'running' WHERE case_id = ?", (case_id,))

    app2 = make_app(CLICKHOUSE_HOST="", GOOGLE_API_KEY="")
    with TestClient(app2):
        assert app2.state.recovery_summary["recoveredCalls"] == 1
        assert app2.state.recovery_summary["requeuedJobs"] >= 1
        with app2.state.db.read() as conn:
            c = conn.execute("SELECT mode, terminal_reason FROM calls WHERE call_id = 'call_int_1'").fetchone()
            assert c["mode"] == "ended"
            assert c["terminal_reason"] == "server_restart"
            j = conn.execute(
                "SELECT kind FROM jobs WHERE case_id = ? AND kind = 'reconcile_interrupted_call'",
                (case_id,),
            ).fetchone()
            assert j is not None
