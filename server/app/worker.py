from __future__ import annotations

import asyncio
import json
import secrets
from datetime import timedelta
from typing import Any

from app.assistant.executor import CaseEventExecutor
from app.case_service import CaseService
from app.config import Settings
from app.contracts import to_rfc3339, utc_now
from app.db import Database, new_id
from app.email_service import ResendEmailService
from app.events import EventBroker
from app.voice.vonage import VonageVoiceClient, ncco_outbound_disclosure


class BackgroundWorker:
    def __init__(
        self,
        db: Database,
        broker: EventBroker,
        settings: Settings,
        case_service: CaseService,
        executor: CaseEventExecutor,
        email_service: ResendEmailService,
        vonage_client: VonageVoiceClient,
    ) -> None:
        self.db = db
        self.broker = broker
        self.settings = settings
        self.case_service = case_service
        self.executor = executor
        self.email_service = email_service
        self.vonage_client = vonage_client
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    def start(self) -> None:
        if not self.settings.enable_worker:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            processed = await self.run_once()
            if not processed:
                try:
                    await asyncio.wait_for(
                        self._stop.wait(),
                        timeout=self.settings.worker_poll_interval_seconds,
                    )
                except asyncio.TimeoutError:
                    pass

    async def run_once(self) -> bool:
        job = self._claim_next_job()
        if job is None:
            return False
        job_id = str(job["job_id"])
        kind = str(job["kind"])
        payload = json.loads(job["payload_json"])
        try:
            if kind == "run_playbook":
                self.executor.process_case_trigger(
                    org_id=job["org_id"],
                    case_id=payload["caseId"],
                    trigger_event_id=payload["triggerEventId"],
                    channel=payload.get("channel", "web"),
                    observation_kind=payload.get("observationKind"),
                    observation_evidence_id=payload.get("evidenceId"),
                )
            elif kind == "send_outreach":
                await self._dispatch_outreach(job["org_id"], payload)
            elif kind == "followup_timer":
                self._handle_followup_timer(job["org_id"], payload)
            elif kind == "check_guest_confirmation":
                self._handle_confirmation_check(job["org_id"], payload)
            elif kind == "reconcile_interrupted_call":
                self._handle_interrupted_call(job["org_id"], payload)
            self._mark_done(job_id)
        except Exception as exc:
            self._mark_retry_or_failed(job_id, int(job["attempts"]), int(job["max_attempts"]), str(exc))
        return True

    def _claim_next_job(self) -> Any | None:
        now_iso = to_rfc3339(utc_now()) or ""
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status IN ('pending', 'retry') AND run_at <= ?
                ORDER BY run_at ASC, created_at ASC
                LIMIT 1
                """,
                (now_iso,),
            ).fetchone()
            if row is None:
                return None
            updated = conn.execute(
                """
                UPDATE jobs
                SET status = 'running', attempts = attempts + 1, locked_at = ?, updated_at = ?
                WHERE job_id = ? AND status IN ('pending', 'retry')
                """,
                (now_iso, now_iso, row["job_id"]),
            ).rowcount
            if updated != 1:
                return None
            return conn.execute("SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)).fetchone()

    def _mark_done(self, job_id: str) -> None:
        now_iso = to_rfc3339(utc_now()) or ""
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'done', locked_at = NULL, updated_at = ? WHERE job_id = ?",
                (now_iso, job_id),
            )

    def _mark_retry_or_failed(
        self, job_id: str, attempts: int, max_attempts: int, error: str
    ) -> None:
        now = utc_now()
        now_iso = to_rfc3339(now) or ""
        next_status = "failed" if attempts >= max_attempts else "retry"
        next_run = to_rfc3339(now + timedelta(seconds=min(60, 2**attempts))) or now_iso
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?, run_at = ?, last_error = ?, locked_at = NULL, updated_at = ?
                WHERE job_id = ?
                """,
                (next_status, next_run, error[:500], now_iso, job_id),
            )

    async def _dispatch_outreach(self, org_id: str, payload: dict[str, Any]) -> None:
        comm_id = payload["communicationId"]
        case_id = payload["caseId"]
        contact_id = payload["contactId"]
        channel = payload["channel"]
        content = payload["content"]
        now_iso = to_rfc3339(utc_now()) or ""

        with self.db.transaction() as conn:
            comm = conn.execute(
                "SELECT * FROM communications WHERE communication_id = ? AND org_id = ?",
                (comm_id, org_id),
            ).fetchone()
            if comm is None or comm["status"] in ("accepted", "sent", "delivered"):
                return
            contact = conn.execute(
                """
                SELECT contact_id, role, email, phone, verified, active
                FROM contacts
                WHERE org_id = ? AND contact_id = ? AND verified = 1 AND active = 1
                """,
                (org_id, contact_id),
            ).fetchone()
            if contact is None:
                conn.execute(
                    "UPDATE communications SET status = 'failed', updated_at = ? WHERE communication_id = ?",
                    (now_iso, comm_id),
                )
                return

            conn.execute(
                "UPDATE communications SET status = 'attempted', updated_at = ? WHERE communication_id = ?",
                (now_iso, comm_id),
            )
            email = contact["email"]
            phone = contact["phone"]
            role = contact["role"]

        if channel == "email":
            if not email:
                return
            result = await self.email_service.send_email(
                communication_id=comm_id,
                case_id=case_id,
                to_email=email,
                subject=str(content.get("subject") or f"Arbio update ({case_id})"),
                text=str(content.get("text") or ""),
            )
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE communications
                    SET status = ?, provider_id = COALESCE(?, provider_id), updated_at = ?
                    WHERE communication_id = ?
                    """,
                    (result["status"], result.get("providerId"), to_rfc3339(utc_now()), comm_id),
                )
                self.db.append_audit(
                    conn,
                    org_id=org_id,
                    case_id=case_id,
                    actor="worker",
                    action="send_outreach:email",
                    policy_decision="allowed",
                    destination_ref=contact_id,
                    provider_result=result["status"],
                )
        elif channel == "phone":
            if not phone:
                return
            leg_token = secrets.token_urlsafe(18)
            call_id = new_id("call")
            ncco = ncco_outbound_disclosure(
                self.settings.public_webhook_base_url, leg_token, role
            )
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO calls(
                        call_id, org_id, case_id, verified_reservation_id, assigned_team,
                        version, mode, leg_token_external, consent_json, summary,
                        evidence_ids_json, created_at, updated_at
                    ) VALUES (?, ?, ?, NULL, 'Guest Communication', 1, 'intake', ?, '{}', ?, '[]', ?, ?)
                    """,
                    (
                        call_id,
                        org_id,
                        case_id,
                        leg_token,
                        str(content.get("brief") or payload.get("purpose", "outbound_call")),
                        now_iso,
                        now_iso,
                    ),
                )
            result = await self.vonage_client.create_outbound_call(
                to_number=phone,
                leg_token=leg_token,
                ncco=ncco,
            )
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE communications
                    SET status = ?, provider_id = COALESCE(?, provider_id), updated_at = ?
                    WHERE communication_id = ?
                    """,
                    (result["status"], result.get("providerId"), to_rfc3339(utc_now()), comm_id),
                )
                if result.get("providerId"):
                    conn.execute(
                        "UPDATE calls SET external_leg_uuid = ?, updated_at = ? WHERE call_id = ?",
                        (result["providerId"], to_rfc3339(utc_now()), call_id),
                    )
                self.db.append_audit(
                    conn,
                    org_id=org_id,
                    case_id=case_id,
                    actor="worker",
                    action="send_outreach:phone",
                    policy_decision="allowed",
                    destination_ref=contact_id,
                    provider_result=result["status"],
                )

    def _handle_followup_timer(self, org_id: str, payload: dict[str, Any]) -> None:
        case_id = payload["caseId"]
        purpose = payload.get("purpose", "followup")
        now_iso = to_rfc3339(utc_now()) or ""
        published: list[tuple[str, str | None, Any]] = []
        with self.db.transaction() as conn:
            case_row = conn.execute(
                "SELECT status, version, owner_team, reply_owner, next_update_at FROM cases WHERE org_id = ? AND case_id = ?",
                (org_id, case_id),
            ).fetchone()
            if case_row is None or case_row["status"] == "closed":
                return
            conn.execute(
                """
                INSERT INTO case_events(
                    event_id, case_id, org_id, source_key, occurred_at, actor,
                    visibility, kind, data_json, evidence_ids_json
                ) VALUES (?, ?, ?, ?, ?, 'system', 'staff', 'followup_due', ?, '[]')
                """,
                (
                    new_id("evt"),
                    case_id,
                    org_id,
                    f"followup:{case_id}:{purpose}:{now_iso}",
                    now_iso,
                    json.dumps({"purpose": purpose}),
                ),
            )
            sid, env = self.broker.record_sse_event(
                conn,
                org_id=org_id,
                case_id=case_id,
                event_type="case.updated",
                data={
                    "status": case_row["status"],
                    "version": int(case_row["version"]),
                    "ownerTeam": case_row["owner_team"],
                    "replyOwner": case_row["reply_owner"],
                    "nextUpdateAt": case_row["next_update_at"],
                    "followupDue": purpose,
                },
                occurred_at=now_iso,
            )
            published.append((case_id, sid, env))
        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)

    def _handle_confirmation_check(self, org_id: str, payload: dict[str, Any]) -> None:
        case_id = payload["caseId"]
        work_id = payload["workId"]
        now_iso = to_rfc3339(utc_now()) or ""
        with self.db.transaction() as conn:
            case_row = conn.execute(
                "SELECT status FROM cases WHERE org_id = ? AND case_id = ?",
                (org_id, case_id),
            ).fetchone()
            if case_row is None or case_row["status"] == "closed":
                return
            conn.execute(
                """
                INSERT INTO case_events(
                    event_id, case_id, org_id, source_key, occurred_at, actor,
                    visibility, kind, data_json, evidence_ids_json
                ) VALUES (?, ?, ?, ?, ?, 'system', 'guest', 'confirmation_requested', ?, '[]')
                """,
                (
                    new_id("evt"),
                    case_id,
                    org_id,
                    f"confirm:{case_id}:{work_id}",
                    now_iso,
                    json.dumps(
                        {
                            "text": "Our team completed the work on your issue. Please confirm whether everything is working properly so we can close your case.",
                            "workId": work_id,
                        }
                    ),
                ),
            )

    def _handle_interrupted_call(self, org_id: str, payload: dict[str, Any]) -> None:
        case_id = payload.get("caseId")
        call_id = payload["callId"]
        if not case_id:
            return
        due_iso = to_rfc3339(utc_now() + timedelta(minutes=15)) or ""
        with self.db.transaction() as conn:
            self.case_service.upsert_work_item(
                conn,
                org_id=org_id,
                case_id=case_id,
                incident_id=f"inc_restart_callback_{call_id}",
                scope="reservation",
                scope_id=case_id,
                kind="interrupted_call_followup",
                owner_team=payload.get("assignedTeam", "Guest Communication"),
                due_at=due_iso,
                blocking=True,
            )
