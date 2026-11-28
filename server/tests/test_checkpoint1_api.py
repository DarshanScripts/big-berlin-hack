from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import issue_enrollment_token
from app.contracts import (
    GuestCase,
    OpsCallListResponse,
    OpsCase,
    SseEventEnvelope,
    to_rfc3339,
    utc_now,
)
from app.fixtures import (
    build_guest_case_fixture,
    build_handoff_offers_fixture,
    build_ops_case_fixture,
    build_staff_sse_events_fixture,
    export_contract_artifacts,
)
from tests.conftest import ORG_ID, enroll_client, seed_s09_and_s01


def test_fixtures_and_openapi_are_schema_valid(make_app, tmp_path: Path) -> None:
    app = make_app()
    written = export_contract_artifacts(app.openapi(), tmp_path / "contracts")
    GuestCase.model_validate(json.loads(written["guestCase"].read_text("utf-8")))
    OpsCase.model_validate(json.loads(written["opsCase"].read_text("utf-8")))
    OpsCallListResponse.model_validate(json.loads(written["handoffOffers"].read_text("utf-8")))
    for ev in json.loads(written["staffSseEvents"].read_text("utf-8")):
        SseEventEnvelope.model_validate(ev)
    openapi = json.loads(written["openapi"].read_text("utf-8"))
    assert "/api/guest/cases" in openapi["paths"]
    assert "/api/ops/cases/{caseId}/events" in openapi["paths"]
    assert build_guest_case_fixture().case_id == build_ops_case_fixture().case_id
    assert len(build_handoff_offers_fixture().items) == 2
    assert len(build_staff_sse_events_fixture()) == 5


def test_enrollment_is_single_use_and_csrf_enforced(make_app) -> None:
    app = make_app()
    seed_s09_and_s01(app)
    token, _ = issue_enrollment_token(
        app.state.db, org_id=ORG_ID, role="guest", reservation_id="rsv-c3c3c18f9dec"
    )
    client = TestClient(app)

    bad_origin = client.post(
        "/api/session/enroll",
        json={"token": token},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "FORBIDDEN"

    ok = client.post(
        "/api/session/enroll",
        json={"token": token},
        headers={"Origin": "http://localhost:3000"},
    )
    assert ok.status_code == 204
    assert "arbio_session" in ok.cookies

    replay = client.post(
        "/api/session/enroll",
        json={"token": token},
        headers={"Origin": "http://localhost:3000"},
    )
    assert replay.status_code == 401


def test_guest_opens_case_staff_sees_it_and_survives_restart(make_app) -> None:
    app1 = make_app()
    seed_s09_and_s01(app1)

    with TestClient(app1):
        guest_s09 = enroll_client(app1, role="guest", reservation_id="rsv-c3c3c18f9dec")
        guest_other = enroll_client(app1, role="guest", reservation_id="rsv-3eeb36b503f1")
        staff = enroll_client(
            app1, role="staff", staff_id="cnt_staff_lena", team="Guest Communication"
        )

        created = guest_s09.post(
            "/api/guest/cases",
            json={
                "requestId": "req-create-1",
                "issueType": "wifi",
                "text": "Internet down since 08:30; I already restarted the FRITZ!Box.",
            },
            headers={"Origin": "http://localhost:3000"},
        )
        assert created.status_code == 201
        guest_case = created.json()
        case_id = guest_case["caseId"]
        assert guest_case["ownerTeam"] == "Guest Communication"
        assert len(guest_case["messages"]) == 1

        # Identical retry returns exact saved response
        retry = guest_s09.post(
            "/api/guest/cases",
            json={
                "requestId": "req-create-1",
                "issueType": "wifi",
                "text": "Internet down since 08:30; I already restarted the FRITZ!Box.",
            },
            headers={"Origin": "http://localhost:3000"},
        )
        assert retry.status_code == 201
        assert retry.json()["caseId"] == case_id

        # Same requestId with different payload returns 409
        mismatch = guest_s09.post(
            "/api/guest/cases",
            json={
                "requestId": "req-create-1",
                "issueType": "heating",
                "text": "Different issue",
            },
            headers={"Origin": "http://localhost:3000"},
        )
        assert mismatch.status_code == 409
        assert mismatch.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        # Another guest cannot read the case (404)
        other_read = guest_other.get(f"/api/guest/cases/{case_id}")
        assert other_read.status_code == 404

        # Guest cannot access ops routes (403)
        assert guest_s09.get("/api/ops/cases").status_code == 403

        # Guest turn & phone code
        turn = guest_s09.post(
            f"/api/guest/cases/{case_id}/turns",
            json={"requestId": "req-turn-1", "text": "Still offline before my 11:00 call."},
            headers={"Origin": "http://localhost:3000"},
        )
        assert turn.status_code == 202
        assert turn.json()["caseId"] == case_id

        pcode = guest_s09.post(
            "/api/guest/phone-code",
            json={"caseId": case_id},
            headers={"Origin": "http://localhost:3000"},
        )
        assert pcode.status_code == 200
        assert len(pcode.json()["code"]) == 6

        # Staff views queue, case, and SSE replay
        queue = staff.get("/api/ops/cases")
        assert queue.status_code == 200
        assert any(item["caseId"] == case_id for item in queue.json()["items"])

        ops_case = staff.get(f"/api/ops/cases/{case_id}")
        assert ops_case.status_code == 200
        assert ops_case.json()["version"] == 2

        # Version conflict rejected with 409
        stale = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            json={
                "requestId": "req-stale-1",
                "expectedVersion": 1,
                "type": "take_over",
                "data": {},
            },
            headers={"Origin": "http://localhost:3000"},
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "VERSION_CONFLICT"

        # Valid takeover & SSE stream
        takeover = staff.post(
            f"/api/ops/cases/{case_id}/actions",
            json={
                "requestId": "req-takeover-1",
                "expectedVersion": 2,
                "type": "take_over",
                "data": {},
            },
            headers={"Origin": "http://localhost:3000"},
        )
        assert takeover.status_code == 202
        assert takeover.json()["version"] == 3

        sse_resp = staff.get(f"/api/ops/cases/{case_id}/events?once=true")
        assert sse_resp.status_code == 200
        assert "event: case.updated" in sse_resp.text
        # Resume from event 1 only replays subsequent events
        sse_resume = staff.get(
            f"/api/ops/cases/{case_id}/events?once=true",
            headers={"Last-Event-ID": "1"},
        )
        assert sse_resume.status_code == 200
        assert "id: 1\n" not in sse_resume.text
        assert "id: 2\n" in sse_resume.text

    # Simulate full server process restart with the same SQLite DB
    app2 = make_app()
    with TestClient(app2):
        staff2 = enroll_client(
            app2, role="staff", staff_id="cnt_staff_lena", team="Guest Communication"
        )
        reloaded = staff2.get(f"/api/ops/cases/{case_id}")
        assert reloaded.status_code == 200
        body = reloaded.json()
        assert body["caseId"] == case_id
        assert body["replyOwner"] == "staff"
        assert body["version"] == 3
        assert len(body["messages"]) == 2


def test_ops_queue_surfaces_overdue_cases_first(make_app) -> None:
    app = make_app()
    seed_s09_and_s01(app)
    guest_a = enroll_client(app, role="guest", reservation_id="rsv-c3c3c18f9dec")
    guest_b = enroll_client(app, role="guest", reservation_id="rsv-3eeb36b503f1")
    staff = enroll_client(app, role="staff", staff_id="cnt_staff_lena", team="Guest Communication")

    c1 = guest_a.post(
        "/api/guest/cases",
        json={"requestId": "r1", "issueType": "wifi", "text": "Wifi down"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]
    c2 = guest_b.post(
        "/api/guest/cases",
        json={"requestId": "r2", "issueType": "heating", "text": "No heat"},
        headers={"Origin": "http://localhost:3000"},
    ).json()["caseId"]

    past = to_rfc3339(utc_now() - timedelta(hours=1))
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE cases SET next_update_at = ? WHERE case_id = ?", (past, c2))

    items = staff.get("/api/ops/cases").json()["items"]
    assert items[0]["caseId"] == c2
    assert items[0]["overdue"] is True
    assert items[1]["caseId"] == c1
    assert items[1]["overdue"] is False
