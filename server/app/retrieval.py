from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from typing import Any

import clickhouse_connect

from app.case_service import redact_text
from app.config import Settings
from app.contracts import Evidence, to_rfc3339, utc_now
from app.db import Database
from app.import_pack import PINNED_PACK_REVISION, _ensure_sqlite_pack_cache

TOKEN_RE = re.compile(r"[a-z0-9äöüß]+")


def _stable_evidence_id(source_type: str, source_record_id: str, scope_id: str) -> str:
    digest = hashlib.sha256(
        f"{source_type}:{source_record_id}:{scope_id}".encode("utf-8")
    ).hexdigest()[:12]
    return f"evd_{digest}"


def _parse_dt(value: datetime | str | None) -> datetime:
    if value is None:
        return utc_now()
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _cosine_distance(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 1.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 1.0
    return 1.0 - (dot / (na * nb))


def _lexical_score(query: str, text: str) -> float:
    q_tokens = set(TOKEN_RE.findall(query.lower()))
    if not q_tokens:
        return 0.0
    t_tokens = set(TOKEN_RE.findall(text.lower()))
    return len(q_tokens & t_tokens) / len(q_tokens)


class RetrievalService:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        *,
        pack_revision: str = PINNED_PACK_REVISION,
        ch_client: Any | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.pack_revision = pack_revision
        self._ch_client = ch_client
        _ensure_sqlite_pack_cache(db)

    def _get_ch_client(self) -> Any | None:
        if self._ch_client is not None:
            return self._ch_client
        if not self.settings.clickhouse_host:
            return None
        try:
            self._ch_client = clickhouse_connect.get_client(
                host=self.settings.clickhouse_host,
                port=self.settings.clickhouse_port,
                username=self.settings.clickhouse_user,
                password=self.settings.clickhouse_password,
                database=self.settings.clickhouse_database,
                secure=True,
                connect_timeout=4,
                send_receive_timeout=6,
            )
            return self._ch_client
        except Exception:
            return None

    def _embed_query(self, query: str) -> list[float] | None:
        if not self.settings.google_api_key:
            return None
        try:
            from google import genai

            client = genai.Client(api_key=self.settings.google_api_key)
            resp = client.models.embed_content(
                model=self.settings.gemini_embedding_model,
                contents=query,
            )
            if resp.embeddings and resp.embeddings[0].values:
                return [float(v) for v in resp.embeddings[0].values]
        except Exception:
            return None
        return None

    def lookup_facts(
        self,
        *,
        org_id: str,
        reservation_id: str,
        unit_id: str,
        as_of: datetime | str | None = None,
        topics: list[str] | None = None,
        case_id: str | None = None,
    ) -> list[Evidence]:
        as_of_dt = _parse_dt(as_of)
        as_of_iso = to_rfc3339(as_of_dt) or ""
        wanted = set(topics or ["reservation", "equipment", "repairs", "prior_messages"])
        results: list[Evidence] = []

        client = self._get_ch_client()
        if client is not None:
            try:
                results.extend(
                    self._lookup_facts_clickhouse(
                        client,
                        org_id=org_id,
                        reservation_id=reservation_id,
                        unit_id=unit_id,
                        as_of_dt=as_of_dt,
                        wanted=wanted,
                    )
                )
            except Exception:
                results = self._lookup_facts_sqlite(
                    org_id=org_id,
                    reservation_id=reservation_id,
                    unit_id=unit_id,
                    as_of_iso=as_of_iso,
                    wanted=wanted,
                )
        else:
            results = self._lookup_facts_sqlite(
                org_id=org_id,
                reservation_id=reservation_id,
                unit_id=unit_id,
                as_of_iso=as_of_iso,
                wanted=wanted,
            )

        if case_id:
            results.extend(self._load_live_case_evidence(org_id, case_id))

        dedup: dict[str, Evidence] = {}
        for item in results:
            dedup[item.evidence_id] = item
        ordered = sorted(
            dedup.values(),
            key=lambda e: (
                0 if e.source_type in ("equipment", "repair", "isp_outage_bulletin", "technician_finding", "fix_confirmed") else 1,
                e.effective_at,
            ),
            reverse=False,
        )
        return ordered

    def search_knowledge(
        self,
        *,
        org_id: str,
        reservation_id: str,
        unit_id: str,
        query: str,
        as_of: datetime | str | None = None,
        limit: int = 5,
    ) -> list[Evidence]:
        as_of_dt = _parse_dt(as_of)
        as_of_iso = to_rfc3339(as_of_dt) or ""
        clamped = max(1, min(limit, 5))
        scope_ids = self._resolve_scope_ids(org_id, reservation_id, unit_id)
        query_vec = self._embed_query(query)

        client = self._get_ch_client()
        if client is not None:
            try:
                rows = self._search_knowledge_clickhouse(
                    client,
                    org_id=org_id,
                    scope_ids=scope_ids,
                    as_of_dt=as_of_dt,
                    query=query,
                    query_vec=query_vec,
                    limit=clamped,
                )
                if rows:
                    return rows
            except Exception:
                pass

        return self._search_knowledge_sqlite(
            org_id=org_id,
            scope_ids=scope_ids,
            as_of_iso=as_of_iso,
            query=query,
            query_vec=query_vec,
            limit=clamped,
        )

    def _resolve_scope_ids(self, org_id: str, reservation_id: str, unit_id: str) -> list[str]:
        scope_ids = [unit_id]
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT building_id, property_id
                FROM reservations
                WHERE org_id = ? AND reservation_id = ?
                """,
                (org_id, reservation_id),
            ).fetchone()
            if row:
                for col in ("building_id", "property_id"):
                    if row[col] and row[col] not in scope_ids:
                        scope_ids.append(row[col])
            unit_cache = conn.execute(
                """
                SELECT payload_json FROM pack_facts_cache
                WHERE org_id = ? AND reservation_id = ? AND record_type = 'reservation'
                LIMIT 1
                """,
                (org_id, reservation_id),
            ).fetchone()
            if unit_cache:
                payload = json.loads(unit_cache["payload_json"])
                for key in ("buildingId", "propertyId", "cityId"):
                    val = payload.get(key)
                    if val and val not in scope_ids:
                        scope_ids.append(val)
        return scope_ids

    def _lookup_facts_clickhouse(
        self,
        client: Any,
        *,
        org_id: str,
        reservation_id: str,
        unit_id: str,
        as_of_dt: datetime,
        wanted: set[str],
    ) -> list[Evidence]:
        params = {
            "org_id": org_id,
            "rev": self.pack_revision,
            "reservation_id": reservation_id,
            "unit_id": unit_id,
            "as_of": as_of_dt,
        }
        items: list[Evidence] = []

        if "reservation" in wanted:
            res = client.query(
                """
                SELECT source_record_id, listing_name, arrival_date, departure_date,
                       lifecycle_state, effective_at
                FROM arbio_reservations FINAL
                WHERE org_id = %(org_id)s AND pack_revision = %(rev)s
                  AND source_record_id = %(reservation_id)s AND effective_at <= %(as_of)s
                LIMIT 1
                """,
                parameters=params,
            )
            for row in res.result_rows:
                rid, listing, arr, dep, state, eff = row
                items.append(
                    Evidence(
                        evidence_id=_stable_evidence_id("reservation", rid, rid),
                        source_type="reservation",
                        source_record_id=rid,
                        scope="reservation",
                        scope_id=rid,
                        effective_at=to_rfc3339(eff) or "",
                        excerpt=f"Reservation {rid} at {listing} ({arr} to {dep}, state={state}).",
                        visibility="staff",
                    )
                )

        if "equipment" in wanted:
            res = client.query(
                """
                SELECT source_record_id, name, brand, model, location, status, notes, effective_at
                FROM arbio_equipment FINAL
                WHERE org_id = %(org_id)s AND pack_revision = %(rev)s
                  AND unit_id = %(unit_id)s AND effective_at <= %(as_of)s
                ORDER BY effective_at DESC
                """,
                parameters=params,
            )
            for row in res.result_rows:
                eid, name, brand, model, loc, status, notes, eff = row
                excerpt = f"{name}: {brand} {model} ({loc}), status={status}. {notes}".strip()
                items.append(
                    Evidence(
                        evidence_id=_stable_evidence_id("equipment", eid, unit_id),
                        source_type="equipment",
                        source_record_id=eid,
                        scope="unit",
                        scope_id=unit_id,
                        effective_at=to_rfc3339(eff) or "",
                        excerpt=redact_text(excerpt),
                        visibility="staff",
                    )
                )

        if "repairs" in wanted:
            res = client.query(
                """
                SELECT source_record_id, department, name, status, assignees, notes, effective_at
                FROM arbio_repairs FINAL
                WHERE org_id = %(org_id)s AND pack_revision = %(rev)s
                  AND unit_id = %(unit_id)s AND department = 'maintenance' AND effective_at <= %(as_of)s
                ORDER BY effective_at DESC
                LIMIT 20
                """,
                parameters=params,
            )
            for row in res.result_rows:
                rid, dept, name, status, assignees, notes, eff = row
                excerpt = (
                    f"Repair {rid} ({dept}, {status}): {name}. "
                    f"Assignees: {assignees}. Notes: {notes}"
                ).strip()
                items.append(
                    Evidence(
                        evidence_id=_stable_evidence_id("repair", rid, unit_id),
                        source_type="repair",
                        source_record_id=rid,
                        scope="unit",
                        scope_id=unit_id,
                        effective_at=to_rfc3339(eff) or "",
                        excerpt=redact_text(excerpt),
                        visibility="staff",
                    )
                )

        if "prior_messages" in wanted:
            res = client.query(
                """
                SELECT source_record_id, direction, sent_by, body, effective_at
                FROM arbio_messages FINAL
                WHERE org_id = %(org_id)s AND pack_revision = %(rev)s
                  AND reservation_id = %(reservation_id)s AND effective_at <= %(as_of)s
                ORDER BY effective_at DESC
                LIMIT 15
                """,
                parameters=params,
            )
            for row in res.result_rows:
                mid, direction, sent_by, body, eff = row
                items.append(
                    Evidence(
                        evidence_id=_stable_evidence_id("prior_message", mid, reservation_id),
                        source_type="prior_message",
                        source_record_id=mid,
                        scope="reservation",
                        scope_id=reservation_id,
                        effective_at=to_rfc3339(eff) or "",
                        excerpt=redact_text(f"[{direction} / {sent_by}] {body}"),
                        visibility="staff",
                    )
                )

        return items

    def _lookup_facts_sqlite(
        self,
        *,
        org_id: str,
        reservation_id: str,
        unit_id: str,
        as_of_iso: str,
        wanted: set[str],
    ) -> list[Evidence]:
        items: list[Evidence] = []
        with self.db.read() as conn:
            if "reservation" in wanted:
                rows = conn.execute(
                    """
                    SELECT source_record_id, scope, scope_id, effective_at, excerpt
                    FROM pack_facts_cache
                    WHERE org_id = ? AND record_type = 'reservation'
                      AND reservation_id = ? AND effective_at <= ?
                    """,
                    (org_id, reservation_id, as_of_iso),
                ).fetchall()
                items.extend(self._rows_to_evidence("reservation", rows))

            if "equipment" in wanted:
                rows = conn.execute(
                    """
                    SELECT source_record_id, scope, scope_id, effective_at, excerpt
                    FROM pack_facts_cache
                    WHERE org_id = ? AND record_type = 'equipment'
                      AND unit_id = ? AND effective_at <= ?
                    ORDER BY effective_at DESC
                    """,
                    (org_id, unit_id, as_of_iso),
                ).fetchall()
                items.extend(self._rows_to_evidence("equipment", rows))

            if "repairs" in wanted:
                rows = conn.execute(
                    """
                    SELECT source_record_id, scope, scope_id, effective_at, excerpt, payload_json
                    FROM pack_facts_cache
                    WHERE org_id = ? AND record_type = 'repair'
                      AND unit_id = ? AND effective_at <= ?
                    ORDER BY effective_at DESC
                    """,
                    (org_id, unit_id, as_of_iso),
                ).fetchall()
                maint_rows = [
                    r for r in rows if json.loads(r["payload_json"]).get("department") == "maintenance"
                ]
                items.extend(self._rows_to_evidence("repair", maint_rows))

            if "prior_messages" in wanted:
                rows = conn.execute(
                    """
                    SELECT source_record_id, scope, scope_id, effective_at, excerpt
                    FROM pack_facts_cache
                    WHERE org_id = ? AND record_type = 'prior_message'
                      AND reservation_id = ? AND effective_at <= ?
                    ORDER BY effective_at DESC
                    LIMIT 15
                    """,
                    (org_id, reservation_id, as_of_iso),
                ).fetchall()
                items.extend(self._rows_to_evidence("prior_message", rows))
        return items

    def _search_knowledge_clickhouse(
        self,
        client: Any,
        *,
        org_id: str,
        scope_ids: list[str],
        as_of_dt: datetime,
        query: str,
        query_vec: list[float] | None,
        limit: int,
    ) -> list[Evidence]:
        if query_vec:
            res = client.query(
                """
                SELECT source_record_id, scope, scope_id, effective_at, text
                FROM knowledge_chunks FINAL
                WHERE org_id = %(org_id)s AND pack_revision = %(rev)s
                  AND scope_id IN %(scope_ids)s
                  AND effective_at <= %(as_of)s
                  AND embedding_model = %(emb_model)s
                  AND length(embedding) = %(emb_dim)s
                ORDER BY cosineDistance(embedding, %(qvec)s) ASC
                LIMIT %(lim)s
                """,
                parameters={
                    "org_id": org_id,
                    "rev": self.pack_revision,
                    "scope_ids": tuple(scope_ids),
                    "as_of": as_of_dt,
                    "emb_model": self.settings.gemini_embedding_model,
                    "emb_dim": len(query_vec),
                    "qvec": query_vec,
                    "lim": limit,
                },
            )
            if res.result_rows:
                return [
                    Evidence(
                        evidence_id=_stable_evidence_id("knowledge", r[0], r[2]),
                        source_type="knowledge",
                        source_record_id=r[0],
                        scope=r[1],
                        scope_id=r[2],
                        effective_at=to_rfc3339(r[3]) or "",
                        excerpt=redact_text(r[4][:600]),
                        visibility="staff",
                    )
                    for r in res.result_rows
                ]

        res = client.query(
            """
            SELECT source_record_id, scope, scope_id, effective_at, text
            FROM knowledge_chunks FINAL
            WHERE org_id = %(org_id)s AND pack_revision = %(rev)s
              AND scope_id IN %(scope_ids)s
              AND effective_at <= %(as_of)s
            LIMIT 50
            """,
            parameters={
                "org_id": org_id,
                "rev": self.pack_revision,
                "scope_ids": tuple(scope_ids),
                "as_of": as_of_dt,
            },
        )
        scored = sorted(
            res.result_rows,
            key=lambda r: _lexical_score(query, r[4]),
            reverse=True,
        )[:limit]
        return [
            Evidence(
                evidence_id=_stable_evidence_id("knowledge", r[0], r[2]),
                source_type="knowledge",
                source_record_id=r[0],
                scope=r[1],
                scope_id=r[2],
                effective_at=to_rfc3339(r[3]) or "",
                excerpt=redact_text(r[4][:600]),
                visibility="staff",
            )
            for r in scored
        ]

    def _search_knowledge_sqlite(
        self,
        *,
        org_id: str,
        scope_ids: list[str],
        as_of_iso: str,
        query: str,
        query_vec: list[float] | None,
        limit: int,
    ) -> list[Evidence]:
        placeholders = ",".join("?" for _ in scope_ids)
        with self.db.read() as conn:
            rows = conn.execute(
                f"""
                SELECT source_record_id, scope, scope_id, effective_at, text, embedding_model, embedding_json
                FROM pack_knowledge_cache
                WHERE org_id = ? AND scope_id IN ({placeholders}) AND effective_at <= ?
                """,
                [org_id, *scope_ids, as_of_iso],
            ).fetchall()

        ranked: list[tuple[float, Any]] = []
        for row in rows:
            emb = json.loads(row["embedding_json"])
            if (
                query_vec
                and emb
                and row["embedding_model"] == self.settings.gemini_embedding_model
                and len(emb) == len(query_vec)
            ):
                score = 1.0 - _cosine_distance(query_vec, emb)
            else:
                score = _lexical_score(query, row["text"])
            ranked.append((score, row))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [
            Evidence(
                evidence_id=_stable_evidence_id("knowledge", row["source_record_id"], row["scope_id"]),
                source_type="knowledge",
                source_record_id=row["source_record_id"],
                scope=row["scope"],
                scope_id=row["scope_id"],
                effective_at=row["effective_at"],
                excerpt=redact_text(row["text"][:600]),
                visibility="staff",
            )
            for _, row in ranked[:limit]
        ]

    def _load_live_case_evidence(self, org_id: str, case_id: str) -> list[Evidence]:
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT evidence_id, source_type, source_record_id, scope, scope_id,
                       effective_at, excerpt, visibility
                FROM evidence
                WHERE org_id = ? AND case_id = ?
                ORDER BY effective_at DESC
                """,
                (org_id, case_id),
            ).fetchall()
        return [
            Evidence(
                evidence_id=r["evidence_id"],
                source_type=r["source_type"],
                source_record_id=r["source_record_id"],
                scope=r["scope"],
                scope_id=r["scope_id"],
                effective_at=r["effective_at"],
                excerpt=r["excerpt"],
                visibility=r["visibility"],
            )
            for r in rows
        ]

    @staticmethod
    def _rows_to_evidence(source_type: str, rows: list[Any]) -> list[Evidence]:
        return [
            Evidence(
                evidence_id=_stable_evidence_id(source_type, r["source_record_id"], r["scope_id"]),
                source_type=source_type,
                source_record_id=r["source_record_id"],
                scope=r["scope"],
                scope_id=r["scope_id"],
                effective_at=r["effective_at"],
                excerpt=redact_text(r["excerpt"]),
                visibility="staff",
            )
            for r in rows
        ]
