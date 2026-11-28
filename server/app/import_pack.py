from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import clickhouse_connect

from app.case_service import CaseService
from app.config import Settings
from app.contracts import to_rfc3339, utc_now
from app.db import Database
from app.events import EventBroker

PINNED_PACK_REVISION = "a7b21339410208ae14a84d1667c0942bbfe449f5"


@dataclass
class ImportReport:
    pack_revision: str
    org_id: str
    snapshot_at: str
    counts: dict[str, int] = field(default_factory=dict)
    missing_links: list[str] = field(default_factory=list)
    embedding_model: str = ""
    embedding_dim: int = 0
    clickhouse_loaded: bool = False


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _git_revision(pack_path: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(pack_path), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out
    except Exception:
        return "unknown"


def _embed_texts(settings: Settings, texts: list[str]) -> tuple[str, int, list[list[float]]]:
    if not texts or not settings.google_api_key:
        return settings.gemini_embedding_model, 0, [[] for _ in texts]
    try:
        from google import genai

        client = genai.Client(api_key=settings.google_api_key)
        vectors: list[list[float]] = []
        for text in texts:
            resp = client.models.embed_content(
                model=settings.gemini_embedding_model,
                contents=text,
            )
            if resp.embeddings and resp.embeddings[0].values:
                vectors.append([float(v) for v in resp.embeddings[0].values])
            else:
                vectors.append([])
        dim = len(vectors[0]) if vectors and vectors[0] else 0
        return settings.gemini_embedding_model, dim, vectors
    except Exception:
        return settings.gemini_embedding_model, 0, [[] for _ in texts]


def _ensure_sqlite_pack_cache(db: Database) -> None:
    with db._write_lock:
        conn = db.connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS pack_facts_cache (
                    org_id TEXT NOT NULL,
                    pack_revision TEXT NOT NULL,
                    record_type TEXT NOT NULL,
                    source_record_id TEXT NOT NULL,
                    reservation_id TEXT,
                    unit_id TEXT,
                    scope TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    effective_at TEXT NOT NULL,
                    excerpt TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (org_id, pack_revision, record_type, source_record_id)
                );
                CREATE INDEX IF NOT EXISTS idx_pack_facts_unit
                    ON pack_facts_cache(org_id, unit_id, record_type);
                CREATE INDEX IF NOT EXISTS idx_pack_facts_resv
                    ON pack_facts_cache(org_id, reservation_id, record_type);
                CREATE TABLE IF NOT EXISTS pack_knowledge_cache (
                    chunk_id TEXT PRIMARY KEY,
                    org_id TEXT NOT NULL,
                    pack_revision TEXT NOT NULL,
                    source_record_id TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    effective_at TEXT NOT NULL,
                    text TEXT NOT NULL,
                    embedding_model TEXT NOT NULL,
                    embedding_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pack_knowledge_scope
                    ON pack_knowledge_cache(org_id, scope_id, effective_at);
                """
            )
        finally:
            conn.close()


def _create_clickhouse_tables(client: Any) -> None:
    ddl_statements = [
        """
        CREATE TABLE IF NOT EXISTS arbio_reservations (
            org_id String,
            pack_revision String,
            source_record_id String,
            unit_id String,
            building_id String,
            property_id String,
            city_id String,
            guest_name String,
            listing_name String,
            arrival_date String,
            departure_date String,
            lifecycle_state String,
            effective_at DateTime64(3, 'UTC'),
            payload_json String
        ) ENGINE = ReplacingMergeTree()
        ORDER BY (org_id, pack_revision, source_record_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS arbio_units (
            org_id String,
            pack_revision String,
            source_record_id String,
            pms_id String,
            building_id String,
            property_id String,
            city_id String,
            unit_name String,
            effective_at DateTime64(3, 'UTC'),
            payload_json String
        ) ENGINE = ReplacingMergeTree()
        ORDER BY (org_id, pack_revision, source_record_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS arbio_equipment (
            org_id String,
            pack_revision String,
            source_record_id String,
            unit_id String,
            name String,
            brand String,
            model String,
            location String,
            status String,
            notes String,
            effective_at DateTime64(3, 'UTC')
        ) ENGINE = ReplacingMergeTree()
        ORDER BY (org_id, pack_revision, unit_id, source_record_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS arbio_repairs (
            org_id String,
            pack_revision String,
            source_record_id String,
            unit_id String,
            reservation_id String,
            department String,
            name String,
            status String,
            assignees String,
            notes String,
            effective_at DateTime64(3, 'UTC')
        ) ENGINE = ReplacingMergeTree()
        ORDER BY (org_id, pack_revision, unit_id, source_record_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS arbio_messages (
            org_id String,
            pack_revision String,
            source_record_id String,
            conversation_id String,
            reservation_id String,
            unit_id String,
            direction String,
            sent_by String,
            body String,
            effective_at DateTime64(3, 'UTC')
        ) ENGINE = ReplacingMergeTree()
        ORDER BY (org_id, pack_revision, reservation_id, source_record_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS knowledge_chunks (
            chunk_id String,
            org_id String,
            pack_revision String,
            source_record_id String,
            scope String,
            scope_id String,
            effective_at DateTime64(3, 'UTC'),
            text String,
            embedding_model String,
            embedding_dim UInt32,
            embedding Array(Float32)
        ) ENGINE = ReplacingMergeTree()
        ORDER BY (org_id, pack_revision, scope_id, chunk_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS arbio_import_runs (
            org_id String,
            pack_revision String,
            snapshot_at DateTime64(3, 'UTC'),
            embedding_model String,
            embedding_dim UInt32,
            imported_at DateTime64(3, 'UTC')
        ) ENGINE = MergeTree()
        ORDER BY (org_id, pack_revision, imported_at)
        """,
    ]
    for ddl in ddl_statements:
        client.command(ddl)


def import_pack(
    pack_path: Path,
    settings: Settings,
    *,
    db: Database | None = None,
    verify_revision: bool = True,
    use_clickhouse: bool = True,
    use_embeddings: bool = True,
) -> ImportReport:
    revision = _git_revision(pack_path)
    if verify_revision and revision != PINNED_PACK_REVISION:
        raise ValueError(
            f"Expected Arbio pack revision {PINNED_PACK_REVISION}, found {revision}"
        )

    data_dir = pack_path / "data"
    meta = json.loads((data_dir / "_meta.json").read_text(encoding="utf-8"))
    org_id: str = meta["organisationId"]
    snapshot_dt = _parse_iso(meta["snapshotAt"]) or utc_now()
    snapshot_iso = to_rfc3339(snapshot_dt) or ""

    properties = json.loads((data_dir / "properties.json").read_text(encoding="utf-8"))
    units = json.loads((data_dir / "units.json").read_text(encoding="utf-8"))
    reservations = json.loads((data_dir / "reservations.json").read_text(encoding="utf-8"))
    conversations = json.loads((data_dir / "conversations.json").read_text(encoding="utf-8"))
    knowledge = json.loads((data_dir / "knowledge.json").read_text(encoding="utf-8"))
    repairs = json.loads((data_dir / "cleaning_and_repairs.json").read_text(encoding="utf-8"))

    report = ImportReport(pack_revision=revision, org_id=org_id, snapshot_at=snapshot_iso)

    prop_by_pms = {p["pmsId"]: p for p in properties if p.get("pmsId")}
    known_resource_ids: set[str] = {p["resourceId"] for p in properties}

    unit_rows: list[dict[str, Any]] = []
    equipment_rows: list[dict[str, Any]] = []
    unit_hierarchy: dict[str, tuple[str, str, str]] = {}

    for unit in units:
        uid = unit["resourceId"]
        known_resource_ids.add(uid)
        building_prop = prop_by_pms.get(unit.get("parent") or "")
        if not building_prop:
            report.missing_links.append(f"unit:{uid}->parent:{unit.get('parent')}")
            building_id, property_id, city_id = uid, uid, ""
        else:
            building_id = building_prop["resourceId"]
            prop_node = prop_by_pms.get(building_prop.get("parent") or "")
            property_id = prop_node["resourceId"] if prop_node else building_id
            city_node = prop_by_pms.get(prop_node.get("parent") or "") if prop_node else None
            city_id = city_node["resourceId"] if city_node else ""
        unit_hierarchy[uid] = (building_id, property_id, city_id)

        eff_dt = _parse_iso(unit.get("updatedAt")) or _parse_iso(unit.get("createdAt")) or snapshot_dt
        if eff_dt > snapshot_dt:
            eff_dt = snapshot_dt
        unit_rows.append(
            {
                "source_record_id": uid,
                "pms_id": unit.get("pmsId") or "",
                "building_id": building_id,
                "property_id": property_id,
                "city_id": city_id,
                "unit_name": (unit.get("profile") or {}).get("name") or uid,
                "effective_at": eff_dt,
                "payload_json": json.dumps(
                    {
                        "name": (unit.get("profile") or {}).get("name"),
                        "unitNumber": (unit.get("profile") or {}).get("unitNumber"),
                        "buildingId": building_id,
                        "propertyId": property_id,
                        "cityId": city_id,
                    }
                ),
            }
        )

        for eq in unit.get("equipmentAndAmenities") or []:
            eq_id = eq.get("resourceId")
            if not eq_id or eq.get("suppressed"):
                continue
            equipment_rows.append(
                {
                    "source_record_id": eq_id,
                    "unit_id": uid,
                    "name": eq.get("name") or "",
                    "brand": eq.get("brand") or "",
                    "model": eq.get("model") or "",
                    "location": eq.get("location") or "",
                    "status": eq.get("status") or "",
                    "notes": eq.get("notes") or "",
                    "effective_at": eff_dt,
                }
            )

    resv_by_id: dict[str, dict[str, Any]] = {}
    reservation_rows: list[dict[str, Any]] = []
    for rsv in reservations:
        rid = rsv["resourceId"]
        uid = rsv.get("unitResourceId") or ""
        if uid not in unit_hierarchy:
            report.missing_links.append(f"reservation:{rid}->unit:{uid}")
            continue
        resv_by_id[rid] = rsv
        known_resource_ids.add(rid)
        building_id, property_id, city_id = unit_hierarchy[uid]
        eff_dt = _parse_iso(rsv.get("reservationCreatedAt")) or snapshot_dt
        if eff_dt > snapshot_dt:
            continue
        guest = rsv.get("guest") or {}
        guest_name = f"{guest.get('firstName', '')} {guest.get('lastName', '')}".strip() or "Guest"
        reservation_rows.append(
            {
                "source_record_id": rid,
                "unit_id": uid,
                "building_id": building_id,
                "property_id": property_id,
                "city_id": city_id,
                "guest_name": guest_name,
                "listing_name": rsv.get("listingName") or uid,
                "arrival_date": rsv.get("arrivalDate") or "",
                "departure_date": rsv.get("departureDate") or "",
                "lifecycle_state": rsv.get("lifecycleState") or "",
                "effective_at": eff_dt,
                "payload_json": json.dumps(
                    {
                        "reservationId": rid,
                        "unitId": uid,
                        "buildingId": building_id,
                        "propertyId": property_id,
                        "listingName": rsv.get("listingName"),
                        "arrivalDate": rsv.get("arrivalDate"),
                        "departureDate": rsv.get("departureDate"),
                        "lifecycleState": rsv.get("lifecycleState"),
                        "paymentState": rsv.get("paymentState"),
                    }
                ),
            }
        )

    repair_rows: list[dict[str, Any]] = []
    for job in repairs:
        uid = job.get("unitResourceId") or ""
        if uid not in unit_hierarchy:
            report.missing_links.append(f"repair:{job.get('jobId')}->unit:{uid}")
            continue
        eff_str = job.get("finishedAt") or (
            f"{job.get('scheduledDate')}T{job.get('scheduledTime') or '00:00'}:00+01:00"
            if job.get("scheduledDate")
            else None
        )
        eff_dt = _parse_iso(eff_str) or snapshot_dt
        if eff_dt > snapshot_dt:
            continue
        repair_rows.append(
            {
                "source_record_id": str(job["jobId"]),
                "unit_id": uid,
                "reservation_id": job.get("reservationResourceId") or "",
                "department": job.get("department") or "",
                "name": job.get("name") or "",
                "status": job.get("status") or "",
                "assignees": ", ".join(job.get("assignees") or []),
                "notes": job.get("notes") or "",
                "effective_at": eff_dt,
            }
        )

    message_rows: list[dict[str, Any]] = []
    for conv in conversations:
        rid = conv.get("reservationResourceId") or ""
        if rid not in resv_by_id:
            report.missing_links.append(f"conversation:{conv.get('id')}->reservation:{rid}")
            continue
        uid = resv_by_id[rid]["unitResourceId"]
        for msg in conv.get("messages") or []:
            eff_dt = _parse_iso(msg.get("date"))
            if eff_dt is None or eff_dt > snapshot_dt:
                continue
            message_rows.append(
                {
                    "source_record_id": str(msg["id"]),
                    "conversation_id": str(conv["id"]),
                    "reservation_id": rid,
                    "unit_id": uid,
                    "direction": "inbound" if msg.get("isIncoming") else "outbound",
                    "sent_by": msg.get("sentBy") or ("guest" if msg.get("isIncoming") else "staff"),
                    "body": msg.get("body") or "",
                    "effective_at": eff_dt,
                }
            )

    knowledge_rows: list[dict[str, Any]] = []
    for entry in knowledge:
        if entry.get("status") != "published" or not entry.get("aiEligible"):
            continue
        rev = entry.get("latestRevision") or {}
        eff_dt = _parse_iso(rev.get("createdAt") or rev.get("updatedAt")) or _parse_iso("2025-10-01T00:00:00Z")
        assert eff_dt is not None
        if eff_dt > snapshot_dt:
            continue
        title = rev.get("title") or ""
        body = rev.get("bodyMarkdown") or rev.get("summary") or ""
        full_text = f"{title}\n{body}".strip()
        if not full_text:
            continue
        for link in entry.get("links") or []:
            target_id = link.get("resourceId") or ""
            if target_id not in known_resource_ids:
                report.missing_links.append(
                    f"knowledge:{entry.get('resourceId')}->resource:{target_id}"
                )
                continue
            scope = _infer_scope(target_id)
            chunk_id = hashlib.sha256(
                f"{revision}:{entry['resourceId']}:{target_id}:0".encode("utf-8")
            ).hexdigest()[:24]
            knowledge_rows.append(
                {
                    "chunk_id": f"chk_{chunk_id}",
                    "source_record_id": entry["resourceId"],
                    "scope": scope,
                    "scope_id": target_id,
                    "effective_at": eff_dt,
                    "text": full_text,
                }
            )

    emb_model, emb_dim, embeddings = (
        _embed_texts(settings, [k["text"] for k in knowledge_rows])
        if use_embeddings
        else (settings.gemini_embedding_model, 0, [[] for _ in knowledge_rows])
    )
    report.embedding_model = emb_model
    report.embedding_dim = emb_dim
    for idx, k in enumerate(knowledge_rows):
        k["embedding_model"] = emb_model
        k["embedding_dim"] = emb_dim
        k["embedding"] = embeddings[idx]

    database = db or Database(settings.resolved_database_path)
    _ensure_sqlite_pack_cache(database)
    svc = CaseService(database, EventBroker(database), settings)
    for r in reservation_rows:
        svc.seed_org_reservation(
            org_id=org_id,
            org_name="Arbio",
            reservation_id=r["source_record_id"],
            unit_id=r["unit_id"],
            building_id=r["building_id"],
            property_id=r["property_id"],
            guest_name=r["guest_name"],
            listing_name=r["listing_name"],
            arrival_date=r["arrival_date"],
            departure_date=r["departure_date"],
            lifecycle_state=r["lifecycle_state"],
        )

    with database.transaction() as conn:
        conn.execute(
            "DELETE FROM pack_facts_cache WHERE org_id = ? AND pack_revision = ?",
            (org_id, revision),
        )
        conn.execute(
            "DELETE FROM pack_knowledge_cache WHERE org_id = ? AND pack_revision = ?",
            (org_id, revision),
        )
        for r in reservation_rows:
            excerpt = (
                f"Reservation {r['source_record_id']} for {r['listing_name']} "
                f"({r['arrival_date']} to {r['departure_date']}, state={r['lifecycle_state']})."
            )
            conn.execute(
                """
                INSERT INTO pack_facts_cache VALUES (?, ?, 'reservation', ?, ?, ?, 'reservation', ?, ?, ?, ?)
                """,
                (
                    org_id,
                    revision,
                    r["source_record_id"],
                    r["source_record_id"],
                    r["unit_id"],
                    r["source_record_id"],
                    to_rfc3339(r["effective_at"]),
                    excerpt,
                    r["payload_json"],
                ),
            )
        for eq in equipment_rows:
            excerpt = (
                f"{eq['name']}: {eq['brand']} {eq['model']} ({eq['location']}), "
                f"status={eq['status']}. {eq['notes']}"
            ).strip()
            conn.execute(
                """
                INSERT INTO pack_facts_cache VALUES (?, ?, 'equipment', ?, NULL, ?, 'unit', ?, ?, ?, ?)
                """,
                (
                    org_id,
                    revision,
                    eq["source_record_id"],
                    eq["unit_id"],
                    eq["unit_id"],
                    to_rfc3339(eq["effective_at"]),
                    excerpt,
                    json.dumps({k: v for k, v in eq.items() if k != "effective_at"}),
                ),
            )
        for rep in repair_rows:
            excerpt = (
                f"Repair {rep['source_record_id']} ({rep['department']}, {rep['status']}): "
                f"{rep['name']}. Notes: {rep['notes']}"
            ).strip()
            conn.execute(
                """
                INSERT INTO pack_facts_cache VALUES (?, ?, 'repair', ?, ?, ?, 'unit', ?, ?, ?, ?)
                """,
                (
                    org_id,
                    revision,
                    rep["source_record_id"],
                    rep["reservation_id"] or None,
                    rep["unit_id"],
                    rep["unit_id"],
                    to_rfc3339(rep["effective_at"]),
                    excerpt,
                    json.dumps({k: v for k, v in rep.items() if k != "effective_at"}),
                ),
            )
        for msg in message_rows:
            excerpt = f"[{msg['direction']} / {msg['sent_by']}] {msg['body']}"
            conn.execute(
                """
                INSERT INTO pack_facts_cache VALUES (?, ?, 'prior_message', ?, ?, ?, 'reservation', ?, ?, ?, ?)
                """,
                (
                    org_id,
                    revision,
                    msg["source_record_id"],
                    msg["reservation_id"],
                    msg["unit_id"],
                    msg["reservation_id"],
                    to_rfc3339(msg["effective_at"]),
                    excerpt,
                    json.dumps({k: v for k, v in msg.items() if k != "effective_at"}),
                ),
            )
        for k in knowledge_rows:
            conn.execute(
                """
                INSERT INTO pack_knowledge_cache VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    k["chunk_id"],
                    org_id,
                    revision,
                    k["source_record_id"],
                    k["scope"],
                    k["scope_id"],
                    to_rfc3339(k["effective_at"]),
                    k["text"],
                    k["embedding_model"],
                    json.dumps(k["embedding"]),
                ),
            )

    if use_clickhouse and settings.clickhouse_host:
        ch_user = settings.clickhouse_importer_user or settings.clickhouse_user
        ch_password = settings.clickhouse_importer_password or settings.clickhouse_password
        client = clickhouse_connect.get_client(
            host=settings.clickhouse_host,
            port=settings.clickhouse_port,
            username=ch_user,
            password=ch_password,
            database=settings.clickhouse_database,
            secure=True,
            connect_timeout=10,
            send_receive_timeout=30,
        )
        _create_clickhouse_tables(client)
        for table in (
            "arbio_reservations",
            "arbio_units",
            "arbio_equipment",
            "arbio_repairs",
            "arbio_messages",
            "knowledge_chunks",
        ):
            client.command(
                f"ALTER TABLE {table} DELETE WHERE org_id = %(org_id)s AND pack_revision = %(rev)s SETTINGS mutations_sync = 1",
                parameters={"org_id": org_id, "rev": revision},
            )

        if reservation_rows:
            client.insert(
                "arbio_reservations",
                [
                    [
                        org_id,
                        revision,
                        r["source_record_id"],
                        r["unit_id"],
                        r["building_id"],
                        r["property_id"],
                        r["city_id"],
                        r["guest_name"],
                        r["listing_name"],
                        r["arrival_date"],
                        r["departure_date"],
                        r["lifecycle_state"],
                        r["effective_at"],
                        r["payload_json"],
                    ]
                    for r in reservation_rows
                ],
                column_names=[
                    "org_id",
                    "pack_revision",
                    "source_record_id",
                    "unit_id",
                    "building_id",
                    "property_id",
                    "city_id",
                    "guest_name",
                    "listing_name",
                    "arrival_date",
                    "departure_date",
                    "lifecycle_state",
                    "effective_at",
                    "payload_json",
                ],
            )
        if unit_rows:
            client.insert(
                "arbio_units",
                [
                    [
                        org_id,
                        revision,
                        u["source_record_id"],
                        u["pms_id"],
                        u["building_id"],
                        u["property_id"],
                        u["city_id"],
                        u["unit_name"],
                        u["effective_at"],
                        u["payload_json"],
                    ]
                    for u in unit_rows
                ],
                column_names=[
                    "org_id",
                    "pack_revision",
                    "source_record_id",
                    "pms_id",
                    "building_id",
                    "property_id",
                    "city_id",
                    "unit_name",
                    "effective_at",
                    "payload_json",
                ],
            )
        if equipment_rows:
            client.insert(
                "arbio_equipment",
                [
                    [
                        org_id,
                        revision,
                        e["source_record_id"],
                        e["unit_id"],
                        e["name"],
                        e["brand"],
                        e["model"],
                        e["location"],
                        e["status"],
                        e["notes"],
                        e["effective_at"],
                    ]
                    for e in equipment_rows
                ],
                column_names=[
                    "org_id",
                    "pack_revision",
                    "source_record_id",
                    "unit_id",
                    "name",
                    "brand",
                    "model",
                    "location",
                    "status",
                    "notes",
                    "effective_at",
                ],
            )
        if repair_rows:
            client.insert(
                "arbio_repairs",
                [
                    [
                        org_id,
                        revision,
                        r["source_record_id"],
                        r["unit_id"],
                        r["reservation_id"],
                        r["department"],
                        r["name"],
                        r["status"],
                        r["assignees"],
                        r["notes"],
                        r["effective_at"],
                    ]
                    for r in repair_rows
                ],
                column_names=[
                    "org_id",
                    "pack_revision",
                    "source_record_id",
                    "unit_id",
                    "reservation_id",
                    "department",
                    "name",
                    "status",
                    "assignees",
                    "notes",
                    "effective_at",
                ],
            )
        if message_rows:
            client.insert(
                "arbio_messages",
                [
                    [
                        org_id,
                        revision,
                        m["source_record_id"],
                        m["conversation_id"],
                        m["reservation_id"],
                        m["unit_id"],
                        m["direction"],
                        m["sent_by"],
                        m["body"],
                        m["effective_at"],
                    ]
                    for m in message_rows
                ],
                column_names=[
                    "org_id",
                    "pack_revision",
                    "source_record_id",
                    "conversation_id",
                    "reservation_id",
                    "unit_id",
                    "direction",
                    "sent_by",
                    "body",
                    "effective_at",
                ],
            )
        if knowledge_rows:
            client.insert(
                "knowledge_chunks",
                [
                    [
                        k["chunk_id"],
                        org_id,
                        revision,
                        k["source_record_id"],
                        k["scope"],
                        k["scope_id"],
                        k["effective_at"],
                        k["text"],
                        k["embedding_model"],
                        k["embedding_dim"],
                        k["embedding"],
                    ]
                    for k in knowledge_rows
                ],
                column_names=[
                    "chunk_id",
                    "org_id",
                    "pack_revision",
                    "source_record_id",
                    "scope",
                    "scope_id",
                    "effective_at",
                    "text",
                    "embedding_model",
                    "embedding_dim",
                    "embedding",
                ],
            )
        client.insert(
            "arbio_import_runs",
            [[org_id, revision, snapshot_dt, emb_model, emb_dim, utc_now()]],
            column_names=[
                "org_id",
                "pack_revision",
                "snapshot_at",
                "embedding_model",
                "embedding_dim",
                "imported_at",
            ],
        )
        report.clickhouse_loaded = True

    report.counts = {
        "units": len(unit_rows),
        "reservations": len(reservation_rows),
        "equipment": len(equipment_rows),
        "repairs": len(repair_rows),
        "messages": len(message_rows),
        "knowledgeChunks": len(knowledge_rows),
    }
    return report


def _infer_scope(resource_id: str) -> str:
    if resource_id.startswith("unt-"):
        return "unit"
    if resource_id.startswith("bld-"):
        return "building"
    if resource_id.startswith("prp-"):
        return "property"
    if resource_id.startswith("cty-"):
        return "city"
    return "unit"


def main() -> None:
    parser = argparse.ArgumentParser(description="Import pinned Arbio data pack")
    parser.add_argument("pack_path", help="Path to cloned arbio-bbh-2026 directory")
    parser.add_argument("--allow-unpinned", action="store_true")
    parser.add_argument("--skip-clickhouse", action="store_true")
    parser.add_argument("--skip-embeddings", action="store_true")
    args = parser.parse_args()

    settings = Settings()
    report = import_pack(
        Path(args.pack_path).resolve(),
        settings,
        verify_revision=not args.allow_unpinned,
        use_clickhouse=not args.skip_clickhouse,
        use_embeddings=not args.skip_embeddings,
    )
    print(
        json.dumps(
            {
                "packRevision": report.pack_revision,
                "orgId": report.org_id,
                "snapshotAt": report.snapshot_at,
                "clickhouseLoaded": report.clickhouse_loaded,
                "embeddingModel": report.embedding_model,
                "embeddingDim": report.embedding_dim,
                "counts": report.counts,
                "missingLinks": report.missing_links,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
