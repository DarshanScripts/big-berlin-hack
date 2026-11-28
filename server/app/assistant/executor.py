from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from typing import Any

from app.assistant.engine import AssistantEngine
from app.assistant.playbooks import get_playbook, render_outreach_template
from app.case_service import CaseService
from app.contracts import (
    Evidence,
    ProposalResult,
    Suggestion,
    WorkItem,
    to_rfc3339,
    utc_now,
)
from app.db import Database, new_id
from app.events import EventBroker
from app.retrieval import RetrievalService


class CaseEventExecutor:
    def __init__(
        self,
        db: Database,
        broker: EventBroker,
        case_service: CaseService,
        retrieval: RetrievalService,
        engine: AssistantEngine,
    ) -> None:
        self.db = db
        self.broker = broker
        self.case_service = case_service
        self.retrieval = retrieval
        self.engine = engine

    def process_case_trigger(
        self,
        *,
        org_id: str,
        case_id: str,
        trigger_event_id: str,
        channel: str = "web",
        mode: str = "web",
        observation_kind: str | None = None,
        observation_evidence_id: str | None = None,
    ) -> ProposalResult | None:
        with self.db.read() as conn:
            case_row = conn.execute(
                "SELECT * FROM cases WHERE org_id = ? AND case_id = ?",
                (org_id, case_id),
            ).fetchone()
            if case_row is None or case_row["reply_owner"] != "assistant":
                return None

            already = conn.execute(
                "SELECT 1 FROM case_events WHERE case_id = ? AND source_key = ?",
                (case_id, f"proposal:{trigger_event_id}"),
            ).fetchone()
            if already is not None:
                return None

            expected_version = int(case_row["version"])
            playbook_id = case_row["playbook_id"]
            reservation_id = case_row["reservation_id"]
            unit_id = case_row["unit_id"]

            recent_rows = conn.execute(
                """
                SELECT data_json FROM case_events
                WHERE case_id = ? AND visibility = 'guest' AND actor = 'guest'
                ORDER BY seq DESC
                LIMIT 6
                """,
                (case_id,),
            ).fetchall()
            segments = [
                str(json.loads(r["data_json"]).get("text", ""))
                for r in reversed(recent_rows)
                if json.loads(r["data_json"]).get("text")
            ]
            work_rows = conn.execute(
                """
                SELECT w.work_id, w.incident_id, w.scope, w.scope_id, w.kind,
                       w.owner_team, w.status, w.due_at, l.blocking
                FROM work_items w
                JOIN case_work_links l ON l.work_id = w.work_id
                WHERE l.case_id = ?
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
            contact_rows = conn.execute(
                """
                SELECT contact_id, role, reservation_id, unit_id
                FROM contacts
                WHERE org_id = ? AND verified = 1 AND active = 1
                """,
                (org_id,),
            ).fetchall()

        verified_contact_ids = {r["contact_id"] for r in contact_rows}
        guest_contact_id = next(
            (r["contact_id"] for r in contact_rows if r["role"] == "guest" and r["reservation_id"] == reservation_id),
            None,
        )
        contractor_contact_id = next(
            (r["contact_id"] for r in contact_rows if r["role"] == "contractor" and (r["unit_id"] in (None, unit_id))),
            None,
        )

        latest_text = segments[-1] if segments else ""
        if any(p in latest_text.lower() for p in ("it is back", "it's back", "internet is back", "working again")):
            if observation_kind is None:
                observation_kind = "guest_confirmed_fix"
                observation_evidence_id = self._record_guest_fix_evidence(
                    org_id=org_id,
                    case_id=case_id,
                    trigger_event_id=trigger_event_id,
                    text=latest_text,
                )

        facts = self.retrieval.lookup_facts(
            org_id=org_id,
            reservation_id=reservation_id,
            unit_id=unit_id,
            case_id=case_id,
        )
        knowledge = self.retrieval.search_knowledge(
            org_id=org_id,
            reservation_id=reservation_id,
            unit_id=unit_id,
            query=latest_text or playbook_id,
            limit=5,
        )
        evidence = _merge_evidence(facts, knowledge)
        self._persist_case_evidence(org_id, case_id, evidence)

        spec = get_playbook(playbook_id)
        proposal = self.engine.propose_next_action(
            case_id=case_id,
            version=expected_version,
            trigger_event_id=trigger_event_id,
            playbook_id=playbook_id,
            unit_id=unit_id,
            last_final_segments=segments,
            evidence=evidence,
            work_items=work_items,
            allowed_actions=sorted(spec.allowed_actions),
            mode=mode,
            verified_contact_ids=verified_contact_ids,
            guest_contact_id=guest_contact_id,
            contractor_contact_id=contractor_contact_id,
            observation_kind=observation_kind,
            observation_evidence_id=observation_evidence_id,
        )

        committed = self._commit_proposal(
            org_id=org_id,
            case_id=case_id,
            playbook_id=playbook_id,
            expected_version=expected_version,
            trigger_event_id=trigger_event_id,
            proposal=proposal,
            channel=channel,
            guest_contact_id=guest_contact_id,
        )
        return proposal if committed else None

    async def generate_live_suggestion(
        self,
        *,
        org_id: str,
        case_id: str,
        call_id: str,
        question: str,
        final_segment_id: str | None = None,
    ) -> Suggestion:
        with self.db.read() as conn:
            case_row = conn.execute(
                "SELECT reservation_id, unit_id FROM cases WHERE org_id = ? AND case_id = ?",
                (org_id, case_id),
            ).fetchone()
        if case_row is None:
            raise ValueError("Case not found for live suggestion")

        facts = self.retrieval.lookup_facts(
            org_id=org_id,
            reservation_id=case_row["reservation_id"],
            unit_id=case_row["unit_id"],
            case_id=case_id,
        )
        knowledge = self.retrieval.search_knowledge(
            org_id=org_id,
            reservation_id=case_row["reservation_id"],
            unit_id=case_row["unit_id"],
            query=question,
            limit=5,
        )
        evidence = _merge_evidence(facts, knowledge)
        self._persist_case_evidence(org_id, case_id, evidence)

        suggestion = self.engine.suggest_during_call(
            case_id=case_id,
            call_id=call_id,
            final_segment_id=final_segment_id,
            question=question,
            evidence=evidence,
        )

        published: list[tuple[str, str | None, Any]] = []
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO suggestions(
                    suggestion_id, org_id, case_id, call_id, based_on_segment_id,
                    summary, suggested_reply, next_action, evidence_ids_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    suggestion.suggestion_id,
                    org_id,
                    case_id,
                    call_id,
                    suggestion.based_on_segment_id,
                    suggestion.summary,
                    suggestion.suggested_reply,
                    suggestion.next_action,
                    json.dumps(suggestion.evidence_ids),
                    suggestion.created_at,
                ),
            )
            stream_id, env = self.broker.record_sse_event(
                conn,
                org_id=org_id,
                case_id=case_id,
                event_type="suggestion.updated",
                data=suggestion.model_dump(by_alias=True),
                occurred_at=suggestion.created_at,
            )
            published.append((case_id, stream_id, env))

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)
        return suggestion

    def _record_guest_fix_evidence(
        self, *, org_id: str, case_id: str, trigger_event_id: str, text: str
    ) -> str:
        ev_id = new_id("evd")
        now_iso = to_rfc3339(utc_now()) or ""
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO evidence(
                    evidence_id, org_id, case_id, source_type, source_record_id,
                    scope, scope_id, effective_at, excerpt, visibility, created_at
                ) VALUES (?, ?, ?, 'guest_confirmed_fix', ?, 'case', ?, ?, ?, 'staff', ?)
                """,
                (ev_id, org_id, case_id, trigger_event_id, case_id, now_iso, text, now_iso),
            )
            conn.execute(
                "UPDATE cases SET fix_evidence_id = ?, updated_at = ? WHERE case_id = ?",
                (ev_id, now_iso, case_id),
            )
        return ev_id

    def _persist_case_evidence(self, org_id: str, case_id: str, evidence: list[Evidence]) -> None:
        now_iso = to_rfc3339(utc_now()) or ""
        with self.db.transaction() as conn:
            for item in evidence:
                conn.execute(
                    """
                    INSERT INTO evidence(
                        evidence_id, org_id, case_id, source_type, source_record_id,
                        scope, scope_id, effective_at, excerpt, visibility, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(evidence_id) DO NOTHING
                    """,
                    (
                        item.evidence_id,
                        org_id,
                        case_id,
                        item.source_type,
                        item.source_record_id,
                        item.scope,
                        item.scope_id,
                        item.effective_at,
                        item.excerpt,
                        item.visibility,
                        now_iso,
                    ),
                )

    def _commit_proposal(
        self,
        *,
        org_id: str,
        case_id: str,
        playbook_id: str,
        expected_version: int,
        trigger_event_id: str,
        proposal: ProposalResult,
        channel: str,
        guest_contact_id: str | None,
    ) -> bool:
        published: list[tuple[str, str | None, Any]] = []
        spec = get_playbook(playbook_id)

        with self.db.transaction() as conn:
            case_row = conn.execute(
                "SELECT * FROM cases WHERE org_id = ? AND case_id = ?",
                (org_id, case_id),
            ).fetchone()
            if case_row is None:
                return False
            if case_row["reply_owner"] != "assistant":
                return False
            if int(case_row["version"]) != expected_version:
                return False

            now = utc_now()
            now_iso = to_rfc3339(now) or ""
            source_key = f"proposal:{trigger_event_id}"
            action = proposal.action
            new_status = case_row["status"]
            new_reply_owner = case_row["reply_owner"]
            next_update_at = case_row["next_update_at"]
            closing_comm_id: str | None = None

            if action.type == "create_work":
                d = action.data
                incident_id = f"inc_{playbook_id.lower()}_{d.scope}_{d.scope_id}"
                eligible = d.kind in spec.eligible_task_kinds
                work_id = self.case_service.upsert_work_item(
                    conn,
                    org_id=org_id,
                    case_id=case_id,
                    incident_id=incident_id,
                    scope=d.scope,
                    scope_id=d.scope_id,
                    kind=d.kind,
                    owner_team=d.owner_team,
                    due_at=d.due_at,
                    blocking=d.blocking,
                    eligible_for_automation=eligible,
                )
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, 'assistant', 'staff', 'work_created', ?, ?)
                    """,
                    (
                        new_id("evt"),
                        case_id,
                        org_id,
                        f"{source_key}:work",
                        now_iso,
                        json.dumps({"workId": work_id, **d.model_dump(by_alias=True)}),
                        json.dumps(proposal.evidence_ids),
                    ),
                )
                next_update_at = d.due_at
                if proposal.handoff_reason:
                    new_reply_owner = "staff"

            elif action.type == "update_work":
                d = action.data
                conn.execute(
                    """
                    UPDATE work_items
                    SET status = ?, due_at = ?, updated_at = ?
                    WHERE work_id = ? AND org_id = ?
                    """,
                    (d.status, to_rfc3339(d.due_at) or d.due_at, now_iso, d.work_id, org_id),
                )
                if d.status == "waiting":
                    new_status = "waiting"
                    next_update_at = to_rfc3339(d.due_at) or d.due_at
                    self.db.enqueue_job(
                        conn,
                        org_id=org_id,
                        case_id=case_id,
                        kind="followup_timer",
                        payload={"caseId": case_id, "purpose": "monitoring_check"},
                        run_at=next_update_at,
                        dedup_key=f"followup:{case_id}:monitoring_check",
                        replace_due_time=True,
                    )
                    if guest_contact_id:
                        self._queue_email_update_locked(
                            conn,
                            org_id=org_id,
                            case_id=case_id,
                            contact_id=guest_contact_id,
                            purpose="connectivity_status_update",
                            summary=proposal.reply_draft or "Outage verified; monitoring in progress.",
                            now_iso=now_iso,
                        )
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, 'assistant', 'staff', 'work_updated', ?, ?)
                    """,
                    (
                        new_id("evt"),
                        case_id,
                        org_id,
                        f"{source_key}:work_upd",
                        now_iso,
                        json.dumps(d.model_dump(by_alias=True)),
                        json.dumps(proposal.evidence_ids),
                    ),
                )

            elif action.type == "contact_party":
                d = action.data
                content = render_outreach_template(d.purpose, case_id, d.template_args)
                comm_id = new_id("com")
                conn.execute(
                    """
                    INSERT INTO communications(
                        communication_id, org_id, case_id, channel, direction, contact_id,
                        purpose, status, provider_id, update_conveyed, content_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'outbound', ?, ?, 'queued', NULL, 0, ?, ?, ?)
                    """,
                    (
                        comm_id,
                        org_id,
                        case_id,
                        d.channel,
                        d.contact_id,
                        d.purpose,
                        json.dumps(content),
                        now_iso,
                        now_iso,
                    ),
                )
                self.db.enqueue_job(
                    conn,
                    org_id=org_id,
                    case_id=case_id,
                    kind="send_outreach",
                    payload={
                        "communicationId": comm_id,
                        "caseId": case_id,
                        "contactId": d.contact_id,
                        "channel": d.channel,
                        "purpose": d.purpose,
                        "content": content,
                    },
                    dedup_key=f"outreach:{comm_id}",
                )
                self.db.append_audit(
                    conn,
                    org_id=org_id,
                    case_id=case_id,
                    actor="assistant",
                    action=f"contact_party:{d.channel}",
                    policy_decision="allowed",
                    destination_ref=d.contact_id,
                )

            elif action.type == "schedule_followup":
                d = action.data
                due_iso = to_rfc3339(d.due_at) or d.due_at
                next_update_at = due_iso
                self.db.enqueue_job(
                    conn,
                    org_id=org_id,
                    case_id=case_id,
                    kind="followup_timer",
                    payload={"caseId": case_id, "purpose": d.purpose},
                    run_at=due_iso,
                    dedup_key=f"followup:{case_id}:{d.purpose}",
                    replace_due_time=True,
                )

            elif action.type == "request_handoff":
                new_reply_owner = "staff"
                conn.execute(
                    "UPDATE cases SET had_handoff = 1 WHERE case_id = ?",
                    (case_id,),
                )
                stream_id, env = self.broker.record_sse_event(
                    conn,
                    org_id=org_id,
                    case_id=case_id,
                    event_type="handoff.requested",
                    data={
                        "caseId": case_id,
                        "reason": action.data.reason,
                        "evidenceIds": proposal.evidence_ids,
                    },
                    occurred_at=now_iso,
                )
                published.append((case_id, stream_id, env))

            elif action.type == "propose_fix":
                fix_ev_id = action.data.evidence_id
                conn.execute(
                    "UPDATE cases SET fix_evidence_id = ? WHERE case_id = ?",
                    (fix_ev_id, case_id),
                )
                conn.execute(
                    """
                    UPDATE work_items
                    SET status = 'done', updated_at = ?
                    WHERE work_id IN (
                        SELECT work_id FROM case_work_links WHERE case_id = ? AND blocking = 1
                    ) AND status != 'done' AND eligible_for_automation = 1
                    """,
                    (now_iso, case_id),
                )

            if proposal.reply_draft:
                comm_id = new_id("com")
                conn.execute(
                    """
                    INSERT INTO communications(
                        communication_id, org_id, case_id, channel, direction, contact_id,
                        purpose, status, provider_id, update_conveyed, content_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'outbound', ?, ?, 'delivered', NULL, 1, ?, ?, ?)
                    """,
                    (
                        comm_id,
                        org_id,
                        case_id,
                        "web" if channel != "phone" else "phone",
                        guest_contact_id or f"guest:{case_row['reservation_id']}",
                        "closing_update" if action.type == "propose_fix" else "assistant_reply",
                        json.dumps({"text": proposal.reply_draft}),
                        now_iso,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, 'assistant', 'guest', 'assistant_message', ?, ?)
                    """,
                    (
                        new_id("evt"),
                        case_id,
                        org_id,
                        source_key,
                        now_iso,
                        json.dumps({"text": proposal.reply_draft, "channel": channel, "communicationId": comm_id}),
                        json.dumps(proposal.evidence_ids),
                    ),
                )
                if action.type == "propose_fix":
                    closing_comm_id = comm_id
            else:
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, 'assistant', 'staff', 'assistant_action', ?, ?)
                    """,
                    (
                        new_id("evt"),
                        case_id,
                        org_id,
                        source_key,
                        now_iso,
                        json.dumps({"actionType": action.type}),
                        json.dumps(proposal.evidence_ids),
                    ),
                )

            new_version = expected_version + 1
            conn.execute(
                """
                UPDATE cases
                SET status = ?, reply_owner = ?, next_update_at = ?, version = ?, updated_at = ?
                WHERE case_id = ?
                """,
                (new_status, new_reply_owner, next_update_at, new_version, now_iso, case_id),
            )
            if closing_comm_id is not None:
                self.case_service._maybe_close_case_locked(conn, case_id, closing_comm_id, now_iso)

            final_row = conn.execute(
                "SELECT status, version, owner_team, reply_owner, next_update_at FROM cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            stream_id, env = self.broker.record_sse_event(
                conn,
                org_id=org_id,
                case_id=case_id,
                event_type="case.updated",
                data={
                    "status": final_row["status"],
                    "version": int(final_row["version"]),
                    "ownerTeam": final_row["owner_team"],
                    "replyOwner": final_row["reply_owner"],
                    "nextUpdateAt": final_row["next_update_at"],
                },
                occurred_at=now_iso,
            )
            published.append((case_id, stream_id, env))

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)
        return True

    def _queue_email_update_locked(
        self,
        conn: sqlite3.Connection,
        *,
        org_id: str,
        case_id: str,
        contact_id: str,
        purpose: str,
        summary: str,
        now_iso: str,
    ) -> str:
        comm_id = new_id("com")
        content = render_outreach_template(purpose, case_id, {"summary": summary})
        conn.execute(
            """
            INSERT INTO communications(
                communication_id, org_id, case_id, channel, direction, contact_id,
                purpose, status, provider_id, update_conveyed, content_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'email', 'outbound', ?, ?, 'queued', NULL, 0, ?, ?, ?)
            """,
            (comm_id, org_id, case_id, contact_id, purpose, json.dumps(content), now_iso, now_iso),
        )
        self.db.enqueue_job(
            conn,
            org_id=org_id,
            case_id=case_id,
            kind="send_outreach",
            payload={
                "communicationId": comm_id,
                "caseId": case_id,
                "contactId": contact_id,
                "channel": "email",
                "purpose": purpose,
                "content": content,
            },
            dedup_key=f"outreach:{comm_id}",
        )
        return comm_id


def _merge_evidence(*groups: list[Evidence]) -> list[Evidence]:
    merged: dict[str, Evidence] = {}
    for group in groups:
        for item in group:
            merged[item.evidence_id] = item
    return list(merged.values())
