from __future__ import annotations

import json
import re
import secrets
from typing import Any

import httpx
from svix.webhooks import Webhook, WebhookVerificationError

from app.assistant.executor import CaseEventExecutor
from app.case_service import CaseService, redact_text
from app.config import Settings
from app.contracts import to_rfc3339, utc_now
from app.db import Database, new_id
from app.errors import unauthorized
from app.events import EventBroker

REPLY_ALIAS_RE = re.compile(r"case\+([A-Za-z0-9_\-]+)@", re.IGNORECASE)

EMAIL_STATUS_RANK = {
    "queued": 0,
    "attempted": 1,
    "accepted": 2,
    "sent": 3,
    "delivered": 4,
    "bounced": 4,
    "failed": 4,
}


class ResendEmailService:
    def __init__(
        self,
        db: Database,
        broker: EventBroker,
        settings: Settings,
        case_service: CaseService,
        executor: CaseEventExecutor,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.db = db
        self.broker = broker
        self.settings = settings
        self.case_service = case_service
        self.executor = executor
        self._http = http_client

    def reply_to_address(self, case_id: str) -> str:
        return f"case+{case_id}@{self.settings.email_reply_domain}"

    async def send_email(
        self,
        *,
        communication_id: str,
        case_id: str,
        to_email: str,
        subject: str,
        text: str,
    ) -> dict[str, Any]:
        if not self.settings.resend_api_key:
            return {
                "providerId": f"re_sim_{secrets.token_hex(6)}",
                "acceptedAt": to_rfc3339(utc_now()),
                "status": "accepted",
                "simulated": True,
            }

        payload = {
            "from": self.settings.email_from,
            "to": [to_email],
            "reply_to": self.reply_to_address(case_id),
            "subject": subject,
            "text": text,
        }
        headers = {
            "Authorization": f"Bearer {self.settings.resend_api_key}",
            "Idempotency-Key": communication_id,
            "Content-Type": "application/json",
        }
        client = self._http or httpx.AsyncClient(timeout=10.0)
        close_after = self._http is None
        try:
            resp = await client.post("https://api.resend.com/emails", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            return {
                "providerId": data.get("id"),
                "acceptedAt": to_rfc3339(utc_now()),
                "status": "accepted",
            }
        except httpx.TimeoutException:
            return {
                "providerId": None,
                "acceptedAt": None,
                "status": "uncertain",
            }
        finally:
            if close_after:
                await client.aclose()

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> dict[str, Any]:
        if not self.settings.resend_webhook_secret:
            raise unauthorized("Resend webhook secret not configured")
        normalized = {k.lower(): v for k, v in headers.items()}
        svix_headers = {
            "svix-id": normalized.get("svix-id", ""),
            "svix-timestamp": normalized.get("svix-timestamp", ""),
            "svix-signature": normalized.get("svix-signature", ""),
        }
        if not all(svix_headers.values()):
            raise unauthorized("Missing Svix verification headers")
        try:
            wh = Webhook(self.settings.resend_webhook_secret)
            verified = wh.verify(raw_body.decode("utf-8"), svix_headers)
            return verified if isinstance(verified, dict) else json.loads(raw_body.decode("utf-8"))
        except WebhookVerificationError as exc:
            raise unauthorized(f"Resend webhook verification failed: {exc}") from exc

    async def fetch_inbound_plain_text(self, email_id: str) -> str | None:
        if not self.settings.resend_api_key:
            return None
        client = self._http or httpx.AsyncClient(timeout=10.0)
        close_after = self._http is None
        try:
            resp = await client.get(
                f"https://api.resend.com/emails/receiving/{email_id}",
                headers={"Authorization": f"Bearer {self.settings.resend_api_key}"},
            )
            resp.raise_for_status()
            data = resp.json()
            return str(data.get("text") or "")
        except Exception:
            return None
        finally:
            if close_after:
                await client.aclose()

    async def process_webhook(self, svix_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        event_type = str(payload.get("type") or "")
        data = payload.get("data") or {}
        now_iso = to_rfc3339(utc_now()) or ""
        occurred_at = to_rfc3339(payload.get("created_at")) or now_iso

        with self.db.transaction() as conn:
            dup = conn.execute(
                "SELECT 1 FROM webhook_events WHERE provider = 'resend' AND provider_event_id = ?",
                (svix_id,),
            ).fetchone()
            if dup is not None:
                return {"duplicate": True}
            conn.execute(
                """
                INSERT INTO webhook_events(
                    provider, provider_event_id, event_type, occurred_at, payload_json, processed_at
                ) VALUES ('resend', ?, ?, ?, ?, ?)
                """,
                (svix_id, event_type, occurred_at, json.dumps(payload), now_iso),
            )

        if event_type in ("email.sent", "email.delivered", "email.bounced", "email.failed"):
            return self._handle_delivery_event(event_type, data, now_iso)
        if event_type == "email.received":
            return await self._handle_inbound_email(data, now_iso)
        return {"ignored": event_type}

    def _handle_delivery_event(
        self, event_type: str, data: dict[str, Any], now_iso: str
    ) -> dict[str, Any]:
        provider_id = str(data.get("email_id") or data.get("id") or "")
        target_status = event_type.split(".", 1)[1]
        published: list[tuple[str, str | None, Any]] = []

        with self.db.transaction() as conn:
            comm = conn.execute(
                "SELECT * FROM communications WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
            if comm is None:
                return {"matched": False}

            current_rank = EMAIL_STATUS_RANK.get(comm["status"], 0)
            new_rank = EMAIL_STATUS_RANK.get(target_status, 0)
            if new_rank < current_rank:
                return {"matched": True, "ignoredOutOfOrder": True, "status": comm["status"]}
            if comm["status"] == "delivered" and target_status != "delivered":
                return {"matched": True, "ignoredOutOfOrder": True, "status": comm["status"]}

            conveyed = 1 if target_status == "delivered" else int(comm["update_conveyed"])
            conn.execute(
                """
                UPDATE communications
                SET status = ?, update_conveyed = ?, updated_at = ?
                WHERE communication_id = ?
                """,
                (target_status, conveyed, now_iso, comm["communication_id"]),
            )
            conn.execute(
                """
                INSERT INTO case_events(
                    event_id, case_id, org_id, source_key, occurred_at, actor,
                    visibility, kind, data_json, evidence_ids_json
                ) VALUES (?, ?, ?, ?, ?, 'provider:resend', 'staff', ?, ?, '[]')
                """,
                (
                    new_id("evt"),
                    comm["case_id"],
                    comm["org_id"],
                    f"resend:{provider_id}:{target_status}",
                    now_iso,
                    f"email_{target_status}",
                    json.dumps(
                        {
                            "communicationId": comm["communication_id"],
                            "providerId": provider_id,
                            "status": target_status,
                        }
                    ),
                ),
            )
            if target_status == "delivered":
                self.case_service._maybe_close_case_locked(
                    conn, comm["case_id"], comm["communication_id"], now_iso
                )
            elif target_status in ("bounced", "failed"):
                conn.execute(
                    """
                    UPDATE cases
                    SET status = CASE WHEN status = 'closed' THEN 'waiting' ELSE 'waiting' END,
                        version = version + 1, updated_at = ?
                    WHERE case_id = ?
                    """,
                    (now_iso, comm["case_id"]),
                )

            case_row = conn.execute(
                "SELECT status, version, owner_team, reply_owner, next_update_at FROM cases WHERE case_id = ?",
                (comm["case_id"],),
            ).fetchone()
            sid, env = self.broker.record_sse_event(
                conn,
                org_id=comm["org_id"],
                case_id=comm["case_id"],
                event_type="case.updated",
                data={
                    "status": case_row["status"],
                    "version": int(case_row["version"]),
                    "ownerTeam": case_row["owner_team"],
                    "replyOwner": case_row["reply_owner"],
                    "nextUpdateAt": case_row["next_update_at"],
                },
                occurred_at=now_iso,
            )
            published.append((comm["case_id"], sid, env))

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)
        return {"matched": True, "status": target_status}

    async def _handle_inbound_email(
        self, data: dict[str, Any], now_iso: str
    ) -> dict[str, Any]:
        email_id = str(data.get("email_id") or data.get("id") or new_id("inmail"))
        sender = str(data.get("from") or "").lower().strip()
        if "<" in sender and ">" in sender:
            sender = sender.split("<", 1)[1].split(">", 1)[0].strip()
        recipients = data.get("to") or []
        if isinstance(recipients, str):
            recipients = [recipients]
        recipient_str = " ".join(str(r) for r in recipients)
        subject = str(data.get("subject") or "")
        body = data.get("text")
        if body is None:
            body = await self.fetch_inbound_plain_text(email_id) or ""
        redacted_body = redact_text(str(body).strip())

        match = REPLY_ALIAS_RE.search(recipient_str)
        if not match:
            self._store_unmatched(email_id, sender, recipient_str, subject, redacted_body, now_iso)
            return {"matched": False, "queuedForReview": True}

        case_id = match.group(1)
        trigger_event_id: str | None = None
        org_id: str | None = None
        published: list[tuple[str, str | None, Any]] = []

        with self.db.transaction() as conn:
            case_row = conn.execute(
                "SELECT * FROM cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            if case_row is None:
                self._store_unmatched_conn(
                    conn, email_id, sender, recipient_str, subject, redacted_body, now_iso
                )
                return {"matched": False, "queuedForReview": True}

            contact = conn.execute(
                """
                SELECT contact_id, role FROM contacts
                WHERE org_id = ? AND lower(email) = ? AND verified = 1 AND active = 1
                """,
                (case_row["org_id"], sender),
            ).fetchone()
            if contact is None:
                self._store_unmatched_conn(
                    conn, email_id, sender, recipient_str, subject, redacted_body, now_iso
                )
                return {"matched": False, "queuedForReview": True}

            org_id = case_row["org_id"]
            comm_id = new_id("com")
            trigger_event_id = new_id("evt")
            conn.execute(
                """
                INSERT INTO communications(
                    communication_id, org_id, case_id, channel, direction, contact_id,
                    purpose, status, provider_id, update_conveyed, content_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 'email', 'inbound', ?, 'email_reply', 'received', ?, 1, ?, ?, ?)
                """,
                (
                    comm_id,
                    org_id,
                    case_id,
                    contact["contact_id"],
                    email_id,
                    json.dumps({"subject": subject, "text": redacted_body}),
                    now_iso,
                    now_iso,
                ),
            )
            ev_id = new_id("evd")
            ev_source_type = (
                "guest_confirmed_fix"
                if contact["role"] == "guest"
                and any(
                    p in redacted_body.lower()
                    for p in ("it is back", "it's back", "internet is back", "working again", "fixed")
                )
                else "email_reply"
            )
            conn.execute(
                """
                INSERT INTO evidence(
                    evidence_id, org_id, case_id, source_type, source_record_id,
                    scope, scope_id, effective_at, excerpt, visibility, created_at
                ) VALUES (?, ?, ?, ?, ?, 'case', ?, ?, ?, 'staff', ?)
                """,
                (ev_id, org_id, case_id, ev_source_type, email_id, case_id, now_iso, redacted_body, now_iso),
            )
            visibility = "guest" if contact["role"] == "guest" else "staff"
            actor = "guest" if contact["role"] == "guest" else f"contact:{contact['contact_id']}"
            conn.execute(
                """
                INSERT INTO case_events(
                    event_id, case_id, org_id, source_key, occurred_at, actor,
                    visibility, kind, data_json, evidence_ids_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'email_reply', ?, ?)
                """,
                (
                    trigger_event_id,
                    case_id,
                    org_id,
                    f"resend:in:{email_id}",
                    now_iso,
                    actor,
                    visibility,
                    json.dumps({"text": redacted_body, "subject": subject, "channel": "email"}),
                    json.dumps([ev_id]),
                ),
            )
            fix_id = ev_id if ev_source_type == "guest_confirmed_fix" else case_row["fix_evidence_id"]
            conn.execute(
                """
                UPDATE cases
                SET fix_evidence_id = ?, version = version + 1, updated_at = ?
                WHERE case_id = ?
                """,
                (fix_id, now_iso, case_id),
            )
            updated = conn.execute(
                "SELECT status, version, owner_team, reply_owner, next_update_at FROM cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            sid, env = self.broker.record_sse_event(
                conn,
                org_id=org_id,
                case_id=case_id,
                event_type="case.updated",
                data={
                    "status": updated["status"],
                    "version": int(updated["version"]),
                    "ownerTeam": updated["owner_team"],
                    "replyOwner": updated["reply_owner"],
                    "nextUpdateAt": updated["next_update_at"],
                },
                occurred_at=now_iso,
            )
            published.append((case_id, sid, env))

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)

        if org_id and trigger_event_id:
            self.executor.process_case_trigger(
                org_id=org_id,
                case_id=case_id,
                trigger_event_id=trigger_event_id,
                channel="web",
            )
        return {"matched": True, "caseId": case_id}

    def _store_unmatched(
        self, email_id: str, sender: str, recipient: str, subject: str, body: str, now_iso: str
    ) -> None:
        with self.db.transaction() as conn:
            self._store_unmatched_conn(conn, email_id, sender, recipient, subject, body, now_iso)

    @staticmethod
    def _store_unmatched_conn(
        conn: Any,
        email_id: str,
        sender: str,
        recipient: str,
        subject: str,
        body: str,
        now_iso: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO unmatched_emails(email_id, sender, recipient, subject, body_redacted, received_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(email_id) DO NOTHING
            """,
            (email_id, sender, recipient, subject, body, now_iso),
        )
