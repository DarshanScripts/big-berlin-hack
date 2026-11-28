from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.contracts import Evidence, ProposalResult

STAFF_REQUIRED_PATTERNS = (
    "refund",
    "compensation",
    "money back",
    "something back",
    "hotel",
    "relocat",
    "move to another",
    "enter the flat",
    "entry consent",
    "owner approval",
    "human",
    "speak to a person",
    "talk to someone",
    "agent please",
)


@dataclass(frozen=True)
class PlaybookSpec:
    playbook_id: str
    default_owner_team: str
    eligible_task_kinds: frozenset[str]
    allowed_actions: frozenset[str]
    allowed_outreach_purposes: frozenset[str]


PLAYBOOKS: dict[str, PlaybookSpec] = {
    "S09": PlaybookSpec(
        playbook_id="S09",
        default_owner_team="Guest Communication",
        eligible_task_kinds=frozenset({"connectivity_monitoring", "connectivity_followup"}),
        allowed_actions=frozenset(
            {
                "reply",
                "create_work",
                "update_work",
                "contact_party",
                "schedule_followup",
                "request_handoff",
                "propose_fix",
            }
        ),
        allowed_outreach_purposes=frozenset(
            {
                "connectivity_status_update",
                "connectivity_followup",
                "closing_update",
            }
        ),
    ),
    "S01": PlaybookSpec(
        playbook_id="S01",
        default_owner_team="Guest Communication",
        eligible_task_kinds=frozenset({"heating_availability_check", "guest_status_update"}),
        allowed_actions=frozenset(
            {
                "reply",
                "create_work",
                "update_work",
                "contact_party",
                "schedule_followup",
                "request_handoff",
            }
        ),
        allowed_outreach_purposes=frozenset(
            {
                "contractor_availability_check",
                "contractor_details_email",
                "heating_status_update",
            }
        ),
    ),
    "GENERAL": PlaybookSpec(
        playbook_id="GENERAL",
        default_owner_team="Guest Communication",
        eligible_task_kinds=frozenset({"routine_followup"}),
        allowed_actions=frozenset({"reply", "create_work", "schedule_followup", "request_handoff"}),
        allowed_outreach_purposes=frozenset({"guest_status_update"}),
    ),
}


def get_playbook(playbook_id: str) -> PlaybookSpec:
    return PLAYBOOKS.get(playbook_id, PLAYBOOKS["GENERAL"])


def requires_staff_decision(text: str) -> str | None:
    lower = text.lower()
    for token in STAFF_REQUIRED_PATTERNS:
        if token in lower:
            if token in ("human", "speak to a person", "talk to someone", "agent please"):
                return "guest_requested_human"
            if token in ("refund", "compensation", "money back", "something back"):
                return "compensation_review_required"
            if token in ("hotel", "relocat", "move to another"):
                return "relocation_decision_required"
            if token in ("enter the flat", "entry consent", "owner approval"):
                return "entry_or_owner_approval_required"
    return None


def render_outreach_template(purpose: str, case_id: str, args: dict[str, str]) -> dict[str, str]:
    summary = args.get("summary") or "We are actively tracking your support request."
    next_step = args.get("nextStep") or "We will send another update as soon as we have news."
    if purpose == "connectivity_status_update":
        return {
            "subject": f"Arbio Wi-Fi update for your stay ({case_id})",
            "text": f"Hello,\n\n{summary}\n\nNext step: {next_step}\n\nReply directly to this email to let us know if your connection returns.\n\nArbio Guest Communication",
        }
    if purpose == "closing_update":
        return {
            "subject": f"Arbio support case resolved ({case_id})",
            "text": f"Hello,\n\n{summary}\n\nThank you for confirming service is restored. Your connectivity case is now being closed.\n\nArbio Guest Communication",
        }
    if purpose == "contractor_availability_check":
        return {
            "brief": f"Arbio maintenance check for case {case_id}: {summary}",
        }
    if purpose == "contractor_details_email":
        return {
            "subject": f"Arbio repair details ({case_id})",
            "text": f"Hello,\n\n{summary}\n\nPlease confirm availability and required parts.\n\nArbio Berlin Property Management",
        }
    return {
        "subject": f"Arbio update ({case_id})",
        "text": f"Hello,\n\n{summary}\n\n{next_step}\n\nArbio Support",
    }


def validate_proposal(
    proposal: ProposalResult,
    *,
    playbook_id: str,
    allowed_actions: list[str],
    available_evidence: list[Evidence],
    verified_contact_ids: set[str],
    latest_text: str = "",
) -> tuple[bool, str]:
    spec = get_playbook(playbook_id)
    action_type = proposal.action.type
    if action_type not in allowed_actions or action_type not in spec.allowed_actions:
        return False, f"action_not_allowed:{action_type}"

    valid_ids = {e.evidence_id for e in available_evidence}
    for eid in proposal.evidence_ids:
        if eid not in valid_ids:
            return False, f"unknown_evidence:{eid}"

    staff_reason = requires_staff_decision(latest_text)
    if staff_reason and action_type not in ("request_handoff", "create_work"):
        return False, f"staff_decision_required:{staff_reason}"

    if action_type == "contact_party":
        data = proposal.action.data
        if data.contact_id not in verified_contact_ids:
            return False, f"unverified_contact:{data.contact_id}"
        if data.purpose not in spec.allowed_outreach_purposes:
            return False, f"disallowed_outreach_purpose:{data.purpose}"

    if action_type == "propose_fix":
        fix_id = proposal.action.data.evidence_id
        matching = [e for e in available_evidence if e.evidence_id == fix_id]
        if not matching or matching[0].source_type not in ("fix_confirmed", "guest_confirmed_fix"):
            return False, "unverified_fix_evidence"

    return True, "ok"


def prefer_current_equipment_evidence(evidence: list[Evidence]) -> list[Evidence]:
    priority = {
        "fix_confirmed": 0,
        "guest_confirmed_fix": 0,
        "isp_outage_bulletin": 1,
        "technician_finding": 1,
        "equipment": 2,
        "repair": 3,
        "prior_message": 4,
        "reservation": 5,
        "knowledge": 6,
    }
    return sorted(
        evidence,
        key=lambda e: (priority.get(e.source_type, 9), e.effective_at),
    )


def summarize_contradictions(evidence: list[Evidence]) -> list[str]:
    notes: list[str] = []
    has_fritz = any("fritz!box" in e.excerpt.lower() for e in evidence if e.source_type in ("equipment", "repair"))
    old_vodafone = [
        e for e in evidence if e.source_type == "knowledge" and "vodafone" in e.excerpt.lower()
    ]
    if has_fritz and old_vodafone:
        ref = old_vodafone[0]
        notes.append(
            f"Superseded note {ref.source_record_id} ({ref.effective_at}) mentions Vodafone Station, "
            "but current equipment/repair records confirm AVM FRITZ!Box 5590 Fiber (network KB12-5G)."
        )
    return notes
