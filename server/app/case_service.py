from __future__ import annotations

import base64
import json
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from app.config import Settings
from app.contracts import (
    AcceptCallRequest,
    AcceptCallResponse,
    AttemptSummary,
    AutomationMetrics,
    CallRecord,
    Communication,
    CreateGuestCaseRequest,
    Evidence,
    GuestCase,
    GuestMessage,
    GuestTurnRequest,
    GuestTurnResponse,
    LegConsent,
    OpsCallListResponse,
    OpsCallOffer,
    OpsCase,
    OpsCaseListResponse,
    OpsCaseSummary,
    PauseAssistRequest,
    PauseAssistResponse,
    PhoneCodeRequest,
    PhoneCodeResponse,
    SessionIdentity,
    StaffActionRequest,
    StaffActionResponse,
    Suggestion,
    WorkItem,
    to_rfc3339,
    utc_now,
)
from app.db import Database, fingerprint_payload, hash_secret, new_id
from app.errors import conflict, forbidden, not_found, throttled, unprocessable
from app.events import EventBroker

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+?\d[\d\s\-()]{7,}\d")
CODE_RE = re.compile(r"\b\d{6}\b")


def redact_text(text: str) -> str:
    masked = EMAIL_RE.sub("[redacted-email]", text)
    masked = PHONE_RE.sub("[redacted-phone]", masked)
    masked = CODE_RE.sub("[redacted-code]", masked)
    return masked


def detect_playbook(issue_type: str, text: str) -> str:
    combined = f"{issue_type} {text}".lower()
    if any(k in combined for k in ("wifi", "wi-fi", "internet", "router", "fritz", "network", "connectivity")):
        return "S09"
    if any(k in combined for k in ("heat", "boiler", "f.28", "radiator", "hot water", "cold")):
        return "S01"
    return "GENERAL"


def default_owner_team(playbook_id: str) -> str:
    return "Guest Communication"


def _encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(str(offset).encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        val = int(base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8"))
        return max(0, val)
    except Exception:
        raise unprocessable("Invalid pagination cursor")


class CaseService:
    def __init__(
        self,
        db: Database,
        broker: EventBroker,
        settings: Settings,
        lookup_handler: Callable[[str, str, str, str], Awaitable[Suggestion]] | None = None,
        staff_dial_handler: Callable[[str, str, str], Awaitable[None]] | None = None,
        pause_assist_handler: Callable[[str], None] | None = None,
    ) -> None:
        self.db = db
        self.broker = broker
        self.settings = settings
        self.lookup_handler = lookup_handler
        self.staff_dial_handler = staff_dial_handler
        self.pause_assist_handler = pause_assist_handler

    def seed_org_reservation(
        self,
        *,
        org_id: str,
        org_name: str,
        reservation_id: str,
        unit_id: str,
        building_id: str,
        property_id: str,
        guest_name: str,
        listing_name: str,
        arrival_date: str,
        departure_date: str,
        lifecycle_state: str = "during_stay",
    ) -> None:
        now_iso = to_rfc3339(utc_now()) or ""
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO organizations(org_id, name, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(org_id) DO NOTHING
                """,
                (org_id, org_name, now_iso),
            )
            conn.execute(
                """
                INSERT INTO reservations(
                    reservation_id, org_id, unit_id, building_id, property_id,
                    guest_name, listing_name, arrival_date, departure_date, lifecycle_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(reservation_id) DO UPDATE SET
                    unit_id = excluded.unit_id,
                    building_id = excluded.building_id,
                    property_id = excluded.property_id,
                    guest_name = excluded.guest_name,
                    listing_name = excluded.listing_name,
                    lifecycle_state = excluded.lifecycle_state
                """,
                (
                    reservation_id,
                    org_id,
                    unit_id,
                    building_id,
                    property_id,
                    guest_name,
                    listing_name,
                    arrival_date,
                    departure_date,
                    lifecycle_state,
                ),
            )

    def upsert_contact(
        self,
        *,
        contact_id: str,
        org_id: str,
        role: str,
        display_name: str,
        email: str | None = None,
        phone: str | None = None,
        team: str | None = None,
        reservation_id: str | None = None,
        unit_id: str | None = None,
        verified: bool = True,
    ) -> None:
        now_iso = to_rfc3339(utc_now()) or ""
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO contacts(
                    contact_id, org_id, role, team, reservation_id, unit_id,
                    display_name, email, phone, verified, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(contact_id) DO UPDATE SET
                    role = excluded.role,
                    team = excluded.team,
                    reservation_id = excluded.reservation_id,
                    unit_id = excluded.unit_id,
                    display_name = excluded.display_name,
                    email = excluded.email,
                    phone = excluded.phone,
                    verified = excluded.verified,
                    active = 1
                """,
                (
                    contact_id,
                    org_id,
                    role,
                    team,
                    reservation_id,
                    unit_id,
                    display_name,
                    email,
                    phone,
                    1 if verified else 0,
                    now_iso,
                ),
            )

    def create_guest_case(
        self, identity: SessionIdentity, req: CreateGuestCaseRequest
    ) -> tuple[int, GuestCase]:
        assert identity.reservation_id is not None
        scope_key = f"guest_create:{identity.org_id}:{identity.reservation_id}"
        req_hash = fingerprint_payload({"issueType": req.issue_type, "text": req.text})
        published: list[tuple[str, str | None, Any]] = []

        with self.db.transaction() as conn:
            replayed = self.db.check_idempotency(conn, scope_key, req.request_id, req_hash)
            if replayed is not None:
                code, body = replayed
                return code, GuestCase.model_validate(body)

            res_row = conn.execute(
                """
                SELECT unit_id, building_id, property_id
                FROM reservations
                WHERE org_id = ? AND reservation_id = ?
                """,
                (identity.org_id, identity.reservation_id),
            ).fetchone()
            if res_row is None:
                raise not_found("Reservation not found")

            now = utc_now()
            now_iso = to_rfc3339(now) or ""
            next_update = to_rfc3339(now + timedelta(minutes=30)) or now_iso
            playbook_id = detect_playbook(req.issue_type, req.text)
            owner_team = default_owner_team(playbook_id)
            case_id = new_id("cas")
            event_id = new_id("evt")

            conn.execute(
                """
                INSERT INTO cases(
                    case_id, org_id, reservation_id, unit_id, building_id, property_id,
                    playbook_id, status, reply_owner, owner_team, next_update_at, version,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', 'assistant', ?, ?, 1, ?, ?)
                """,
                (
                    case_id,
                    identity.org_id,
                    identity.reservation_id,
                    res_row["unit_id"],
                    res_row["building_id"],
                    res_row["property_id"],
                    playbook_id,
                    owner_team,
                    next_update,
                    now_iso,
                    now_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO case_events(
                    event_id, case_id, org_id, source_key, occurred_at, actor,
                    visibility, kind, data_json, evidence_ids_json
                ) VALUES (?, ?, ?, ?, ?, 'guest', 'guest', 'guest_message', ?, '[]')
                """,
                (
                    event_id,
                    case_id,
                    identity.org_id,
                    f"web:{req.request_id}",
                    now_iso,
                    json.dumps({"text": req.text, "issueType": req.issue_type, "channel": "web"}),
                ),
            )
            stream_id, env = self.broker.record_sse_event(
                conn,
                org_id=identity.org_id,
                case_id=case_id,
                event_type="case.updated",
                data={
                    "status": "open",
                    "version": 1,
                    "ownerTeam": owner_team,
                    "replyOwner": "assistant",
                    "nextUpdateAt": next_update,
                },
                occurred_at=now_iso,
            )
            published.append((case_id, stream_id, env))

            self.db.enqueue_job(
                conn,
                org_id=identity.org_id,
                case_id=case_id,
                kind="run_playbook",
                payload={"caseId": case_id, "triggerEventId": event_id, "channel": "web"},
                dedup_key=f"playbook:{case_id}:{event_id}",
            )

            guest_case = self._load_guest_case(conn, identity.org_id, case_id)
            self.db.save_idempotency(
                conn,
                scope_key,
                req.request_id,
                req_hash,
                201,
                guest_case.model_dump(by_alias=True),
            )

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)
        return 201, guest_case

    def get_guest_case(self, identity: SessionIdentity, case_id: str) -> GuestCase:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT reservation_id FROM cases WHERE org_id = ? AND case_id = ?",
                (identity.org_id, case_id),
            ).fetchone()
            if row is None or row["reservation_id"] != identity.reservation_id:
                raise not_found("Case not found")
            return self._load_guest_case(conn, identity.org_id, case_id)

    def append_guest_turn(
        self, identity: SessionIdentity, case_id: str, req: GuestTurnRequest
    ) -> tuple[int, GuestTurnResponse]:
        scope_key = f"guest_turn:{identity.org_id}:{case_id}"
        req_hash = fingerprint_payload({"text": req.text})
        published: list[tuple[str, str | None, Any]] = []

        with self.db.transaction() as conn:
            case_row = conn.execute(
                """
                SELECT case_id, reservation_id, status, reply_owner, owner_team, version, next_update_at
                FROM cases
                WHERE org_id = ? AND case_id = ?
                """,
                (identity.org_id, case_id),
            ).fetchone()
            if case_row is None or case_row["reservation_id"] != identity.reservation_id:
                raise not_found("Case not found")

            replayed = self.db.check_idempotency(conn, scope_key, req.request_id, req_hash)
            if replayed is not None:
                code, body = replayed
                return code, GuestTurnResponse.model_validate(body)

            now_iso = to_rfc3339(utc_now()) or ""
            event_id = new_id("evt")
            new_version = int(case_row["version"]) + 1
            new_status = case_row["status"]
            reopened_inc = 0
            if new_status == "closed":
                new_status = "open"
                reopened_inc = 1

            conn.execute(
                """
                UPDATE cases
                SET status = ?, version = ?, reopened_count = reopened_count + ?, updated_at = ?
                WHERE case_id = ?
                """,
                (new_status, new_version, reopened_inc, now_iso, case_id),
            )
            conn.execute(
                """
                INSERT INTO case_events(
                    event_id, case_id, org_id, source_key, occurred_at, actor,
                    visibility, kind, data_json, evidence_ids_json
                ) VALUES (?, ?, ?, ?, ?, 'guest', 'guest', 'guest_message', ?, '[]')
                """,
                (
                    event_id,
                    case_id,
                    identity.org_id,
                    f"web:{req.request_id}",
                    now_iso,
                    json.dumps({"text": req.text, "channel": "web"}),
                ),
            )
            stream_id, env = self.broker.record_sse_event(
                conn,
                org_id=identity.org_id,
                case_id=case_id,
                event_type="case.updated",
                data={
                    "status": new_status,
                    "version": new_version,
                    "ownerTeam": case_row["owner_team"],
                    "replyOwner": case_row["reply_owner"],
                    "nextUpdateAt": case_row["next_update_at"],
                },
                occurred_at=now_iso,
            )
            published.append((case_id, stream_id, env))

            if case_row["reply_owner"] == "assistant":
                self.db.enqueue_job(
                    conn,
                    org_id=identity.org_id,
                    case_id=case_id,
                    kind="run_playbook",
                    payload={"caseId": case_id, "triggerEventId": event_id, "channel": "web"},
                    dedup_key=f"playbook:{case_id}:{event_id}",
                )

            response = GuestTurnResponse(event_id=event_id, case_id=case_id)
            self.db.save_idempotency(
                conn,
                scope_key,
                req.request_id,
                req_hash,
                202,
                response.model_dump(by_alias=True),
            )

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)
        return 202, response

    def issue_phone_code(
        self, identity: SessionIdentity, req: PhoneCodeRequest
    ) -> PhoneCodeResponse:
        assert identity.reservation_id is not None
        now = utc_now()
        now_iso = to_rfc3339(now) or ""
        expires_at = to_rfc3339(now + timedelta(minutes=15)) or ""
        raw_code = f"{secrets.randbelow(900000) + 100000:06d}"

        with self.db.transaction() as conn:
            if req.case_id is not None:
                row = conn.execute(
                    "SELECT reservation_id FROM cases WHERE org_id = ? AND case_id = ?",
                    (identity.org_id, req.case_id),
                ).fetchone()
                if row is None or row["reservation_id"] != identity.reservation_id:
                    raise not_found("Case not found")

            conn.execute(
                """
                INSERT INTO phone_codes(
                    code_hash, org_id, reservation_id, case_id, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    hash_secret(raw_code),
                    identity.org_id,
                    identity.reservation_id,
                    req.case_id,
                    expires_at,
                    now_iso,
                ),
            )
        return PhoneCodeResponse(
            code=raw_code,
            dial_number=self.settings.vonage_voice_number,
            expires_at=expires_at,
        )

    def consume_phone_code(self, raw_code: str) -> dict[str, Any] | None:
        now = utc_now()
        now_iso = to_rfc3339(now) or ""
        code_hash = hash_secret(raw_code.strip())
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT org_id, reservation_id, case_id, expires_at, consumed_at
                FROM phone_codes
                WHERE code_hash = ?
                """,
                (code_hash,),
            ).fetchone()
            if row is None or row["consumed_at"] is not None:
                return None
            expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            if expires <= now:
                return None
            updated = conn.execute(
                "UPDATE phone_codes SET consumed_at = ? WHERE code_hash = ? AND consumed_at IS NULL",
                (now_iso, code_hash),
            ).rowcount
            if updated != 1:
                return None
            return {
                "orgId": row["org_id"],
                "reservationId": row["reservation_id"],
                "caseId": row["case_id"],
            }

    def list_ops_cases(
        self,
        identity: SessionIdentity,
        *,
        status: str | None = None,
        owner_team: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> OpsCaseListResponse:
        offset = _decode_cursor(cursor)
        clamped_limit = max(1, min(limit, 100))
        now_iso = to_rfc3339(utc_now()) or ""
        where = ["org_id = ?"]
        params: list[Any] = [identity.org_id]
        if status:
            where.append("status = ?")
            params.append(status)
        if owner_team:
            where.append("owner_team = ?")
            params.append(owner_team)

        sql = f"""
            SELECT case_id, reservation_id, unit_id, playbook_id, status, reply_owner,
                   owner_team, next_update_at, version,
                   CASE WHEN status != 'closed' AND next_update_at <= ? THEN 1 ELSE 0 END AS is_overdue
            FROM cases
            WHERE {' AND '.join(where)}
            ORDER BY is_overdue DESC, next_update_at ASC, case_id ASC
            LIMIT ? OFFSET ?
        """
        with self.db.read() as conn:
            rows = conn.execute(sql, [now_iso, *params, clamped_limit + 1, offset]).fetchall()

        has_more = len(rows) > clamped_limit
        page = rows[:clamped_limit]
        items = [
            OpsCaseSummary(
                case_id=r["case_id"],
                reservation_id=r["reservation_id"],
                unit_id=r["unit_id"],
                playbook_id=r["playbook_id"],
                status=r["status"],
                reply_owner=r["reply_owner"],
                owner_team=r["owner_team"],
                next_update_at=r["next_update_at"],
                overdue=bool(r["is_overdue"]),
                version=int(r["version"]),
            )
            for r in page
        ]
        next_cursor = _encode_cursor(offset + clamped_limit) if has_more else None
        return OpsCaseListResponse(items=items, next_cursor=next_cursor)

    def list_ops_calls(
        self,
        identity: SessionIdentity,
        *,
        mode: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> OpsCallListResponse:
        offset = _decode_cursor(cursor)
        clamped_limit = max(1, min(limit, 100))
        where = ["org_id = ?"]
        params: list[Any] = [identity.org_id]
        if mode:
            where.append("mode = ?")
            params.append(mode)
        else:
            where.append("mode != 'ended'")

        sql = f"""
            SELECT call_id, case_id, version, mode, summary, evidence_ids_json
            FROM calls
            WHERE {' AND '.join(where)}
            ORDER BY CASE WHEN mode = 'handoff_pending' THEN 0 ELSE 1 END, updated_at DESC
            LIMIT ? OFFSET ?
        """
        with self.db.read() as conn:
            rows = conn.execute(sql, [*params, clamped_limit + 1, offset]).fetchall()

        has_more = len(rows) > clamped_limit
        page = rows[:clamped_limit]
        items = [
            OpsCallOffer(
                call_id=r["call_id"],
                case_id=r["case_id"],
                version=int(r["version"]),
                mode=r["mode"],
                summary=r["summary"]
                or (
                    "Unverified inbound caller requesting staff assistance."
                    if r["case_id"] is None
                    else "Verified guest call waiting for handoff."
                ),
                evidence_ids=json.loads(r["evidence_ids_json"]) if r["case_id"] else [],
            )
            for r in page
        ]
        next_cursor = _encode_cursor(offset + clamped_limit) if has_more else None
        return OpsCallListResponse(items=items, next_cursor=next_cursor)

    def get_ops_case(self, identity: SessionIdentity, case_id: str) -> OpsCase:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM cases WHERE org_id = ? AND case_id = ?",
                (identity.org_id, case_id),
            ).fetchone()
            if row is None:
                raise not_found("Case not found")
            return self._load_ops_case(conn, row)

    async def execute_staff_action(
        self, identity: SessionIdentity, case_id: str, req: StaffActionRequest
    ) -> tuple[int, StaffActionResponse]:
        assert identity.staff_id is not None
        scope_key = f"staff_action:{identity.org_id}:{case_id}"
        req_hash = fingerprint_payload(req.model_dump(by_alias=True, exclude={"request_id"}))
        published: list[tuple[str, str | None, Any]] = []
        lookup_question: tuple[str, str] | None = None

        with self.db.transaction() as conn:
            case_row = conn.execute(
                "SELECT * FROM cases WHERE org_id = ? AND case_id = ?",
                (identity.org_id, case_id),
            ).fetchone()
            if case_row is None:
                raise not_found("Case not found")

            replayed = self.db.check_idempotency(conn, scope_key, req.request_id, req_hash)
            if replayed is not None:
                code, body = replayed
                return code, StaffActionResponse.model_validate(body)

            current_version = int(case_row["version"])
            if req.expected_version != current_version:
                raise conflict(
                    f"Expected version {req.expected_version}, current version is {current_version}",
                    code="VERSION_CONFLICT",
                )

            now_iso = to_rfc3339(utc_now()) or ""
            new_version = current_version + 1
            event_id = new_id("evt")
            communication_id: str | None = None
            call_id: str | None = None
            actor = f"staff:{identity.staff_id}"

            if req.type == "take_over":
                conn.execute(
                    """
                    UPDATE cases
                    SET reply_owner = 'staff', version = ?, updated_at = ?
                    WHERE case_id = ?
                    """,
                    (new_version, now_iso, case_id),
                )
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'cancelled', updated_at = ?
                    WHERE case_id = ? AND kind = 'run_playbook' AND status IN ('pending', 'retry')
                    """,
                    (now_iso, case_id),
                )
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, ?, 'staff', 'staff_takeover', '{}', '[]')
                    """,
                    (event_id, case_id, identity.org_id, f"action:{req.request_id}", now_iso, actor),
                )
                self.db.append_audit(
                    conn,
                    org_id=identity.org_id,
                    case_id=case_id,
                    actor=actor,
                    action="take_over",
                    policy_decision="allowed",
                    override_by=identity.staff_id,
                )

            elif req.type == "send_update":
                contact_row = self._resolve_guest_contact(conn, identity.org_id, case_row["reservation_id"])
                contact_id = contact_row["contact_id"] if contact_row else f"guest:{case_row['reservation_id']}"
                communication_id = new_id("com")
                if req.data.channel == "web":
                    conn.execute(
                        """
                        INSERT INTO communications(
                            communication_id, org_id, case_id, channel, direction, contact_id,
                            purpose, status, provider_id, update_conveyed, content_json,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, 'web', 'outbound', ?, 'guest_update', 'delivered', NULL, 1, ?, ?, ?)
                        """,
                        (
                            communication_id,
                            identity.org_id,
                            case_id,
                            contact_id,
                            json.dumps({"text": req.data.text}),
                            now_iso,
                            now_iso,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO case_events(
                            event_id, case_id, org_id, source_key, occurred_at, actor,
                            visibility, kind, data_json, evidence_ids_json
                        ) VALUES (?, ?, ?, ?, ?, ?, 'guest', 'staff_message', ?, '[]')
                        """,
                        (
                            event_id,
                            case_id,
                            identity.org_id,
                            f"action:{req.request_id}",
                            now_iso,
                            actor,
                            json.dumps(
                                {
                                    "text": req.data.text,
                                    "channel": "web",
                                    "communicationId": communication_id,
                                }
                            ),
                        ),
                    )
                    conn.execute(
                        "UPDATE cases SET version = ?, updated_at = ? WHERE case_id = ?",
                        (new_version, now_iso, case_id),
                    )
                    self._maybe_close_case_locked(conn, case_id, communication_id, now_iso)
                else:
                    if contact_row is None or not contact_row["email"]:
                        raise unprocessable("Verified guest email contact not configured")
                    self._enforce_outbound_limit(conn, case_id, contact_id)
                    conn.execute(
                        """
                        INSERT INTO communications(
                            communication_id, org_id, case_id, channel, direction, contact_id,
                            purpose, status, provider_id, update_conveyed, content_json,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, 'email', 'outbound', ?, 'guest_update', 'queued', NULL, 0, ?, ?, ?)
                        """,
                        (
                            communication_id,
                            identity.org_id,
                            case_id,
                            contact_id,
                            json.dumps(
                                {
                                    "subject": f"Arbio support update ({case_id})",
                                    "text": req.data.text,
                                }
                            ),
                            now_iso,
                            now_iso,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO case_events(
                            event_id, case_id, org_id, source_key, occurred_at, actor,
                            visibility, kind, data_json, evidence_ids_json
                        ) VALUES (?, ?, ?, ?, ?, ?, 'staff', 'outbound_queued', ?, '[]')
                        """,
                        (
                            event_id,
                            case_id,
                            identity.org_id,
                            f"action:{req.request_id}",
                            now_iso,
                            actor,
                            json.dumps(
                                {
                                    "channel": "email",
                                    "communicationId": communication_id,
                                    "contactId": contact_id,
                                    "purpose": "guest_update",
                                }
                            ),
                        ),
                    )
                    conn.execute(
                        "UPDATE cases SET version = ?, updated_at = ? WHERE case_id = ?",
                        (new_version, now_iso, case_id),
                    )
                    self.db.enqueue_job(
                        conn,
                        org_id=identity.org_id,
                        case_id=case_id,
                        kind="send_outreach",
                        payload={
                            "communicationId": communication_id,
                            "caseId": case_id,
                            "contactId": contact_id,
                            "channel": "email",
                            "purpose": "guest_update",
                            "content": {
                                "subject": f"Arbio support update ({case_id})",
                                "text": req.data.text,
                            },
                        },
                        dedup_key=f"outreach:{communication_id}",
                    )
                self.db.append_audit(
                    conn,
                    org_id=identity.org_id,
                    case_id=case_id,
                    actor=actor,
                    action=f"send_update:{req.data.channel}",
                    policy_decision="allowed",
                    destination_ref=contact_id,
                )

            elif req.type == "contact_party":
                contact = conn.execute(
                    """
                    SELECT contact_id, role, email, phone, verified, active
                    FROM contacts
                    WHERE org_id = ? AND contact_id = ?
                    """,
                    (identity.org_id, req.data.contact_id),
                ).fetchone()
                if contact is None or not contact["verified"] or not contact["active"]:
                    raise forbidden("Target contact is not verified for this organization")
                if req.data.channel == "email" and not contact["email"]:
                    raise unprocessable("Contact has no verified email address")
                if req.data.channel == "phone" and not contact["phone"]:
                    raise unprocessable("Contact has no verified phone number")

                self._enforce_outbound_limit(conn, case_id, req.data.contact_id)
                communication_id = new_id("com")
                content = (
                    {"subject": f"Arbio case {case_id}: {req.data.purpose}", "text": req.data.message}
                    if req.data.channel == "email"
                    else {"brief": req.data.message}
                )
                conn.execute(
                    """
                    INSERT INTO communications(
                        communication_id, org_id, case_id, channel, direction, contact_id,
                        purpose, status, provider_id, update_conveyed, content_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'outbound', ?, ?, 'queued', NULL, 0, ?, ?, ?)
                    """,
                    (
                        communication_id,
                        identity.org_id,
                        case_id,
                        req.data.channel,
                        req.data.contact_id,
                        req.data.purpose,
                        json.dumps(content),
                        now_iso,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, ?, 'staff', 'outbound_queued', ?, '[]')
                    """,
                    (
                        event_id,
                        case_id,
                        identity.org_id,
                        f"action:{req.request_id}",
                        now_iso,
                        actor,
                        json.dumps(
                            {
                                "channel": req.data.channel,
                                "communicationId": communication_id,
                                "contactId": req.data.contact_id,
                                "purpose": req.data.purpose,
                            }
                        ),
                    ),
                )
                conn.execute(
                    "UPDATE cases SET version = ?, updated_at = ? WHERE case_id = ?",
                    (new_version, now_iso, case_id),
                )
                self.db.enqueue_job(
                    conn,
                    org_id=identity.org_id,
                    case_id=case_id,
                    kind="send_outreach",
                    payload={
                        "communicationId": communication_id,
                        "caseId": case_id,
                        "contactId": req.data.contact_id,
                        "channel": req.data.channel,
                        "purpose": req.data.purpose,
                        "content": content,
                    },
                    dedup_key=f"outreach:{communication_id}",
                )
                self.db.append_audit(
                    conn,
                    org_id=identity.org_id,
                    case_id=case_id,
                    actor=actor,
                    action=f"contact_party:{req.data.channel}",
                    policy_decision="allowed",
                    destination_ref=req.data.contact_id,
                )

            elif req.type == "record_observation":
                evidence_id = new_id("evd")
                conn.execute(
                    """
                    INSERT INTO evidence(
                        evidence_id, org_id, case_id, source_type, source_record_id,
                        scope, scope_id, effective_at, excerpt, visibility, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'case', ?, ?, ?, 'staff', ?)
                    """,
                    (
                        evidence_id,
                        identity.org_id,
                        case_id,
                        req.data.kind,
                        req.data.source_ref,
                        case_id,
                        now_iso,
                        req.data.summary,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, ?, 'staff', 'observation_recorded', ?, ?)
                    """,
                    (
                        event_id,
                        case_id,
                        identity.org_id,
                        f"action:{req.request_id}",
                        now_iso,
                        actor,
                        json.dumps(req.data.model_dump(by_alias=True)),
                        json.dumps([evidence_id]),
                    ),
                )
                fix_evidence_id = case_row["fix_evidence_id"]
                if req.data.kind in ("fix_confirmed", "guest_confirmed_fix"):
                    fix_evidence_id = evidence_id
                if req.data.kind == "update_conveyed":
                    conn.execute(
                        """
                        UPDATE communications
                        SET update_conveyed = 1, updated_at = ?
                        WHERE case_id = ? AND communication_id = ?
                        """,
                        (now_iso, case_id, req.data.source_ref),
                    )
                conn.execute(
                    """
                    UPDATE cases
                    SET version = ?, fix_evidence_id = ?, updated_at = ?
                    WHERE case_id = ?
                    """,
                    (new_version, fix_evidence_id, now_iso, case_id),
                )
                if req.data.kind == "update_conveyed":
                    self._maybe_close_case_locked(conn, case_id, req.data.source_ref, now_iso)
                if req.data.kind in ("isp_outage_bulletin", "technician_finding", "fix_confirmed", "guest_confirmed_fix"):
                    self.db.enqueue_job(
                        conn,
                        org_id=identity.org_id,
                        case_id=case_id,
                        kind="run_playbook",
                        payload={
                            "caseId": case_id,
                            "triggerEventId": event_id,
                            "channel": "web",
                            "observationKind": req.data.kind,
                            "evidenceId": evidence_id,
                        },
                        dedup_key=f"playbook:{case_id}:{event_id}",
                    )
                if req.data.kind == "building_repair":
                    due_iso = to_rfc3339(utc_now() + timedelta(hours=4)) or now_iso
                    self.upsert_work_item(
                        conn,
                        org_id=identity.org_id,
                        case_id=case_id,
                        incident_id=req.data.source_ref,
                        scope="building",
                        scope_id=case_row["building_id"],
                        kind="building_repair",
                        owner_team="Berlin Property Management",
                        due_at=due_iso,
                        blocking=True,
                    )
                if req.data.kind == "relocation_requested":
                    due_iso = to_rfc3339(utc_now() + timedelta(hours=2)) or now_iso
                    self.upsert_work_item(
                        conn,
                        org_id=identity.org_id,
                        case_id=case_id,
                        incident_id=f"inc_reloc_{case_id}",
                        scope="reservation",
                        scope_id=case_row["reservation_id"],
                        kind="relocation_check",
                        owner_team="Central Ops",
                        due_at=due_iso,
                        blocking=False,
                    )

            elif req.type == "update_work":
                link_row = conn.execute(
                    """
                    SELECT w.work_id, w.status, w.eligible_for_automation
                    FROM work_items w
                    JOIN case_work_links l ON l.work_id = w.work_id
                    WHERE l.case_id = ? AND w.work_id = ? AND w.org_id = ?
                    """,
                    (case_id, req.data.work_id, identity.org_id),
                ).fetchone()
                if link_row is None:
                    raise not_found("Work item not linked to this case")

                due_iso = to_rfc3339(req.data.due_at) or req.data.due_at
                human_inc = 1 if link_row["eligible_for_automation"] else 0
                conn.execute(
                    """
                    UPDATE work_items
                    SET status = ?, owner_team = ?, due_at = ?,
                        human_interventions = human_interventions + ?, updated_at = ?
                    WHERE work_id = ?
                    """,
                    (
                        req.data.status,
                        req.data.owner_team,
                        due_iso,
                        human_inc,
                        now_iso,
                        req.data.work_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, ?, 'staff', 'work_updated', ?, ?)
                    """,
                    (
                        event_id,
                        case_id,
                        identity.org_id,
                        f"action:{req.request_id}",
                        now_iso,
                        actor,
                        json.dumps(req.data.model_dump(by_alias=True)),
                        json.dumps(req.data.evidence_ids),
                    ),
                )
                conn.execute(
                    "UPDATE cases SET version = ?, updated_at = ? WHERE case_id = ?",
                    (new_version, now_iso, case_id),
                )
                if req.data.status == "done":
                    linked_cases = conn.execute(
                        "SELECT case_id FROM case_work_links WHERE work_id = ?",
                        (req.data.work_id,),
                    ).fetchall()
                    for linked in linked_cases:
                        self.db.enqueue_job(
                            conn,
                            org_id=identity.org_id,
                            case_id=linked["case_id"],
                            kind="check_guest_confirmation",
                            payload={"caseId": linked["case_id"], "workId": req.data.work_id},
                            dedup_key=f"confirm:{linked['case_id']}:{req.data.work_id}",
                        )

            elif req.type == "request_lookup":
                call_row = conn.execute(
                    "SELECT call_id, case_id FROM calls WHERE org_id = ? AND call_id = ?",
                    (identity.org_id, req.data.call_id),
                ).fetchone()
                if call_row is None or (call_row["case_id"] is not None and call_row["case_id"] != case_id):
                    raise not_found("Call not found for this case")
                call_id = req.data.call_id
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, ?, 'staff', 'lookup_requested', ?, '[]')
                    """,
                    (
                        event_id,
                        case_id,
                        identity.org_id,
                        f"action:{req.request_id}",
                        now_iso,
                        actor,
                        json.dumps({"callId": call_id, "question": req.data.question}),
                    ),
                )
                conn.execute(
                    "UPDATE cases SET version = ?, updated_at = ? WHERE case_id = ?",
                    (new_version, now_iso, case_id),
                )
                lookup_question = (call_id, req.data.question)

            updated_case = conn.execute(
                "SELECT status, version, owner_team, reply_owner, next_update_at FROM cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            stream_id, env = self.broker.record_sse_event(
                conn,
                org_id=identity.org_id,
                case_id=case_id,
                event_type="case.updated",
                data={
                    "status": updated_case["status"],
                    "version": int(updated_case["version"]),
                    "ownerTeam": updated_case["owner_team"],
                    "replyOwner": updated_case["reply_owner"],
                    "nextUpdateAt": updated_case["next_update_at"],
                },
                occurred_at=now_iso,
            )
            published.append((case_id, stream_id, env))

            response = StaffActionResponse(
                event_id=event_id,
                case_id=case_id,
                version=int(updated_case["version"]),
                communication_id=communication_id,
                call_id=call_id,
            )
            self.db.save_idempotency(
                conn,
                scope_key,
                req.request_id,
                req_hash,
                202,
                response.model_dump(by_alias=True),
            )

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)

        if lookup_question is not None and self.lookup_handler is not None:
            l_call_id, question = lookup_question
            await self.lookup_handler(identity.org_id, case_id, l_call_id, question)

        return 202, response

    async def accept_call(
        self, identity: SessionIdentity, call_id: str, req: AcceptCallRequest
    ) -> tuple[int, AcceptCallResponse]:
        assert identity.staff_id is not None
        scope_key = f"accept_call:{identity.org_id}:{call_id}"
        req_hash = fingerprint_payload(req.model_dump(by_alias=True, exclude={"request_id"}))
        published: list[tuple[str, str | None, Any]] = []
        should_dial = False

        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM calls WHERE org_id = ? AND call_id = ?",
                (identity.org_id, call_id),
            ).fetchone()
            if row is None:
                raise not_found("Call not found")

            replayed = self.db.check_idempotency(conn, scope_key, req.request_id, req_hash)
            if replayed is not None:
                code, body = replayed
                return code, AcceptCallResponse.model_validate(body)

            current_version = int(row["version"])
            if req.expected_version != current_version:
                raise conflict(
                    f"Expected call version {req.expected_version}, current version is {current_version}",
                    code="VERSION_CONFLICT",
                )
            if row["mode"] != "handoff_pending":
                raise conflict(f"Call cannot be accepted in mode {row['mode']}", code="INVALID_STATE")

            now_iso = to_rfc3339(utc_now()) or ""
            consent = json.loads(row["consent_json"])
            caller_consent = consent.get("caller", {})
            both_opted_in = bool(
                req.allow_live_assist
                and caller_consent.get("transcription")
                and caller_consent.get("liveAssist", caller_consent.get("live_assist"))
            )
            consent["staff"] = {
                "transcription": both_opted_in,
                "liveAssist": bool(req.allow_live_assist),
                "recordedAt": now_iso,
                "actor": f"staff:{identity.staff_id}",
            }
            target_mode = "staff_assist" if both_opted_in else "staff_only"
            new_version = current_version + 1

            conn.execute(
                """
                UPDATE calls
                SET staff_id = ?, mode = ?, version = ?, consent_json = ?, updated_at = ?
                WHERE call_id = ? AND version = ?
                """,
                (
                    identity.staff_id,
                    target_mode,
                    new_version,
                    json.dumps(consent),
                    now_iso,
                    call_id,
                    current_version,
                ),
            )
            should_dial = True
            case_id = row["case_id"]
            if case_id:
                conn.execute(
                    """
                    UPDATE cases
                    SET reply_owner = 'staff', had_handoff = 1, version = version + 1, updated_at = ?
                    WHERE case_id = ?
                    """,
                    (now_iso, case_id),
                )
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'cancelled', updated_at = ?
                    WHERE case_id = ? AND kind = 'run_playbook' AND status IN ('pending', 'retry')
                    """,
                    (now_iso, case_id),
                )
                call_record = self._load_call_record(conn, call_id)
                stream_id, env = self.broker.record_sse_event(
                    conn,
                    org_id=identity.org_id,
                    case_id=case_id,
                    event_type="call.state",
                    data=call_record.model_dump(by_alias=True),
                    occurred_at=now_iso,
                )
                published.append((case_id, stream_id, env))

            response = AcceptCallResponse(
                call_id=call_id,
                case_id=case_id,
                mode=target_mode,
                version=new_version,
            )
            self.db.save_idempotency(
                conn,
                scope_key,
                req.request_id,
                req_hash,
                202,
                response.model_dump(by_alias=True),
            )

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)

        if should_dial and self.staff_dial_handler is not None:
            await self.staff_dial_handler(identity.org_id, call_id, identity.staff_id)

        return 202, response

    def pause_assist(
        self, identity: SessionIdentity, call_id: str, req: PauseAssistRequest
    ) -> tuple[int, PauseAssistResponse]:
        assert identity.staff_id is not None
        scope_key = f"pause_assist:{identity.org_id}:{call_id}"
        req_hash = fingerprint_payload(req.model_dump(by_alias=True, exclude={"request_id"}))
        published: list[tuple[str, str | None, Any]] = []

        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM calls WHERE org_id = ? AND call_id = ?",
                (identity.org_id, call_id),
            ).fetchone()
            if row is None:
                raise not_found("Call not found")
            if row["staff_id"] != identity.staff_id:
                raise forbidden("Only the accepting employee can pause live assistance")

            replayed = self.db.check_idempotency(conn, scope_key, req.request_id, req_hash)
            if replayed is not None:
                code, body = replayed
                return code, PauseAssistResponse.model_validate(body)

            current_version = int(row["version"])
            if req.expected_version != current_version:
                raise conflict(
                    f"Expected call version {req.expected_version}, current version is {current_version}",
                    code="VERSION_CONFLICT",
                )
            if row["mode"] not in ("staff_assist", "staff_only"):
                raise conflict(f"Call cannot pause assist in mode {row['mode']}", code="INVALID_STATE")

            now_iso = to_rfc3339(utc_now()) or ""
            new_version = current_version + 1
            conn.execute(
                """
                UPDATE calls
                SET mode = 'staff_only', version = ?, updated_at = ?
                WHERE call_id = ?
                """,
                (new_version, now_iso, call_id),
            )
            if row["case_id"]:
                call_record = self._load_call_record(conn, call_id)
                stream_id, env = self.broker.record_sse_event(
                    conn,
                    org_id=identity.org_id,
                    case_id=row["case_id"],
                    event_type="call.state",
                    data=call_record.model_dump(by_alias=True),
                    occurred_at=now_iso,
                )
                published.append((row["case_id"], stream_id, env))

            response = PauseAssistResponse(call_id=call_id, mode="staff_only", version=new_version)
            self.db.save_idempotency(
                conn,
                scope_key,
                req.request_id,
                req_hash,
                200,
                response.model_dump(by_alias=True),
            )

        if self.pause_assist_handler is not None:
            self.pause_assist_handler(call_id)
        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)
        return 200, response

    def upsert_work_item(
        self,
        conn: sqlite3.Connection,
        *,
        org_id: str,
        case_id: str,
        incident_id: str,
        scope: str,
        scope_id: str,
        kind: str,
        owner_team: str,
        due_at: str,
        blocking: bool = True,
        eligible_for_automation: bool = False,
    ) -> str:
        now_iso = to_rfc3339(utc_now()) or ""
        due_iso = to_rfc3339(due_at) or due_at
        existing = conn.execute(
            """
            SELECT work_id
            FROM work_items
            WHERE org_id = ? AND incident_id = ? AND scope = ? AND scope_id = ?
              AND kind = ? AND status != 'done'
            ORDER BY created_at ASC
            LIMIT 1
            """,
            (org_id, incident_id, scope, scope_id, kind),
        ).fetchone()
        if existing is not None:
            work_id = str(existing["work_id"])
        else:
            work_id = new_id("wrk")
            conn.execute(
                """
                INSERT INTO work_items(
                    work_id, org_id, incident_id, scope, scope_id, kind, owner_team,
                    status, due_at, eligible_for_automation, human_interventions,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, 0, ?, ?)
                """,
                (
                    work_id,
                    org_id,
                    incident_id,
                    scope,
                    scope_id,
                    kind,
                    owner_team,
                    due_iso,
                    1 if eligible_for_automation else 0,
                    now_iso,
                    now_iso,
                ),
            )
        conn.execute(
            """
            INSERT INTO case_work_links(case_id, work_id, blocking)
            VALUES (?, ?, ?)
            ON CONFLICT(case_id, work_id) DO UPDATE SET blocking = excluded.blocking
            """,
            (case_id, work_id, 1 if blocking else 0),
        )
        return work_id

    def _maybe_close_case_locked(
        self,
        conn: sqlite3.Connection,
        case_id: str,
        candidate_comm_id: str,
        now_iso: str,
    ) -> bool:
        case_row = conn.execute(
            "SELECT status, fix_evidence_id, org_id FROM cases WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        if case_row is None or case_row["status"] == "closed":
            return False
        if not case_row["fix_evidence_id"]:
            return False

        ev_row = conn.execute(
            "SELECT evidence_id FROM evidence WHERE evidence_id = ? AND org_id = ?",
            (case_row["fix_evidence_id"], case_row["org_id"]),
        ).fetchone()
        if ev_row is None:
            return False

        incomplete_blocking = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM case_work_links l
            JOIN work_items w ON w.work_id = l.work_id
            WHERE l.case_id = ? AND l.blocking = 1 AND w.status != 'done'
            """,
            (case_id,),
        ).fetchone()
        if int(incomplete_blocking["cnt"]) > 0:
            return False

        comm = conn.execute(
            """
            SELECT communication_id, channel, status, update_conveyed
            FROM communications
            WHERE communication_id = ? AND case_id = ?
            """,
            (candidate_comm_id, case_id),
        ).fetchone()
        if comm is None:
            return False

        confirmed = (
            (comm["channel"] == "web" and comm["status"] == "delivered")
            or (comm["channel"] == "email" and comm["status"] == "delivered")
            or (comm["channel"] == "phone" and bool(comm["update_conveyed"]))
        )
        if not confirmed:
            return False

        conn.execute(
            """
            UPDATE cases
            SET status = 'closed', closing_communication_id = ?, version = version + 1, updated_at = ?
            WHERE case_id = ?
            """,
            (candidate_comm_id, now_iso, case_id),
        )
        conn.execute(
            """
            INSERT INTO case_events(
                event_id, case_id, org_id, source_key, occurred_at, actor,
                visibility, kind, data_json, evidence_ids_json
            ) VALUES (?, ?, ?, ?, ?, 'system', 'staff', 'case_closed', ?, ?)
            """,
            (
                new_id("evt"),
                case_id,
                case_row["org_id"],
                f"close:{case_id}:{candidate_comm_id}",
                now_iso,
                json.dumps({"closingCommunicationId": candidate_comm_id}),
                json.dumps([case_row["fix_evidence_id"]]),
            ),
        )
        return True

    def compute_metrics(self, org_id: str) -> AutomationMetrics:
        now_iso = to_rfc3339(utc_now()) or ""
        with self.db.read() as conn:
            w = conn.execute(
                """
                SELECT
                    COUNT(*) AS eligible_started,
                    SUM(CASE WHEN status = 'done' AND human_interventions = 0 THEN 1 ELSE 0 END) AS auto_done,
                    MIN(created_at) AS min_ts
                FROM work_items
                WHERE org_id = ? AND eligible_for_automation = 1
                """,
                (org_id,),
            ).fetchone()
            c = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_cases,
                    SUM(CASE WHEN had_handoff = 1 THEN 1 ELSE 0 END) AS handoff_cases,
                    SUM(CASE WHEN reopened_count > 0 THEN 1 ELSE 0 END) AS reopened_cases,
                    MIN(created_at) AS min_case_ts
                FROM cases
                WHERE org_id = ?
                """,
                (org_id,),
            ).fetchone()
        eligible_started = int(w["eligible_started"] or 0)
        auto_done = int(w["auto_done"] or 0)
        total_cases = int(c["total_cases"] or 0)
        handoff_cases = int(c["handoff_cases"] or 0)
        reopened_cases = int(c["reopened_cases"] or 0)
        window_start = w["min_ts"] or c["min_case_ts"] or now_iso
        return AutomationMetrics(
            eligible_tasks_started=eligible_started,
            autonomous_completed=auto_done,
            automation_rate=(auto_done / eligible_started) if eligible_started else 0.0,
            total_cases=total_cases,
            handoff_cases=handoff_cases,
            handoff_rate=(handoff_cases / total_cases) if total_cases else 0.0,
            reopened_cases=reopened_cases,
            reopening_rate=(reopened_cases / total_cases) if total_cases else 0.0,
            window_start=window_start,
            window_end=now_iso,
        )

    def _resolve_guest_contact(
        self, conn: sqlite3.Connection, org_id: str, reservation_id: str
    ) -> sqlite3.Row | None:
        return conn.execute(
            """
            SELECT * FROM contacts
            WHERE org_id = ? AND role = 'guest' AND reservation_id = ? AND verified = 1 AND active = 1
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (org_id, reservation_id),
        ).fetchone()

    def _enforce_outbound_limit(
        self, conn: sqlite3.Connection, case_id: str, contact_id: str
    ) -> None:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM communications
            WHERE case_id = ? AND contact_id = ? AND direction = 'outbound' AND channel IN ('phone', 'email')
            """,
            (case_id, contact_id),
        ).fetchone()
        if int(row["cnt"]) >= self.settings.max_outbound_attempts_per_contact:
            raise throttled("Outbound contact attempt limit reached for this case")

    def _load_guest_case(self, conn: sqlite3.Connection, org_id: str, case_id: str) -> GuestCase:
        row = conn.execute(
            """
            SELECT case_id, status, owner_team, next_update_at
            FROM cases
            WHERE org_id = ? AND case_id = ?
            """,
            (org_id, case_id),
        ).fetchone()
        if row is None:
            raise not_found("Case not found")
        msg_rows = conn.execute(
            """
            SELECT event_id, actor, occurred_at, data_json
            FROM case_events
            WHERE case_id = ? AND visibility = 'guest'
            ORDER BY seq ASC
            """,
            (case_id,),
        ).fetchall()
        messages: list[GuestMessage] = []
        for m in msg_rows:
            data = json.loads(m["data_json"])
            text = data.get("text")
            if not text:
                continue
            direction = "inbound" if m["actor"] == "guest" else "outbound"
            messages.append(
                GuestMessage(
                    message_id=m["event_id"],
                    direction=direction,
                    text=str(text),
                    occurred_at=m["occurred_at"],
                )
            )
        return GuestCase(
            case_id=row["case_id"],
            status=row["status"],
            owner_team=row["owner_team"],
            next_update_at=row["next_update_at"],
            messages=messages,
        )

    def _load_ops_case(self, conn: sqlite3.Connection, row: sqlite3.Row) -> OpsCase:
        case_id = row["case_id"]
        guest = self._load_guest_case(conn, row["org_id"], case_id)

        attempt_rows = conn.execute(
            """
            SELECT event_id, occurred_at, actor, kind, data_json, evidence_ids_json
            FROM case_events
            WHERE case_id = ?
            ORDER BY seq ASC
            """,
            (case_id,),
        ).fetchall()
        attempts = [
            AttemptSummary(
                event_id=a["event_id"],
                occurred_at=a["occurred_at"],
                actor=a["actor"],
                kind=a["kind"],
                summary=self._summarize_event(a["kind"], json.loads(a["data_json"])),
                evidence_ids=json.loads(a["evidence_ids_json"]),
            )
            for a in attempt_rows
        ]

        ev_rows = conn.execute(
            """
            SELECT evidence_id, source_type, source_record_id, scope, scope_id,
                   effective_at, excerpt, visibility
            FROM evidence
            WHERE org_id = ? AND case_id = ?
            ORDER BY effective_at DESC, created_at DESC
            """,
            (row["org_id"], case_id),
        ).fetchall()
        evidence = [
            Evidence(
                evidence_id=e["evidence_id"],
                source_type=e["source_type"],
                source_record_id=e["source_record_id"],
                scope=e["scope"],
                scope_id=e["scope_id"],
                effective_at=e["effective_at"],
                excerpt=e["excerpt"],
                visibility=e["visibility"],
            )
            for e in ev_rows
        ]

        work_rows = conn.execute(
            """
            SELECT w.work_id, w.incident_id, w.scope, w.scope_id, w.kind,
                   w.owner_team, w.status, w.due_at, l.blocking
            FROM work_items w
            JOIN case_work_links l ON l.work_id = w.work_id
            WHERE l.case_id = ?
            ORDER BY w.due_at ASC, w.created_at ASC
            """,
            (case_id,),
        ).fetchall()
        work_items = [
            WorkItem(
                work_id=w["work_id"],
                incident_id=w["incident_id"],
                scope=w["scope"],
                scope_id=w["scope_id"],
                kind=w["kind"],
                owner_team=w["owner_team"],
                status=w["status"],
                due_at=w["due_at"],
                blocking=bool(w["blocking"]),
            )
            for w in work_rows
        ]

        comm_rows = conn.execute(
            """
            SELECT communication_id, case_id, channel, direction, contact_id, purpose,
                   status, provider_id, update_conveyed, created_at, updated_at
            FROM communications
            WHERE case_id = ?
            ORDER BY created_at ASC
            """,
            (case_id,),
        ).fetchall()
        communications = [
            Communication(
                communication_id=c["communication_id"],
                case_id=c["case_id"],
                channel=c["channel"],
                direction=c["direction"],
                contact_id=c["contact_id"],
                purpose=c["purpose"],
                status=c["status"],
                provider_id=c["provider_id"],
                update_conveyed=bool(c["update_conveyed"]),
                created_at=c["created_at"],
                updated_at=c["updated_at"],
            )
            for c in comm_rows
        ]

        call_row = conn.execute(
            """
            SELECT call_id FROM calls
            WHERE case_id = ? AND mode != 'ended'
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()
        active_call = self._load_call_record(conn, call_row["call_id"]) if call_row else None

        sug_row = conn.execute(
            """
            SELECT suggestion_id, case_id, call_id, based_on_segment_id, summary,
                   suggested_reply, next_action, evidence_ids_json, created_at
            FROM suggestions
            WHERE case_id = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()
        latest_suggestion = (
            Suggestion(
                suggestion_id=sug_row["suggestion_id"],
                case_id=sug_row["case_id"],
                call_id=sug_row["call_id"],
                based_on_segment_id=sug_row["based_on_segment_id"],
                summary=sug_row["summary"],
                suggested_reply=sug_row["suggested_reply"],
                next_action=sug_row["next_action"],
                evidence_ids=json.loads(sug_row["evidence_ids_json"]),
                created_at=sug_row["created_at"],
            )
            if sug_row
            else None
        )

        return OpsCase(
            case_id=guest.case_id,
            status=guest.status,
            owner_team=guest.owner_team,
            next_update_at=guest.next_update_at,
            messages=guest.messages,
            org_id=row["org_id"],
            reservation_id=row["reservation_id"],
            unit_id=row["unit_id"],
            playbook_id=row["playbook_id"],
            reply_owner=row["reply_owner"],
            fix_evidence_id=row["fix_evidence_id"],
            closing_communication_id=row["closing_communication_id"],
            version=int(row["version"]),
            attempts=attempts,
            evidence=evidence,
            work_items=work_items,
            communications=communications,
            active_call=active_call,
            latest_suggestion=latest_suggestion,
        )

    def _load_call_record(self, conn: sqlite3.Connection, call_id: str) -> CallRecord:
        row = conn.execute("SELECT * FROM calls WHERE call_id = ?", (call_id,)).fetchone()
        if row is None:
            raise not_found("Call not found")
        raw_consent = json.loads(row["consent_json"])
        consent: dict[str, LegConsent] = {
            leg: LegConsent.model_validate(val) for leg, val in raw_consent.items()
        }
        return CallRecord(
            call_id=row["call_id"],
            case_id=row["case_id"],
            verified_reservation_id=row["verified_reservation_id"],
            assigned_team=row["assigned_team"],
            version=int(row["version"]),
            mode=row["mode"],
            staff_id=row["staff_id"],
            external_leg_uuid=row["external_leg_uuid"],
            staff_leg_uuid=row["staff_leg_uuid"],
            consent=consent,
            terminal_reason=row["terminal_reason"],
        )

    @staticmethod
    def _summarize_event(kind: str, data: dict[str, Any]) -> str:
        if "summary" in data and data["summary"]:
            return str(data["summary"])
        if "text" in data and data["text"]:
            return str(data["text"])[:200]
        if "purpose" in data:
            return f"{kind}: {data.get('channel', '')} ({data['purpose']})".strip()
        return kind
