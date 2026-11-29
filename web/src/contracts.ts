import { z } from 'zod'

const stamp = z.iso.datetime({ offset: true })
export const status = z.enum(['open', 'waiting', 'closed'])
export const workStatus = z.enum(['open', 'waiting', 'done'])
const message = z.object({ messageId: z.string(), direction: z.string(), text: z.string(), occurredAt: stamp, channel: z.enum(['phone', 'email']).nullish() })
export const guestCase = z.object({
	caseId: z.string(), status, ownerTeam: z.string(), nextUpdateAt: stamp.nullable(), messages: z.array(message),
})
export const phoneCode = z.object({
	code: z.string(), dialNumber: z.string().regex(/^\+?[1-9]\d{6,14}$/), expiresAt: stamp,
})
export const turnReceipt = z.object({ eventId: z.string(), caseId: z.string() })
export type GuestCase = z.infer<typeof guestCase>

export const callerContextSummary = z.object({
	guestName: z.string().nullish(),
	reservationId: z.string().nullish(),
	listingName: z.string().nullish(),
	unitId: z.string().nullish(),
	unitName: z.string().nullish(),
	bookingChannel: z.string().nullish(),
	arrivalDate: z.string().nullish(),
	departureDate: z.string().nullish(),
	stayPhase: z.string().nullish(),
	unitNotes: z.string().nullish(),
	problemSummary: z.string(),
	alreadyCovered: z.array(z.string()).default([]),
	equipmentHighlights: z.array(z.string()).default([]),
	priorRepairs: z.array(z.string()).default([]),
	recentAlerts: z.array(z.string()).default([]),
	openWork: z.array(z.string()).default([]),
})
export type CallerContextSummary = z.infer<typeof callerContextSummary>

export const callMode = z.enum(['intake', 'autonomous', 'handoff_pending', 'staff_assist', 'staff_only', 'ended'])
const callIdentity = z.object({ callId: z.string(), caseId: z.string().nullable().optional(), mode: callMode, version: z.number().int() })
export const callState = callIdentity.extend({
	state: z.enum(['ringing', 'connected', 'failed', 'callback', 'ended']).nullish(),
	terminalReason: z.string().nullish(), summary: z.string().optional(), evidenceIds: z.array(z.string()).optional(),
	callerContext: callerContextSummary.nullish(),
})
export const callReceipt = callState
export const callOffer = callState.extend({
	caseId: z.string().nullable(), summary: z.string(), evidenceIds: z.array(z.string()),
})
const evidence = z.object({
	evidenceId: z.string(), sourceType: z.string(), sourceRecordId: z.string(),
	scope: z.string(), scopeId: z.string(), effectiveAt: stamp, excerpt: z.string(), visibility: z.enum(['guest', 'staff']),
})
const work = z.object({
	workId: z.string(), incidentId: z.string(), scope: z.enum(['reservation', 'unit', 'building']),
	scopeId: z.string(), kind: z.string(), ownerTeam: z.string(), status: workStatus, dueAt: stamp, blocking: z.boolean(),
	detail: z.string().nullish(),
})
const communication = z.object({
	communicationId: z.string(), channel: z.enum(['web', 'phone', 'email']), purpose: z.string(), status: z.string(), updatedAt: stamp, text: z.string().nullish(), sentAt: stamp.nullish(), recipient: z.string().nullish(), recipientAddress: z.string().nullish(), providerId: z.string().nullish(),
})
const attempt = z.object({ eventId: z.string(), summary: z.string(), occurredAt: stamp, evidenceIds: z.array(z.string()) })
export const transcriptSegment = z.object({
	segmentId: z.string(), callId: z.string(), speaker: z.enum(['caller', 'staff', 'assistant']),
	sequence: z.number().int(), occurredAt: stamp, text: z.string(), isFinal: z.boolean(),
})
export const suggestion = z.object({
	suggestionId: z.string(), caseId: z.string(), callId: z.string(), basedOnSegmentId: z.string().nullable(),
	summary: z.string(), suggestedReply: z.string(), nextAction: z.string(), evidenceIds: z.array(z.string()), createdAt: stamp,
})
export const caseSummary = guestCase.omit({ messages: true }).extend({
	playbookId: z.string().optional(),
	title: z.string().optional(),
	cluster: z.enum(['arrivals', 'repairs', 'stay', 'bookings']).optional(),
	urgencyScore: z.number().int().optional(),
	priorityScore: z.number().int().optional(),
})
export const opsCase = guestCase.extend({
	version: z.number().int(), replyOwner: z.enum(['assistant', 'staff']).optional(),
	attempts: z.array(attempt), evidence: z.array(evidence), workItems: z.array(work), communications: z.array(communication),
	activeCall: callState.nullable(), latestSuggestion: suggestion.nullable(),
})
export const casePage = z.object({ items: z.array(caseSummary), nextCursor: z.string().nullable() })
export const callPage = z.object({ items: z.array(callOffer), nextCursor: z.string().nullable() })
export const actionReceipt = turnReceipt.extend({
	version: z.number().int(), communicationId: z.string().nullish(), callId: z.string().nullish(),
})
export const opsMetrics = z.object({
	totalCases: z.number().int(),
	eligibleRoutineStarted: z.number().int(),
	autonomousCompleted: z.number().int(),
	automationRate: z.number(),
	handoffCount: z.number().int(),
	handoffRate: z.number(),
	reopenedCount: z.number().int(),
	reopeningRate: z.number(),
	pendingFollowups: z.number().int(),
	stuckJobs: z.array(z.object({ jobId: z.string(), caseId: z.string(), kind: z.string(), createdAt: z.string() })).optional().default([]),
	handoffFailures: z.array(z.object({ callId: z.string(), caseId: z.string().nullable(), reason: z.string() })).optional().default([]),
	inboundReviewCount: z.number().int().optional().default(0),
	consentRecordsCount: z.number().int().optional().default(0),
	outreachAuditCount: z.number().int().optional().default(0),
})
export type OpsMetrics = z.infer<typeof opsMetrics>

const envelope = z.object({ eventId: z.string().nullish(), caseId: z.string(), occurredAt: stamp })
export const staffEvent = z.discriminatedUnion('type', [
	envelope.extend({ type: z.literal('case.updated'), data: z.unknown() }),
	envelope.extend({ type: z.literal('handoff.requested'), data: callOffer }),
	envelope.extend({ type: z.literal('call.state'), data: callState }),
	envelope.extend({ type: z.literal('transcript.segment'), data: transcriptSegment }),
	envelope.extend({ type: z.literal('suggestion.updated'), data: suggestion }),
])

export type OpsCase = z.infer<typeof opsCase>
export type CallOffer = z.infer<typeof callOffer>
export type CallState = z.infer<typeof callState>
export type TranscriptSegment = z.infer<typeof transcriptSegment>
export type Suggestion = z.infer<typeof suggestion>
export type StaffEvent = z.infer<typeof staffEvent>

export type StaffAction =
	| { type: 'take_over'; data: Record<string, never> }
	| { type: 'send_update'; data: { channel: 'web' | 'email'; text: string } }
	| { type: 'contact_party'; data: { contactId: string; channel: 'phone' | 'email'; purpose: string; message: string } }
	| { type: 'record_observation'; data: { kind: string; sourceRef: string; summary: string } }
	| { type: 'update_work'; data: { workId: string; status: z.infer<typeof workStatus>; ownerTeam: string; dueAt: string; evidenceIds: string[]; detail?: string | null } }
	| { type: 'delete_work'; data: { workId: string; reason: string } }
	| { type: 'request_lookup'; data: { callId: string; question: string } }
	| { type: 'create_work'; data: { kind: string; detail?: string; scope: 'reservation' | 'unit' | 'building'; ownerTeam: string; dueAt: string; blocking: boolean; sharedIncidentId?: string } }
	| { type: 'schedule_followup'; data: { dueAt: string; purpose: string } }

export const proposedActionType = z.enum([
	'create_work',
	'update_work',
	'delete_work',
	'send_update',
	'contact_party',
	'record_observation',
	'schedule_followup',
])
export const verifiedContactSummary = z.object({
	email: z.string().nullish(), phone: z.string().nullish(),
	contactId: z.string(),
	channels: z.array(z.enum(['email', 'phone'])),
})
export const proposedStaffAction = z.object({
	proposalId: z.string(),
	title: z.string(),
	rationale: z.string(),
	priority: z.enum(['high', 'medium', 'low']),
	actionType: proposedActionType,
	data: z.record(z.string(), z.unknown()),
	evidenceIds: z.array(z.string()).default([]),
})
export const caseProposalsResponse = z.object({
	caseId: z.string(),
	source: z.enum(['llm', 'derived']),
	summary: z.string(),
	transcriptCount: z.number().int(),
	generatedAt: stamp,
	verifiedContacts: z.array(verifiedContactSummary).default([]),
	proposals: z.array(proposedStaffAction),
})
export type ProposedActionType = z.infer<typeof proposedActionType>
export type VerifiedContactSummary = z.infer<typeof verifiedContactSummary>
export type ProposedStaffAction = z.infer<typeof proposedStaffAction>
export type CaseProposalsResponse = z.infer<typeof caseProposalsResponse>
