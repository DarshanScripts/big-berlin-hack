import argparse
import json
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .intelligence import classify_cluster
from .outreach import safe_text
from .store import encode, initialize, settings, transaction

REVISION = "a7b21339410208ae14a84d1667c0942bbfe449f5"


def _resolve_email_units(email_row: dict, units: dict, properties: dict) -> list[str]:
    text = f"{email_row.get('subject', '')} {email_row.get('body', '')}".lower()
    prop_by_pms = {p["pmsId"]: p for p in properties.values() if p.get("pmsId")}

    has_front = bool(re.search(r"\b(vorderhaus|vh|front building)\b", text))
    has_back = bool(re.search(r"\b(hinterhaus|hh|back building)\b", text))
    floor_match = re.search(r"\b(\d+)\.\s*og\b|\b(\d+)(?:st|nd|rd|th)\s+floor\b", text)
    target_floor = int(floor_match.group(1) or floor_match.group(2)) if floor_match else None

    prop_units: list[tuple[str, dict, str]] = []
    for uid, u in units.items():
        bld = prop_by_pms.get(u.get("parent"))
        prp = prop_by_pms.get(bld.get("parent")) if bld else None
        uprof = u.get("profile") or {}
        uname = (uprof.get("name") or "").lower()
        pprof = (prp.get("profile") or {}) if prp else {}
        pname = (pprof.get("name") or "").lower()
        street = ((pprof.get("address") or {}).get("street") or "").lower()
        tokens = [
            tok for tok in re.findall(r"[a-zäöüß]{5,}", f"{pname} {street}")
            if tok not in {"straße", "strasse", "residenz", "gasse", "platz"}
        ]
        if (uname and uname in text) or any(tok in text for tok in tokens):
            b_blob = " ".join([
                json.dumps((bld.get("accessInfo") or {}) if bld else {}).lower(),
                (uprof.get("headline") or "").lower(),
                (uprof.get("description") or "").lower(),
            ])
            prop_units.append((uid, uprof, b_blob))

    if not prop_units:
        return []

    explicit_unit = [
        uid for uid, uprof, _ in prop_units
        if (
            ((uprof.get("name") or "").lower() and (uprof.get("name") or "").lower() in text)
            or (
                (uprof.get("unitNumber") or "").strip()
                and re.search(
                    r"(?<!\w)" + re.escape((uprof.get("unitNumber") or "").strip().lower()) + r"(?!\w)",
                    text,
                )
                and (
                    len((uprof.get("unitNumber") or "").strip()) >= 4
                    or any(
                        tag in text
                        for tag in (
                            f"flat {(uprof.get('unitNumber') or '').strip().lower()}",
                            f"wohnung {(uprof.get('unitNumber') or '').strip().lower()}",
                            f"top {(uprof.get('unitNumber') or '').strip().lower()}",
                        )
                    )
                )
            )
        )
    ]
    if explicit_unit:
        return list(dict.fromkeys(explicit_unit))

    filtered = prop_units
    if has_front and not has_back:
        front_only = [item for item in filtered if "front building" in item[2] or "vorderhaus" in item[2]]
        if front_only:
            filtered = front_only
    elif has_back and not has_front:
        back_only = [item for item in filtered if "back building" in item[2] or "hinterhaus" in item[2]]
        if back_only:
            filtered = back_only

    if target_floor is not None:
        floor_only = [item for item in filtered if item[1].get("floor") == target_floor]
        if floor_only:
            filtered = floor_only

    return list(dict.fromkeys(uid for uid, _, _ in filtered))


def read_pack(path):
    git_bin = shutil.which("git") or "git"
    revision = subprocess.check_output([git_bin, "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    if revision != REVISION:
        raise ValueError(f"Expected Arbio pack {REVISION}, found {revision}.")
    changed = subprocess.check_output(
        [git_bin, "-C", str(path), "status", "--porcelain", "--untracked-files=no"], text=True
    )
    if changed.strip():
        raise ValueError("Restore the pinned Arbio data files before importing.")

    def read(name):
        file_path = path / "data" / f"{name}.json"
        return json.loads(file_path.read_text(encoding="utf-8")) if file_path.exists() else []

    meta = read("_meta")
    org = meta["organisationId"]
    snapshot = datetime.fromisoformat(meta["snapshotAt"])
    properties_list = read("properties")
    properties = {row["resourceId"]: row for row in properties_list}
    units = {row["resourceId"]: row for row in read("units")}
    reservations = {row["resourceId"]: row for row in read("reservations")}
    records = []
    missing = Counter()

    def add(kind, key, unit, at, data):
        effective = datetime.fromisoformat(at.replace("Z", "+00:00"))
        if effective <= snapshot:
            records.append((org, kind, str(key), unit, effective.isoformat(), encode(data)))

    for row in read("situations"):
        refs = row["refs"]
        associated = refs["reservationResourceIds"]
        names = list(dict.fromkeys(
            reservations[key]["listingName"] for key in associated if key in reservations
        ))
        add("situation", row["id"], None, meta["snapshotAt"], {
            "title": row["title"],
            "cluster": classify_cluster(row["title"]),
            "units": names,
            "unitIds": refs["unitResourceIds"],
            "reservations": associated,
        })

    by_unit_active: dict[str, list[dict]] = defaultdict(list)
    for reservation in reservations.values():
        if reservation["unitResourceId"] not in units:
            missing["reservation.unit"] += 1
        add("reservation", reservation["resourceId"], reservation["unitResourceId"], reservation["reservationCreatedAt"], {
            "listing": reservation["listingName"],
            "channel": reservation["channelName"],
            "guestName": (reservation.get("guest") or {}).get("fullName"),
            "arrivalDate": reservation.get("arrivalDate"),
            "departureDate": reservation.get("departureDate"),
            "lifecycleState": reservation.get("lifecycleState"),
            "paymentState": reservation.get("paymentState"),
        })
        if reservation.get("lifecycleState") != "cancelled":
            by_unit_active[reservation["unitResourceId"]].append(reservation)

    for uid, rlist in by_unit_active.items():
        ordered = sorted(rlist, key=lambda r: (r.get("arrivalDate") or "", r.get("departureDate") or ""))
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                a, b = ordered[i], ordered[j]
                if (a.get("departureDate") or "") > (b.get("arrivalDate") or ""):
                    later_created = max(a["reservationCreatedAt"], b["reservationCreatedAt"])
                    add("conflict", f"overlap-{a['resourceId'][-6:]}-{b['resourceId'][-6:]}", uid, later_created, {
                        "kind": "double_booking",
                        "reservations": [a["resourceId"], b["resourceId"]],
                        "summary": (
                            f"Paid double booking overlap: {(a.get('guest') or {}).get('fullName', 'Guest A')} "
                            f"({a.get('channelName')}, {a.get('arrivalDate')} to {a.get('departureDate')}) overlaps "
                            f"{(b.get('guest') or {}).get('fullName', 'Guest B')} "
                            f"({b.get('channelName')}, {b.get('arrivalDate')} to {b.get('departureDate')})."
                        ),
                    })

    lock_to_unit: dict[str, str] = {}
    for name, src in (("units", units.values()), ("properties", properties_list)):
        for row in src:
            profile = row.get("profile") or {}
            op_info = row.get("operationalInfo") or {}
            add(name, row["resourceId"], row["resourceId"] if name == "units" else None, meta["snapshotAt"], {
                **{key: row[key] for key in ("resourceId", "layer", "pmsId", "parent", "maxOccupancy", "bedrooms", "maxPetsAllowed") if key in row},
                "name": profile.get("name"),
                "notes": safe_text(op_info.get("notes"))[:1200] if op_info.get("notes") else None,
            })
            for step in (row.get("accessInfo") or {}).get("checkInSteps") or []:
                lock_id = ((step.get("lock") or {}).get("smartLockResourceId"))
                if lock_id and name == "units":
                    lock_to_unit[lock_id] = row["resourceId"]

    for row in units.values():
        for equipment in row.get("equipmentAndAmenities") or []:
            if not isinstance(equipment, dict) or "resourceId" not in equipment:
                continue
            description = {
                key: equipment[key]
                for key in ("name", "type", "brand", "model", "description", "status", "statusNote", "location")
                if equipment.get(key) is not None
            }
            if description:
                add("equipment", equipment["resourceId"], row["resourceId"], meta["snapshotAt"], description)

    for row in read("cleaning_and_repairs"):
        if row["unitResourceId"] not in units:
            missing["job.unit"] += 1
            continue
        is_maint = row["department"] == "maintenance"
        when = row.get("finishedAt")
        if not when and is_maint:
            sched_date = row.get("scheduledDate")
            sched_time = row.get("scheduledTime") or "10:00"
            when = f"{sched_date}T{sched_time}:00+01:00" if sched_date else meta["snapshotAt"]
        if when:
            add("repair" if is_maint else "cleaning", row["jobId"], row["unitResourceId"], when, {
                "name": row.get("name"),
                "department": row.get("department"),
                "statusName": row.get("statusName") or row.get("status"),
                "status": "finished" if row.get("finishedAt") else "not_started",
                "assignees": row.get("assignees") or [],
                "notes": safe_text(row.get("notes"))[:800] if row.get("notes") else None,
                "reservation": row.get("reservationResourceId"),
            })

    for conversation in read("conversations"):
        reservation = reservations.get(conversation["reservationResourceId"])
        if not reservation:
            missing["conversation.reservation"] += 1
            continue
        for message in conversation["messages"]:
            if message.get("date"):
                add("message", message["id"], reservation["unitResourceId"], message["date"], {
                    "reservation": reservation["resourceId"],
                    "direction": "inbound" if message["isIncoming"] else "outbound",
                    "channel": message.get("communicationType") or conversation.get("type") or "chat",
                    "sentBy": message.get("sentBy"),
                    "seen": message.get("isSeen"),
                    "text": re.sub(r"\b\d{4,8}\b", "[number]", safe_text(message.get("body")))[:1800],
                })

    for email_row in read("emails"):
        matched_units = _resolve_email_units(email_row, units, properties)
        sender = email_row.get("from") or {}
        when = email_row.get("receivedAt") or meta["snapshotAt"]
        add("email", email_row["id"], matched_units[0] if matched_units else None, when, {
            "fromName": sender.get("name") or sender.get("email") or "External sender",
            "to": email_row.get("to") or [],
            "subject": safe_text(email_row.get("subject"))[:240],
            "body": safe_text(email_row.get("body"))[:2400],
            "read": bool(email_row.get("read")),
            "attachments": email_row.get("attachments") or [],
            "unitIds": matched_units,
        })

    smart_locks = read("smart_locks")
    if isinstance(smart_locks, dict):
        for dev in smart_locks.get("devices") or []:
            uid = lock_to_unit.get(dev["resourceId"])
            when = dev.get("lastSeenAt") or meta["snapshotAt"]
            add("smart_lock", dev["resourceId"], uid, when, {
                "name": dev.get("name"),
                "provider": dev.get("provider"),
                "deviceKind": dev.get("deviceKind"),
                "status": dev.get("status"),
                "batteryLevel": dev.get("batteryLevel"),
                "lockState": dev.get("lockState"),
            })
        for code_row in smart_locks.get("accessCodes") or []:
            when = code_row.get("validFrom") or meta["snapshotAt"]
            res = reservations.get(code_row.get("reservationResourceId"))
            add("access_code", code_row["resourceId"], res["unitResourceId"] if res else None, when, {
                "smartLockResourceId": code_row.get("smartLockResourceId"),
                "reservation": code_row.get("reservationResourceId"),
                "status": code_row.get("status"),
                "validFrom": code_row.get("validFrom"),
                "validUntil": code_row.get("validUntil"),
            })

    for person in read("people"):
        attrs = person.get("attributes") or {}
        add("person", person["_id"], None, meta["snapshotAt"], {
            "type": person.get("type"),
            "name": person.get("name"),
            "description": person.get("description"),
            "parent": person.get("parent"),
            "languages": attrs.get("languages") or [],
            "availability": attrs.get("availability"),
            "city": attrs.get("city"),
        })

    for row in read("knowledge"):
        revision = row["latestRevision"]
        if row["status"] != "published" or not row["aiEligible"]:
            continue
        add("knowledge", row["resourceId"], None, revision["createdAt"], {
            "title": revision["title"], "summary": revision["summary"],
            "body": revision["bodyMarkdown"], "links": row["links"],
        })
    return org, reservations, records, missing


def import_pack(path, clickhouse=False):
    org, reservations, records, missing = read_pack(path)
    initialize()
    with transaction(write=True) as db:
        db.execute("DELETE FROM source_records WHERE org=?", (org,))
        db.executemany("INSERT INTO source_records VALUES (?,?,?,?,?,?)", records)
        db.executemany(
            "INSERT OR REPLACE INTO reservations VALUES (?,?,?,?)",
            [(key, org, value["unitResourceId"], encode({
                field: value[field] for field in ("arrivalDate", "departureDate", "lifecycleState")
            })) for key, value in reservations.items()],
        )
    chunks = None
    if clickhouse:
        from .knowledge import publish
        chunks = publish(org, REVISION, records)
    print(json.dumps({"clickhouseChunks": chunks, "revision": REVISION, "reservations": len(reservations),
                      "records": dict(Counter(record[1] for record in records)), "missingLinks": missing}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", type=Path, default=settings.arbio_pack_path)
    parser.add_argument("--clickhouse", action="store_true", help="Also publish to the configured ClickHouse database.")
    args = parser.parse_args()
    import_pack(args.path, args.clickhouse)
