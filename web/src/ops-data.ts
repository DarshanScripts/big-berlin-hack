import { z } from 'zod'
import { proposedStaffAction } from './contracts'

export const clusters = [
	{ id: 'arrivals', label: 'Arrivals & access', shape: '▲' },
	{ id: 'repairs', label: 'Repairs & utilities', shape: '●' },
	{ id: 'stay', label: 'Stay & guest care', shape: '■' },
	{ id: 'bookings', label: 'Bookings & changes', shape: '×' },
] as const

export const cluster = z.enum(['arrivals', 'repairs', 'stay', 'bookings'])
export const channelSchema = z.enum(['gmail', 'call', 'transcript', 'chat', 'repair', 'suggestion', 'reservation', 'update'])
export const eventStateSchema = z.enum(['critical', 'assigned', 'completed'])
export const urgencySchema = z.enum(['critical', 'assigned', 'resolved'])

export const situationRow = z.object({
	id: z.string(),
	title: z.string(),
	cluster,
	units: z.array(z.string()),
	snapshotAt: z.iso.datetime({ offset: true }),
	liveCaseCount: z.number().int().optional(),
	urgencyScore: z.number().int().optional(),
	priorityScore: z.number().int().optional(),
	urgentCount: z.number().int().optional(),
	ongoingCount: z.number().int().optional(),
})

export const relatedSituationSchema = z.object({
	id: z.string(),
	title: z.string(),
	cluster,
})

export const situationSchema = situationRow.extend({
	brief: z.string(),
	nextAction: z.string().optional(),
	urgency: urgencySchema.optional(),
	briefSource: z.enum(['llm', 'derived']).optional(),
	liveCaseIds: z.array(z.string()).optional(),
	unitIds: z.array(z.string()).default([]),
	relatedSituations: z.array(relatedSituationSchema).default([]),
	events: z.array(z.object({
		id: z.string(),
		kind: z.enum(['case', 'message', 'call', 'transcript', 'repair', 'update', 'suggestion', 'reservation']),
		timestamp: z.iso.datetime({ offset: true }),
		title: z.string(),
		detail: z.string(),
		channel: channelSchema.optional(),
		sourceLabel: z.string().optional(),
		state: eventStateSchema.optional(),
		snap: z.string().optional(),
		situationId: z.string().nullish(),
		situationTitle: z.string().nullish(),
	})),
})

export const timelineIntelSchema = z.object({
	brief: z.string(),
	nextAction: z.string(),
	urgency: urgencySchema,
	source: z.enum(['llm', 'derived']),
	events: z.record(z.string(), z.object({
		snap: z.string(),
		state: eventStateSchema,
		channel: channelSchema,
	})),
})

export const citationDocumentSchema = z.object({
	text: z.string(),
	passages: z.array(z.string()),
	excerptOnly: z.boolean(),
})
export type CitationDocument = z.infer<typeof citationDocumentSchema>

export const agentChatResponseSchema = z.object({
	reply: z.string(),
	citations: z.array(z.object({
		id: z.string(),
		sourceType: z.string(),
		label: z.string(),
		excerpt: z.string(),
		document: citationDocumentSchema.nullish(),
		occurredAt: z.string().nullish(),
	})),
	suggestedNextStep: z.string().nullish(),
	ticketDraft: z.object({
		caseId: z.string(),
		caseLabel: z.string(),
		caseVersion: z.number().int(),
		newUnitId: z.string().nullish(),
		proposal: proposedStaffAction,
	}).nullish(),
	source: z.enum(['rag_llm', 'rag_derived']),
})

export const portfolioSituationSchema = z.object({
	id: z.string(),
	title: z.string(),
	cluster,
	urgencyScore: z.number().int(),
	priorityScore: z.number().int(),
	urgentCount: z.number().int(),
	ongoingCount: z.number().int(),
	brief: z.string(),
	nextAction: z.string(),
})

export const portfolioUnitSchema = z.object({
	unitId: z.string(),
	unitName: z.string(),
	aptCode: z.string(),
	city: z.string(),
	propertyName: z.string(),
	buildingWing: z.string(),
	address: z.string().default(''),
	floorLocation: z.string().default(''),
	maxOccupancy: z.number().int().nullish(),
	maxPetsAllowed: z.number().int().nullish(),
	propertyNotes: z.string(),
	buildingNotes: z.string(),
	unitNotes: z.string(),
	urgencyScore: z.number().int(),
	priorityScore: z.number().int(),
	urgentCount: z.number().int(),
	ongoingCount: z.number().int(),
	liveCaseCount: z.number().int(),
	lock: z.object({
		name: z.string(),
		batteryLevel: z.number().int().nullish(),
		lockState: z.string().nullish(),
		critical: z.boolean(),
	}).nullish(),
	unreadEmails: z.array(z.object({
		id: z.string(),
		subject: z.string(),
		fromName: z.string(),
		shared: z.boolean(),
	})),
	conflicts: z.array(z.string()),
	equipmentCount: z.number().int(),
	situations: z.array(portfolioSituationSchema),
})

export const portfolioBuildingSchema = z.object({
	buildingId: z.string(),
	propertyName: z.string(),
	address: z.string(),
	shortAddress: z.string(),
	city: z.string(),
	district: z.string(),
	lat: z.number(),
	lng: z.number(),
	urgencyScore: z.number().int(),
	priorityScore: z.number().int(),
	urgentCount: z.number().int(),
	ongoingCount: z.number().int(),
	unitIds: z.array(z.string()),
	unitCount: z.number().int(),
	criticalLockCount: z.number().int(),
	conflictCount: z.number().int(),
	unreadEmailCount: z.number().int(),
	ownerNotes: z.string(),
})

export const portfolioSharedLinkSchema = z.object({
	id: z.string(),
	fromUnitId: z.string(),
	toUnitId: z.string(),
	label: z.string(),
	kind: z.enum(['email', 'building']),
})

export const portfolioResponseSchema = z.object({
	units: z.array(portfolioUnitSchema),
	sharedLinks: z.array(portfolioSharedLinkSchema),
	buildings: z.array(portfolioBuildingSchema).default([]),
})

export type Cluster = z.infer<typeof cluster>
export type TimelineIntel = z.infer<typeof timelineIntelSchema>
export type SourceChannel = z.infer<typeof channelSchema>
export type AgentChatResponse = z.infer<typeof agentChatResponseSchema>
export type PortfolioUnit = z.infer<typeof portfolioUnitSchema>
export type PortfolioBuilding = z.infer<typeof portfolioBuildingSchema>
export type PortfolioSharedLink = z.infer<typeof portfolioSharedLinkSchema>
export type PortfolioResponse = z.infer<typeof portfolioResponseSchema>
export type UrgencyRegion = 'critical' | 'elevated' | 'routine'

export function classifyUnitRegion(unit: Pick<PortfolioUnit, 'urgencyScore'>): UrgencyRegion {
	if (unit.urgencyScore >= 64) return 'critical'
	if (unit.urgencyScore >= 50) return 'elevated'
	return 'routine'
}

export function channelLabel(channel: SourceChannel): string {
	switch (channel) {
		case 'gmail': return 'Gmail'
		case 'call': return 'Voice call'
		case 'transcript': return 'Call transcript'
		case 'chat': return 'Chat message'
		case 'repair': return 'Repair ticket'
		case 'suggestion': return 'AI copilot'
		case 'reservation': return 'Stay record'
		case 'update': return 'Update'
	}
}
