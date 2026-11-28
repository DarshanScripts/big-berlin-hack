import argparse
import secrets
import re
from datetime import timedelta

from .store import digest, initialize, new_id, now, settings, transaction


def issue(role, reservation=None, org=None, team=None, phone=None):
    if phone and (role != "staff" or not re.fullmatch(r"\+[1-9]\d{6,14}", phone)):
        raise ValueError("Supply a staff phone in E.164 format.")
    initialize()
    token = secrets.token_urlsafe(32)
    identity = new_id()
    with transaction(write=True) as db:
        if role == "guest":
            row = db.execute("SELECT org FROM reservations WHERE id=?", (reservation,)).fetchone()
            if not row:
                raise ValueError("Import the pack and supply a valid reservation.")
            org = row["org"]
        elif not org:
            raise ValueError("Staff enrollment requires an organization.")
        db.execute("INSERT INTO identities VALUES (?,?,?,?,?)", (identity, org, role, reservation, team))
        if phone:
            db.execute("INSERT INTO staff_phones VALUES (?,?)", (identity, phone))
        db.execute("INSERT INTO credentials VALUES (?,?,?,?)",
                   (digest(token), identity, "enrollment", (now() + timedelta(hours=1)).isoformat()))
    return f"{settings.app_origin.rstrip('/')}/enroll?token={token}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=("guest", "staff"))
    parser.add_argument("--reservation")
    parser.add_argument("--org")
    parser.add_argument("--team", default="Guest Communication")
    parser.add_argument("--phone", help="Verified team-controlled staff phone in E.164 format.")
    args = parser.parse_args()
    print(issue(args.role, args.reservation, args.org, args.team, args.phone))
