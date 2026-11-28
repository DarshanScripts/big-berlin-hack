from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.contracts import to_rfc3339, utc_now
from app.errors import conflict

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS organizations (
    org_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reservations (
    reservation_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    building_id TEXT NOT NULL,
    property_id TEXT NOT NULL,
    guest_name TEXT NOT NULL,
    listing_name TEXT NOT NULL,
    arrival_date TEXT NOT NULL,
    departure_date TEXT NOT NULL,
    lifecycle_state TEXT NOT NULL,
    FOREIGN KEY (org_id) REFERENCES organizations(org_id)
);

CREATE TABLE IF NOT EXISTS contacts (
    contact_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    role TEXT NOT NULL,
    team TEXT,
    reservation_id TEXT,
    unit_id TEXT,
    display_name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    verified INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS enrollment_tokens (
    token_hash TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    role TEXT NOT NULL,
    reservation_id TEXT,
    staff_id TEXT,
    team TEXT,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    session_hash TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    role TEXT NOT NULL,
    reservation_id TEXT,
    staff_id TEXT,
    team TEXT,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS phone_codes (
    code_hash TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    reservation_id TEXT NOT NULL,
    case_id TEXT,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    reservation_id TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    building_id TEXT NOT NULL,
    property_id TEXT NOT NULL,
    playbook_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reply_owner TEXT NOT NULL,
    owner_team TEXT NOT NULL,
    next_update_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    fix_evidence_id TEXT,
    closing_communication_id TEXT,
    reopened_count INTEGER NOT NULL DEFAULT 0,
    had_handoff INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cases_org_status ON cases(org_id, status, next_update_at);
CREATE INDEX IF NOT EXISTS idx_cases_reservation ON cases(org_id, reservation_id);

CREATE TABLE IF NOT EXISTS work_items (
    work_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    owner_team TEXT NOT NULL,
    status TEXT NOT NULL,
    due_at TEXT NOT NULL,
    eligible_for_automation INTEGER NOT NULL DEFAULT 0,
    human_interventions INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_work_incident_scope
    ON work_items(org_id, incident_id, scope, scope_id, status);

CREATE TABLE IF NOT EXISTS case_work_links (
    case_id TEXT NOT NULL,
    work_id TEXT NOT NULL,
    blocking INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (case_id, work_id),
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE,
    FOREIGN KEY (work_id) REFERENCES work_items(work_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS case_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    case_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    source_key TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    visibility TEXT NOT NULL,
    kind TEXT NOT NULL,
    data_json TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_case_events_case_seq ON case_events(case_id, seq);

CREATE TABLE IF NOT EXISTS sse_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    case_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sse_events_case_seq ON sse_events(case_id, seq);

CREATE TABLE IF NOT EXISTS evidence (
    evidence_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    case_id TEXT,
    source_type TEXT NOT NULL,
    source_record_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    visibility TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_evidence_case ON evidence(org_id, case_id);

CREATE TABLE IF NOT EXISTS communications (
    communication_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    direction TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    status TEXT NOT NULL,
    provider_id TEXT,
    update_conveyed INTEGER NOT NULL DEFAULT 0,
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_comms_case ON communications(case_id, created_at);
CREATE INDEX IF NOT EXISTS idx_comms_provider ON communications(provider_id);

CREATE TABLE IF NOT EXISTS calls (
    call_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    case_id TEXT,
    verified_reservation_id TEXT,
    assigned_team TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    mode TEXT NOT NULL,
    staff_id TEXT,
    external_leg_uuid TEXT,
    staff_leg_uuid TEXT,
    leg_token_external TEXT UNIQUE,
    leg_token_staff TEXT UNIQUE,
    consent_json TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    terminal_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_calls_org_mode ON calls(org_id, mode, updated_at);
CREATE INDEX IF NOT EXISTS idx_calls_external_leg ON calls(external_leg_uuid);
CREATE INDEX IF NOT EXISTS idx_calls_staff_leg ON calls(staff_leg_uuid);

CREATE TABLE IF NOT EXISTS media_tokens (
    token_hash TEXT PRIMARY KEY,
    call_id TEXT NOT NULL,
    leg_role TEXT NOT NULL,
    leg_uuid TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (call_id) REFERENCES calls(call_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS transcript_segments (
    segment_id TEXT PRIMARY KEY,
    call_id TEXT NOT NULL,
    case_id TEXT,
    org_id TEXT NOT NULL,
    speaker TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    occurred_at TEXT NOT NULL,
    text TEXT NOT NULL,
    is_final INTEGER NOT NULL DEFAULT 1,
    retention_until TEXT NOT NULL,
    FOREIGN KEY (call_id) REFERENCES calls(call_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_transcript_call_seq ON transcript_segments(call_id, sequence);

CREATE TABLE IF NOT EXISTS suggestions (
    suggestion_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    based_on_segment_id TEXT,
    summary TEXT NOT NULL,
    suggested_reply TEXT NOT NULL,
    next_action TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_suggestions_case ON suggestions(case_id, created_at DESC);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    scope_key TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (scope_key, request_id)
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    case_id TEXT,
    kind TEXT NOT NULL,
    dedup_key TEXT UNIQUE,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,
    run_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    last_error TEXT,
    locked_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_due ON jobs(status, run_at);

CREATE TABLE IF NOT EXISTS webhook_events (
    provider TEXT NOT NULL,
    provider_event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    processed_at TEXT NOT NULL,
    PRIMARY KEY (provider, provider_event_id)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    audit_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    case_id TEXT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    policy_decision TEXT NOT NULL,
    destination_ref TEXT,
    provider_result TEXT,
    override_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS unmatched_emails (
    email_id TEXT PRIMARY KEY,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body_redacted TEXT NOT NULL,
    received_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_review'
);
"""


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def fingerprint_payload(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def init_schema(self) -> None:
        with self._write_lock:
            conn = self.connect()
            try:
                conn.executescript(SCHEMA_SQL)
            finally:
                conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def check_idempotency(
        self,
        conn: sqlite3.Connection,
        scope_key: str,
        request_id: str,
        request_hash: str,
    ) -> tuple[int, dict[str, Any]] | None:
        row = conn.execute(
            """
            SELECT request_hash, status_code, response_json
            FROM idempotency_keys
            WHERE scope_key = ? AND request_id = ?
            """,
            (scope_key, request_id),
        ).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise conflict(
                "Idempotency key reused with a different request payload",
                code="IDEMPOTENCY_CONFLICT",
            )
        return int(row["status_code"]), json.loads(row["response_json"])

    def save_idempotency(
        self,
        conn: sqlite3.Connection,
        scope_key: str,
        request_id: str,
        request_hash: str,
        status_code: int,
        response_payload: dict[str, Any],
    ) -> None:
        conn.execute(
            """
            INSERT INTO idempotency_keys(
                scope_key, request_id, request_hash, status_code, response_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                scope_key,
                request_id,
                request_hash,
                status_code,
                json.dumps(response_payload),
                to_rfc3339(utc_now()),
            ),
        )

    def enqueue_job(
        self,
        conn: sqlite3.Connection,
        *,
        org_id: str,
        case_id: str | None,
        kind: str,
        payload: dict[str, Any],
        run_at: datetime | str | None = None,
        dedup_key: str | None = None,
        replace_due_time: bool = False,
    ) -> str:
        now_iso = to_rfc3339(utc_now())
        run_at_iso = to_rfc3339(run_at) or now_iso
        if dedup_key:
            existing = conn.execute(
                "SELECT job_id, status FROM jobs WHERE dedup_key = ?",
                (dedup_key,),
            ).fetchone()
            if existing is not None:
                if replace_due_time and existing["status"] in ("pending", "retry"):
                    conn.execute(
                        """
                        UPDATE jobs
                        SET run_at = ?, payload_json = ?, updated_at = ?
                        WHERE job_id = ?
                        """,
                        (run_at_iso, json.dumps(payload), now_iso, existing["job_id"]),
                    )
                return str(existing["job_id"])
        job_id = new_id("job")
        conn.execute(
            """
            INSERT INTO jobs(
                job_id, org_id, case_id, kind, dedup_key, payload_json,
                status, run_at, attempts, max_attempts, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, 0, 5, ?, ?)
            """,
            (
                job_id,
                org_id,
                case_id,
                kind,
                dedup_key,
                json.dumps(payload),
                run_at_iso,
                now_iso,
                now_iso,
            ),
        )
        return job_id

    def append_audit(
        self,
        conn: sqlite3.Connection,
        *,
        org_id: str,
        case_id: str | None,
        actor: str,
        action: str,
        policy_decision: str,
        destination_ref: str | None = None,
        provider_result: str | None = None,
        override_by: str | None = None,
    ) -> str:
        audit_id = new_id("aud")
        conn.execute(
            """
            INSERT INTO audit_logs(
                audit_id, org_id, case_id, actor, action, policy_decision,
                destination_ref, provider_result, override_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                org_id,
                case_id,
                actor,
                action,
                policy_decision,
                destination_ref,
                provider_result,
                override_by,
                to_rfc3339(utc_now()),
            ),
        )
        return audit_id

    def recover_after_restart(self) -> dict[str, int]:
        now_iso = to_rfc3339(utc_now())
        followup_iso = to_rfc3339(utc_now() + timedelta(minutes=5))
        with self.transaction() as conn:
            stuck = conn.execute(
                """
                UPDATE jobs
                SET status = 'pending', locked_at = NULL, updated_at = ?
                WHERE status = 'running'
                """,
                (now_iso,),
            ).rowcount

            active_calls = conn.execute(
                """
                SELECT call_id, org_id, case_id, assigned_team
                FROM calls
                WHERE mode NOT IN ('ended')
                """
            ).fetchall()
            recovered_calls = 0
            for row in active_calls:
                recovered_calls += 1
                conn.execute(
                    """
                    UPDATE calls
                    SET mode = 'ended', terminal_reason = 'server_restart',
                        version = version + 1, updated_at = ?
                    WHERE call_id = ?
                    """,
                    (now_iso, row["call_id"]),
                )
                self.enqueue_job(
                    conn,
                    org_id=row["org_id"],
                    case_id=row["case_id"],
                    kind="reconcile_interrupted_call",
                    payload={
                        "callId": row["call_id"],
                        "caseId": row["case_id"],
                        "assignedTeam": row["assigned_team"],
                    },
                    run_at=followup_iso,
                    dedup_key=f"restart_call:{row['call_id']}",
                )
        return {"requeuedJobs": stuck, "recoveredCalls": recovered_calls}
