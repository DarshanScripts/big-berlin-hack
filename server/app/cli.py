from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.auth import issue_enrollment_token
from app.case_service import CaseService
from app.config import PROJECT_ROOT, Settings
from app.db import Database
from app.events import EventBroker
from app.fixtures import export_contract_artifacts
from app.main import create_app


def seed_pack_basics(service: CaseService, pack_path: Path) -> dict[str, int]:
    data_dir = pack_path / "data"
    meta = json.loads((data_dir / "_meta.json").read_text(encoding="utf-8"))
    org_id = meta["organisationId"]
    properties = json.loads((data_dir / "properties.json").read_text(encoding="utf-8"))
    units = json.loads((data_dir / "units.json").read_text(encoding="utf-8"))
    reservations = json.loads((data_dir / "reservations.json").read_text(encoding="utf-8"))

    prop_by_pms = {p["pmsId"]: p for p in properties}
    unit_context: dict[str, tuple[str, str]] = {}
    for unit in units:
        parent_pms = unit.get("parent", "")
        building_prop = prop_by_pms.get(parent_pms)
        building_id = building_prop["resourceId"] if building_prop else unit["resourceId"]
        prop_parent = building_prop.get("parent", "") if building_prop else ""
        root_prop = prop_by_pms.get(prop_parent)
        property_id = root_prop["resourceId"] if root_prop else building_id
        unit_context[unit["resourceId"]] = (building_id, property_id)

    count = 0
    for rsv in reservations:
        unit_id = rsv["unitResourceId"]
        building_id, property_id = unit_context.get(unit_id, (unit_id, unit_id))
        guest = rsv.get("guest") or {}
        guest_name = f"{guest.get('firstName', '')} {guest.get('lastName', '')}".strip() or "Guest"
        service.seed_org_reservation(
            org_id=org_id,
            org_name="Arbio",
            reservation_id=rsv["resourceId"],
            unit_id=unit_id,
            building_id=building_id,
            property_id=property_id,
            guest_name=guest_name,
            listing_name=rsv.get("listingName", unit_id),
            arrival_date=rsv.get("arrivalDate", ""),
            departure_date=rsv.get("departureDate", ""),
            lifecycle_state=rsv.get("lifecycleState", "during_stay"),
        )
        count += 1
    return {"reservations": count}


def main() -> None:
    parser = argparse.ArgumentParser(description="Arbio backend admin CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("export-contracts", help="Export OpenAPI schema and scrubbed fixtures")
    sub.add_parser("seed-pack", help="Seed SQLite reservations from Arbio pack")

    enroll_p = sub.add_parser("issue-link", help="Issue single-use enrollment link")
    enroll_p.add_argument("--org-id", default="7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f")
    enroll_p.add_argument("--role", choices=["guest", "staff"], required=True)
    enroll_p.add_argument("--reservation-id", default=None)
    enroll_p.add_argument("--staff-id", default=None)
    enroll_p.add_argument("--team", default=None)
    enroll_p.add_argument("--ttl-minutes", type=int, default=120)

    contact_p = sub.add_parser("bind-contact", help="Bind a verified team-controlled contact")
    contact_p.add_argument("--org-id", default="7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f")
    contact_p.add_argument("--contact-id", required=True)
    contact_p.add_argument("--role", choices=["guest", "staff", "contractor", "owner"], required=True)
    contact_p.add_argument("--display-name", required=True)
    contact_p.add_argument("--email", default=None)
    contact_p.add_argument("--phone", default=None)
    contact_p.add_argument("--team", default=None)
    contact_p.add_argument("--reservation-id", default=None)
    contact_p.add_argument("--unit-id", default=None)

    args = parser.parse_args()
    settings = Settings()

    if args.command == "export-contracts":
        app = create_app(settings)
        out = export_contract_artifacts(app.openapi(), PROJECT_ROOT / "server" / "contracts")
        print(json.dumps({k: str(v) for k, v in out.items()}, indent=2))
        return

    db = Database(settings.resolved_database_path)
    broker = EventBroker(db)
    service = CaseService(db, broker, settings)

    if args.command == "seed-pack":
        result = seed_pack_basics(service, settings.resolved_pack_path)
        print(json.dumps(result, indent=2))
    elif args.command == "issue-link":
        token, expires_at = issue_enrollment_token(
            db,
            org_id=args.org_id,
            role=args.role,
            reservation_id=args.reservation_id,
            staff_id=args.staff_id,
            team=args.team,
            ttl_minutes=args.ttl_minutes,
        )
        print(
            json.dumps(
                {
                    "url": f"{settings.app_origin.rstrip('/')}/enroll?token={token}",
                    "token": token,
                    "expiresAt": expires_at,
                },
                indent=2,
            )
        )
    elif args.command == "bind-contact":
        service.upsert_contact(
            contact_id=args.contact_id,
            org_id=args.org_id,
            role=args.role,
            display_name=args.display_name,
            email=args.email,
            phone=args.phone,
            team=args.team,
            reservation_id=args.reservation_id,
            unit_id=args.unit_id,
            verified=True,
        )
        print(json.dumps({"status": "bound", "contactId": args.contact_id}, indent=2))


if __name__ == "__main__":
    main()
