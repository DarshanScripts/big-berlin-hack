import argparse
import re

from .outreach import email_address
from .store import initialize, transaction


def register(reservation, contact_id, email, phone):
    if email and email_address(email) != email:
        raise ValueError("Supply a single email address without a display name.")
    if phone and not re.fullmatch(r"\+[1-9]\d{6,14}", phone):
        raise ValueError("Supply an E.164 phone number.")
    if not email and not phone:
        raise ValueError("Supply an email or phone for a team-controlled contact.")
    initialize()
    with transaction(write=True) as db:
        row = db.execute("SELECT org FROM reservations WHERE id=?", (reservation,)).fetchone()
        if not row:
            raise ValueError("Import the pack and supply a valid reservation.")
        db.execute("INSERT OR REPLACE INTO cases_contacts VALUES (?,?,?,?,?)",
                   (row["org"], reservation, contact_id, email, phone))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reservation")
    parser.add_argument("contact_id", help="Use guest for the case guest, or a team-assigned contact ID.")
    parser.add_argument("--email")
    parser.add_argument("--phone")
    args = parser.parse_args()
    register(args.reservation, args.contact_id, args.email, args.phone)
