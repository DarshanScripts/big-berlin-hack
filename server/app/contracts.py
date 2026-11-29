from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
Status = Literal["open", "waiting", "closed"]
CallMode = Literal["intake", "autonomous", "handoff_pending", "staff_assist", "staff_only", "ended"]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Enroll(Payload):
    token: Key


class GuestTurn(Payload):
    requestId: Key
    text: Text


class GuestReport(GuestTurn):
    issueType: Literal["internet", "heating", "other"]


class Message(Payload):
    messageId: str
    direction: Literal["inbound", "outbound"]
    text: str
    occurredAt: AwareDatetime
    channel: Literal["phone", "email"] | None = Field(default=None, exclude_if=lambda value: value is None)


class CaseSummary(Payload):
    caseId: str
    status: Status
    ownerTeam: str
    nextUpdateAt: AwareDatetime | None


class GuestCase(CaseSummary):
    messages: list[Message]


class Evidence(Payload):
    evidenceId: str
    sourceType: str
    sourceRecordId: str
    scope: str
    scopeId: str
    effectiveAt: AwareDatetime
    excerpt: str
    visibility: Literal["guest", "staff"]


class Attempt(Payload):
    eventId: str
    summary: str
    occurredAt: AwareDatetime
    evidenceIds: list[str]


class WorkItem(Payload):
    workId: str
    incidentId: str
    scope: Literal["reservation", "unit", "building"]
    scopeId: str
    kind: str
    ownerTeam: str
    status: Literal["open", "waiting", "done"]
    dueAt: AwareDatetime
    blocking: bool
    detail: str | None = Field(default=None, exclude_if=lambda value: value is None)


class Communication(Payload):
    recipient: str | None = None
    recipientAddress: str | None = None
    providerId: str | None = None
    sentAt: AwareDatetime | None = Field(default=None, exclude_if=lambda value: value is None)
    text: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    communicationId: str
    channel: Literal["web", "phone", "email"]
    purpose: str
    status: str
    updatedAt: AwareDatetime


class CallerContextSummary(Payload):
    guestName: str | None = None
    reservationId: str | None = None
    listingName: str | None = None
    unitId: str | None = None
    unitName: str | None = None
    bookingChannel: str | None = None
    arrivalDate: str | None = None
    departureDate: str | None = None
    stayPhase: str | None = None
    unitNotes: str | None = None
    problemSummary: str
    alreadyCovered: list[str] = []
    equipmentHighlights: list[str] = []
    priorRepairs: list[str] = []
    recentAlerts: list[str] = []
    openWork: list[str] = []


class CallState(Payload):
    callId: str
    caseId: str | None
    mode: CallMode
    version: int
    state: Literal["ringing", "connected", "failed", "callback", "ended"] | None = None
    terminalReason: str | None = None
    summary: str
    evidenceIds: list[str]
    callerContext: CallerContextSummary | None = Field(default=None, exclude_if=lambda value: value is None)


class TranscriptSegment(Payload):
    segmentId: str
    callId: str
    speaker: Literal["caller", "staff", "assistant"]
    sequence: int
    occurredAt: AwareDatetime
    text: str
    isFinal: bool


class Suggestion(Payload):
    suggestionId: str
    caseId: str
    callId: str
    basedOnSegmentId: str | None
    summary: str
    suggestedReply: str
    nextAction: str
    evidenceIds: list[str]
    createdAt: AwareDatetime


class OpsCase(GuestCase):
    version: int
    replyOwner: Literal["assistant", "staff"]
    attempts: list[Attempt]
    evidence: list[Evidence]
    workItems: list[WorkItem]
    communications: list[Communication]
    activeCall: CallState | None
    latestSuggestion: Suggestion | None


class CaseQueueItem(CaseSummary):
    playbookId: str
    title: str | None = None
    cluster: Literal["arrivals", "repairs", "stay", "bookings"] | None = None
    urgencyScore: int | None = None
    priorityScore: int | None = None


class CasePage(Payload):
    items: list[CaseQueueItem]
    nextCursor: str | None


class CallPage(Payload):
    items: list[CallState]
    nextCursor: str | None


class TurnReceipt(Payload):
    eventId: str
    caseId: str


class ActionReceipt(TurnReceipt):
    version: int
    communicationId: str | None = None
    callId: str | None = None


class Versioned(Payload):
    requestId: Key
    expectedVersion: int = Field(ge=0)


class TakeOver(Versioned):
    type: Literal["take_over"]
    data: Payload


class UpdateMessage(Payload):
    channel: Literal["web", "email"]
    text: Text


class SendUpdate(Versioned):
    type: Literal["send_update"]
    data: UpdateMessage


class Outreach(Payload):
    contactId: Key
    channel: Literal["phone", "email"]
    purpose: Key
    message: Text


class ContactParty(Versioned):
    type: Literal["contact_party"]
    data: Outreach


class Observation(Payload):
    kind: Key
    sourceRef: Key
    summary: Text


class RecordObservation(Versioned):
    type: Literal["record_observation"]
    data: Observation


class WorkChange(Payload):
    workId: Key
    status: Literal["open", "waiting", "done"]
    ownerTeam: Key
    dueAt: AwareDatetime
    evidenceIds: list[Key]
    detail: Text | None = None


class UpdateWork(Versioned):
    type: Literal["update_work"]
    data: WorkChange


class WorkRemoval(Payload):
    workId: Key
    reason: Text


class DeleteWork(Versioned):
    type: Literal["delete_work"]
    data: WorkRemoval


class Lookup(Payload):
    callId: Key
    question: Text


class RequestLookup(Versioned):
    type: Literal["request_lookup"]
    data: Lookup


class NewWork(Payload):
    kind: Key
    detail: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    scope: Literal["reservation", "unit", "building"] = "unit"
    ownerTeam: Key
    dueAt: AwareDatetime
    blocking: bool = True
    sharedIncidentId: Key | None = None


class CreateWork(Versioned):
    type: Literal["create_work"]
    data: NewWork


class FollowupPlan(Payload):
    dueAt: AwareDatetime
    purpose: Key


class ScheduleFollowup(Versioned):
    type: Literal["schedule_followup"]
    data: FollowupPlan


Action = Annotated[
    TakeOver | SendUpdate | ContactParty | RecordObservation | UpdateWork | DeleteWork | RequestLookup | CreateWork | ScheduleFollowup,
    Field(discriminator="type"),
]


class PhoneCodeRequest(Payload):
    caseId: Key | None = None


class PhoneCode(Payload):
    code: str
    dialNumber: str
    expiresAt: AwareDatetime


class AcceptCall(Versioned):
    allowLiveAssist: bool


class EventBase(Payload):
    eventId: str | None
    caseId: str
    occurredAt: AwareDatetime


class CaseUpdated(EventBase):
    type: Literal["case.updated"]
    data: dict


class CallEvent(EventBase):
    type: Literal["handoff.requested", "call.state"]
    data: CallState


class TranscriptEvent(EventBase):
    type: Literal["transcript.segment"]
    data: TranscriptSegment


class SuggestionEvent(EventBase):
    type: Literal["suggestion.updated"]
    data: Suggestion


StaffEvent = Annotated[
    CaseUpdated | CallEvent | TranscriptEvent | SuggestionEvent, Field(discriminator="type")
]

ProposedActionType = Literal[
    "create_work",
    "update_work",
    "delete_work",
    "send_update",
    "contact_party",
    "record_observation",
    "schedule_followup",
]


class ProposalRequest(Payload):
    forceRefresh: bool = False
    instruction: Annotated[str, Field(min_length=1, max_length=1500)] | None = None


class VerifiedContactSummary(Payload):
    email: str | None = None
    phone: str | None = None
    contactId: str
    channels: list[Literal["email", "phone"]]


class ProposedStaffAction(Payload):
    proposalId: Key
    title: Key
    rationale: Text
    priority: Literal["high", "medium", "low"]
    actionType: ProposedActionType
    data: dict
    evidenceIds: list[str] = []


class CaseProposalsResponse(Payload):
    caseId: str
    source: Literal["llm", "derived"]
    summary: str
    transcriptCount: int
    generatedAt: AwareDatetime
    verifiedContacts: list[VerifiedContactSummary] = []
    proposals: list[ProposedStaffAction]
