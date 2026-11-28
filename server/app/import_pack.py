import argparse
import json
import re
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path

from .intelligence import classify_cluster
from .outreach import safe_text
from .store import encode, initialize, settings, transaction

REVISION = "a7b21339410208ae14a84d1667c0942bbfe449f5"


def read_pack(path):
    revision = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    if revision != REVISION:
        raise ValueError(f"Expected Arbio pack {REVISION}, found {revision}.")
    changed = subprocess.check_output(
        ["git", "-C", str(path), "status", "--porcelain", "--untracked-files=no"], text=True
    )
    if changed.strip():
        raise ValueError("Restore the pinned Arbio data files before importing.")


    def read(name):
        return json.loads((path / "data" / f"{name}.json").read_text())

    meta = read("_meta")
    org = meta["organisationId"]
    snapshot = datetime.fromisoformat(meta["snapshotAt"])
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

    for reservation in reservations.values():
        if reservation["unitResourceId"] not in units:
            missing["reservation.unit"] += 1
        add("reservation", reservation["resourceId"], reservation["unitResourceId"], reservation["reservationCreatedAt"], {
            "listing": reservation["listingName"], "channel": reservation["channelName"],
        })
    for name in ("units", "properties"):
        for row in read(name):
            add(name, row["resourceId"], row["resourceId"] if name == "units" else None, meta["snapshotAt"],
                {key: row[key] for key in ("resourceId", "layer", "pmsId", "parent") if key in row})
    for row in units.values():
        for equipment in row.get("equipmentAndAmenities") or []:
            if not isinstance(equipment, dict) or "resourceId" not in equipment:
                continue
            description = {key: equipment[key] for key in ("name", "type", "brand", "model", "description") if key in equipment}
            if description:
                add("equipment", equipment["resourceId"], row["resourceId"], meta["snapshotAt"], description)
    for row in read("cleaning_and_repairs"):
        if row["unitResourceId"] not in units:
            missing["job.unit"] += 1
            continue
        if row["finishedAt"]:
            add("repair" if row["department"] == "maintenance" else "cleaning",
                row["jobId"], row["unitResourceId"], row["finishedAt"],
                {key: row[key] for key in ("name", "department", "statusName")})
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
                    "text": re.sub(r"\b\d{4,8}\b", "[number]", safe_text(message.get("body")))[:1800],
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
