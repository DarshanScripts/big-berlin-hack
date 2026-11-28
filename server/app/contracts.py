from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field


def to_camel(value: str) -> str:
    parts = value.split("_")
    return parts[0] + "".join(word.capitalize() for word in parts[1:])


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_rfc3339(dt: datetime | str | None) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        parsed = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        str_strip_whitespace=True,
    )


CaseStatus = Literal["open", "waiting", "closed"]
ReplyOwner = Literal["assistant", "staff"]
WorkScope = Literal["reservation", "unit", "building"]
WorkStatus = Literal["open", "waiting", "done"]
Visibility = Literal["guest", "staff"]
Channel = Literal["web", "phone", "email"]
Direction = Literal["inbound", "outbound"]
CallMode = Literal[
    "intake",
    "autonomous",
    "handoff_pending",
    "staff_assist",
    "staff_only",
    "ended",
]
Speaker = Literal["caller", "staff", "assistant"]
SseEventType = Literal[
    "case.updated",
    "handoff.requested",
    "call.state",
    "transcript.segment",
    "suggestion.updated",
]


class ErrorDetail(CamelModel):
    code: str
    message: str


class ErrorResponse(CamelModel):
    error: ErrorDetail


class CaseRecord(CamelModel):
    case_id: str
    org_id: str
    reservation_id: str
    unit_id: str
    playbook_id: str
    status: CaseStatus
    reply_owner: ReplyOwner
    owner_team: str
    next_update_at: str
    version: int
    fix_evidence_id: str | None = None
    closing_communication_id: str | None = None


class WorkItem(CamelModel):
    work_id: str
    incident_id: str
    scope: WorkScope
    scope_id: str
    kind: str
    owner_team: str
    status: WorkStatus
    due_at: str
    blocking: bool = True


class CaseEvent(CamelModel):
    event_id: str
    case_id: str
    source_key: str
    occurred_at: str
    actor: str
    visibility: Visibility
    kind: str
    data: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)


class Evidence(CamelModel):
    evidence_id: str
    source_type: str
    source_record_id: str
    scope: str
    scope_id: str
    effective_at: str
    excerpt: str
    visibility: Visibility = "staff"


class Communication(CamelModel):
    communication_id: str
    case_id: str
    channel: Channel
    direction: Direction
    contact_id: str
    purpose: str
    status: str
    provider_id: str | None = None
    update_conveyed: bool = False
    created_at: str
    updated_at: str


class LegConsent(CamelModel):
    transcription: bool = False
    live_assist: bool = False
    recorded_at: str | None = None
    actor: str | None = None


class CallRecord(CamelModel):
    call_id: str
    case_id: str | None = None
    verified_reservation_id: str | None = None
    assigned_team: str
    version: int
    mode: CallMode
    staff_id: str | None = None
    external_leg_uuid: str | None = None
    staff_leg_uuid: str | None = None
    consent: dict[str, LegConsent] = Field(default_factory=dict)
    terminal_reason: str | None = None


class TranscriptSegment(CamelModel):
    segment_id: str
    call_id: str
    speaker: Speaker
    sequence: int
    occurred_at: str
    text: str
    is_final: bool


class Suggestion(CamelModel):
    suggestion_id: str
    case_id: str
    call_id: str
    based_on_segment_id: str | None = None
    summary: str
    suggested_reply: str
    next_action: str
    evidence_ids: list[str] = Field(default_factory=list)
    created_at: str


class EnrollRequest(CamelModel):
    token: str = Field(min_length=12, max_length=256)


class SessionIdentity(CamelModel):
    role: Literal["guest", "staff"]
    org_id: str
    reservation_id: str | None = None
    staff_id: str | None = None
    team: str | None = None


class CreateGuestCaseRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    issue_type: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=4000)


class GuestMessage(CamelModel):
    message_id: str
    direction: Direction
    text: str
    occurred_at: str


class GuestCase(CamelModel):
    case_id: str
    status: CaseStatus
    owner_team: str
    next_update_at: str
    messages: list[GuestMessage] = Field(default_factory=list)


class GuestTurnRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=4000)


class GuestTurnResponse(CamelModel):
    event_id: str
    case_id: str


class PhoneCodeRequest(CamelModel):
    case_id: str | None = None


class PhoneCodeResponse(CamelModel):
    code: str
    dial_number: str
    expires_at: str


class OpsCaseSummary(CamelModel):
    case_id: str
    reservation_id: str
    unit_id: str
    playbook_id: str
    status: CaseStatus
    reply_owner: ReplyOwner
    owner_team: str
    next_update_at: str
    overdue: bool
    version: int


class OpsCaseListResponse(CamelModel):
    items: list[OpsCaseSummary]
    next_cursor: str | None = None


class OpsCallOffer(CamelModel):
    call_id: str
    case_id: str | None = None
    version: int
    mode: CallMode
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)


class OpsCallListResponse(CamelModel):
    items: list[OpsCallOffer]
    next_cursor: str | None = None


class AcceptCallRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    allow_live_assist: bool


class AcceptCallResponse(CamelModel):
    call_id: str
    case_id: str | None = None
    mode: CallMode
    version: int


class PauseAssistRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)


class PauseAssistResponse(CamelModel):
    call_id: str
    mode: CallMode
    version: int


class AttemptSummary(CamelModel):
    event_id: str
    occurred_at: str
    actor: str
    kind: str
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)


class OpsCase(GuestCase):
    org_id: str
    reservation_id: str
    unit_id: str
    playbook_id: str
    reply_owner: ReplyOwner
    fix_evidence_id: str | None = None
    closing_communication_id: str | None = None
    version: int
    attempts: list[AttemptSummary] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    work_items: list[WorkItem] = Field(default_factory=list)
    communications: list[Communication] = Field(default_factory=list)
    active_call: CallRecord | None = None
    latest_suggestion: Suggestion | None = None


class TakeOverActionData(CamelModel):
    pass


class SendUpdateActionData(CamelModel):
    channel: Literal["web", "email"]
    text: str = Field(min_length=1, max_length=4000)


class ContactPartyActionData(CamelModel):
    contact_id: str = Field(min_length=1, max_length=128)
    channel: Literal["phone", "email"]
    purpose: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=4000)


class RecordObservationActionData(CamelModel):
    kind: str = Field(min_length=1, max_length=64)
    source_ref: str = Field(min_length=1, max_length=256)
    summary: str = Field(min_length=1, max_length=2000)


class UpdateWorkActionData(CamelModel):
    work_id: str = Field(min_length=1, max_length=128)
    status: WorkStatus
    owner_team: str = Field(min_length=1, max_length=128)
    due_at: str
    evidence_ids: list[str] = Field(default_factory=list)


class RequestLookupActionData(CamelModel):
    call_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=1000)


class TakeOverActionRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    type: Literal["take_over"]
    data: TakeOverActionData = Field(default_factory=TakeOverActionData)


class SendUpdateActionRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    type: Literal["send_update"]
    data: SendUpdateActionData


class ContactPartyActionRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    type: Literal["contact_party"]
    data: ContactPartyActionData


class RecordObservationActionRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    type: Literal["record_observation"]
    data: RecordObservationActionData


class UpdateWorkActionRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    type: Literal["update_work"]
    data: UpdateWorkActionData


class RequestLookupActionRequest(CamelModel):
    request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    type: Literal["request_lookup"]
    data: RequestLookupActionData


StaffActionRequest = Annotated[
    Union[
        TakeOverActionRequest,
        SendUpdateActionRequest,
        ContactPartyActionRequest,
        RecordObservationActionRequest,
        UpdateWorkActionRequest,
        RequestLookupActionRequest,
    ],
    Field(discriminator="type"),
]


class StaffActionResponse(CamelModel):
    event_id: str
    case_id: str
    version: int
    communication_id: str | None = None
    call_id: str | None = None


class SseEventEnvelope(CamelModel):
    event_id: str | None = None
    type: SseEventType
    case_id: str
    occurred_at: str
    data: dict[str, Any]


class ReplyProposalData(CamelModel):
    channel: Literal["web", "phone"]


class CreateWorkProposalData(CamelModel):
    kind: str
    scope: WorkScope
    scope_id: str
    owner_team: str
    due_at: str
    blocking: bool = True


class UpdateWorkProposalData(CamelModel):
    work_id: str
    status: WorkStatus
    due_at: str


class ContactPartyProposalData(CamelModel):
    contact_id: str
    channel: Literal["phone", "email"]
    purpose: str
    template_args: dict[str, str] = Field(default_factory=dict)


class ScheduleFollowupProposalData(CamelModel):
    due_at: str
    purpose: str


class RequestHandoffProposalData(CamelModel):
    reason: str


class ProposeFixProposalData(CamelModel):
    evidence_id: str


class ReplyProposalAction(CamelModel):
    type: Literal["reply"]
    data: ReplyProposalData


class CreateWorkProposalAction(CamelModel):
    type: Literal["create_work"]
    data: CreateWorkProposalData


class UpdateWorkProposalAction(CamelModel):
    type: Literal["update_work"]
    data: UpdateWorkProposalData


class ContactPartyProposalAction(CamelModel):
    type: Literal["contact_party"]
    data: ContactPartyProposalData


class ScheduleFollowupProposalAction(CamelModel):
    type: Literal["schedule_followup"]
    data: ScheduleFollowupProposalData


class RequestHandoffProposalAction(CamelModel):
    type: Literal["request_handoff"]
    data: RequestHandoffProposalData


class ProposeFixProposalAction(CamelModel):
    type: Literal["propose_fix"]
    data: ProposeFixProposalData


ProposalAction = Annotated[
    Union[
        ReplyProposalAction,
        CreateWorkProposalAction,
        UpdateWorkProposalAction,
        ContactPartyProposalAction,
        ScheduleFollowupProposalAction,
        RequestHandoffProposalAction,
        ProposeFixProposalAction,
    ],
    Field(discriminator="type"),
]


class ProposalResult(CamelModel):
    reply_draft: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    action: ProposalAction
    handoff_reason: str | None = None


class AutomationMetrics(CamelModel):
    eligible_tasks_started: int
    autonomous_completed: int
    automation_rate: float
    total_cases: int
    handoff_cases: int
    handoff_rate: float
    reopened_cases: int
    reopening_rate: float
    window_start: str
    window_end: str
