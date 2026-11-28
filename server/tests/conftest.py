from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest
from fastapi.testclient import TestClient

from app.auth import issue_enrollment_token
from app.config import Settings
from app.main import create_app

ORG_ID = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"


@pytest.fixture()
def make_app(tmp_path: Path) -> Callable[..., object]:
    db_file = tmp_path / "test_cases.sqlite3"

    def _factory(**overrides: object):
        cfg = Settings(
            APP_ORIGIN="http://localhost:3000",
            PUBLIC_WEBHOOK_BASE_URL="https://demo.arbio.example",
            DATABASE_PATH=str(db_file),
            ARBIO_PACK_PATH=str(Path(__file__).resolve().parents[2] / "var" / "arbio-pack"),
            ENABLE_WORKER=False,
            VONAGE_WEBHOOK_SIGNATURE_SECRET="test-vonage-webhook-signature-secret-32bytes",
            RESEND_WEBHOOK_SECRET="whsec_dGVzdC1yZXNlbmQtc2VjcmV0LWtleQ==",
            **overrides,
        )
        return create_app(cfg)

    return _factory


def seed_s09_and_s01(app) -> None:
    svc = app.state.case_service
    svc.seed_org_reservation(
        org_id=ORG_ID,
        org_name="Arbio",
        reservation_id="rsv-c3c3c18f9dec",
        unit_id="unt-467bd4d4d64f",
        building_id="bld-kanalblick-1",
        property_id="prp-2907a8a99479",
        guest_name="Henrik Lund",
        listing_name="Kanalblick Work and Stay",
        arrival_date="2026-11-21",
        departure_date="2026-12-03",
    )
    svc.seed_org_reservation(
        org_id=ORG_ID,
        org_name="Arbio",
        reservation_id="rsv-3eeb36b503f1",
        unit_id="unt-a80ad179fd0b",
        building_id="bld-lindenhof-front",
        property_id="prp-lindenhof",
        guest_name="Anna Zielinska",
        listing_name="Lindenhof Loft 31",
        arrival_date="2026-11-26",
        departure_date="2026-12-01",
    )
    svc.seed_org_reservation(
        org_id=ORG_ID,
        org_name="Arbio",
        reservation_id="rsv-03585cf0370c",
        unit_id="unt-6afae923ccc8",
        building_id="bld-lindenhof-front",
        property_id="prp-lindenhof",
        guest_name="Sarah Whitfield",
        listing_name="Lindenhof Balcony 21",
        arrival_date="2026-11-27",
        departure_date="2026-11-29",
    )
    svc.upsert_contact(
        contact_id="cnt_guest_s09",
        org_id=ORG_ID,
        role="guest",
        display_name="Henrik Lund (Test)",
        email="henrik.test@arbio.example",
        phone="+4915100000001",
        reservation_id="rsv-c3c3c18f9dec",
        unit_id="unt-467bd4d4d64f",
    )
    svc.upsert_contact(
        contact_id="cnt_guest_s01",
        org_id=ORG_ID,
        role="guest",
        display_name="Anna Zielinska (Test)",
        email="anna.test@arbio.example",
        phone="+4915100000002",
        reservation_id="rsv-3eeb36b503f1",
        unit_id="unt-a80ad179fd0b",
    )
    svc.upsert_contact(
        contact_id="cnt_staff_lena",
        org_id=ORG_ID,
        role="staff",
        team="Guest Communication",
        display_name="Lena (Test)",
        email="lena.test@arbio.example",
        phone="+4915100000010",
    )
    svc.upsert_contact(
        contact_id="cnt_contractor_heating",
        org_id=ORG_ID,
        role="contractor",
        display_name="Haustechnik Kowalczyk (Test)",
        email="heating.test@arbio.example",
        phone="+4915100000020",
        unit_id="unt-a80ad179fd0b",
    )


def enroll_client(
    app,
    *,
    role: str,
    reservation_id: str | None = None,
    staff_id: str | None = None,
    team: str | None = None,
) -> TestClient:
    token, _ = issue_enrollment_token(
        app.state.db,
        org_id=ORG_ID,
        role=role,
        reservation_id=reservation_id,
        staff_id=staff_id,
        team=team,
    )
    client = TestClient(app)
    resp = client.post(
        "/api/session/enroll",
        json={"token": token},
        headers={"Origin": "http://localhost:3000"},
    )
    assert resp.status_code == 204
    return client
