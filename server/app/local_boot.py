import argparse
import json
import os
import re
import sys

import httpx

from . import enroll
from .store import ROOT, settings, transaction
from .voice.vonage import build_vonage_app_jwt, resolve_vonage_private_key_path

DEFAULT_ORG = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
DEFAULT_RESV = "rsv-3eeb36b503f1"


def update_env_webhook_url(base_url: str) -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    text = env_path.read_text(encoding="utf-8")
    if re.search(r"^PUBLIC_WEBHOOK_BASE_URL=.*$", text, flags=re.MULTILINE):
        updated = re.sub(
            r"^PUBLIC_WEBHOOK_BASE_URL=.*$",
            f"PUBLIC_WEBHOOK_BASE_URL={base_url}",
            text,
            flags=re.MULTILINE,
        )
    else:
        updated = text.rstrip("\n") + f"\nPUBLIC_WEBHOOK_BASE_URL={base_url}\n"
    if updated != text:
        env_path.write_text(updated, encoding="utf-8")


def sync_vonage(public_base: str) -> str:
    base = public_base.rstrip("/")
    update_env_webhook_url(base)
    if not (settings.vonage_application_id and settings.vonage_private_key_path):
        return "SKIPPED"
    if not resolve_vonage_private_key_path(settings.vonage_private_key_path).is_file():
        return "MISSING_KEY"
    vjwt = build_vonage_app_jwt(settings.vonage_application_id, settings.vonage_private_key_path)
    hdr = {"Authorization": f"Bearer {vjwt}", "Content-Type": "application/json"}
    url = f"https://api.nexmo.com/v2/applications/{settings.vonage_application_id}"
    cur = httpx.get(url, headers=hdr, timeout=10.0).json()
    voice = (cur.get("capabilities") or {}).get("voice") or {}
    wh = voice.get("webhooks") or {}
    want_ans = f"{base}/webhooks/vonage/answer"
    want_ev = f"{base}/webhooks/vonage/events"
    if (
        (wh.get("answer_url") or {}).get("address") == want_ans
        and (wh.get("event_url") or {}).get("address") == want_ev
        and voice.get("signed_callbacks") is True
    ):
        return "UNCHANGED"
    wh["answer_url"] = {"address": want_ans, "http_method": "POST"}
    wh["event_url"] = {"address": want_ev, "http_method": "POST"}
    voice["webhooks"] = wh
    voice["signed_callbacks"] = True
    cur["capabilities"]["voice"] = voice
    payload = {
        "name": cur["name"],
        "keys": {"public_key": cur["keys"]["public_key"]},
        "capabilities": cur["capabilities"],
    }
    res = httpx.put(url, headers=hdr, json=payload, timeout=10.0)
    return "SYNCED" if res.status_code == 200 else f"ERR:{res.status_code}"


def issue_links() -> dict[str, str]:
    org = os.environ.get("ARBIO_ORG", DEFAULT_ORG)
    resv = os.environ.get("ARBIO_GUEST_RESERVATION", DEFAULT_RESV)
    phone = os.environ.get("ARBIO_STAFF_PHONE", "").strip()
    if not phone:
        with transaction() as db:
            row = db.execute("SELECT phone FROM staff_phones ORDER BY rowid DESC LIMIT 1").fetchone()
            if row:
                phone = str(row["phone"])
    staff_link = enroll.issue("staff", org=org, team="Guest Communication", phone=phone or None)
    guest_link = enroll.issue("guest", reservation=resv)
    return {
        "staff": f"{staff_link}&role=staff&auto=1&home=1",
        "guest": f"{guest_link}&role=guest&auto=1",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_sync = sub.add_parser("sync-vonage")
    p_sync.add_argument("base_url")
    sub.add_parser("issue-links")
    args = parser.parse_args()
    if args.cmd == "sync-vonage":
        print(sync_vonage(args.base_url))
    elif args.cmd == "issue-links":
        print(json.dumps(issue_links()))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERR:{exc}", file=sys.stderr)
        sys.exit(1)
