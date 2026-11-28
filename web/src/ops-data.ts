import { z } from 'zod'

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
})

export const situationSchema = situationRow.extend({
	brief: z.string(),
	nextAction: z.string().optional(),
	urgency: urgencySchema.optional(),
	briefSource: z.enum(['llm', 'derived']).optional(),
	liveCaseIds: z.array(z.string()).optional(),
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

export const agentChatResponseSchema = z.object({
	reply: z.string(),
	citations: z.array(z.object({
		id: z.string(),
		sourceType: z.string(),
		label: z.string(),
		excerpt: z.string(),
	})),
	suggestedNextStep: z.string().nullish(),
	source: z.enum(['rag_llm', 'rag_derived']),
})

export type Cluster = z.infer<typeof cluster>
export type TimelineIntel = z.infer<typeof timelineIntelSchema>
export type SourceChannel = z.infer<typeof channelSchema>
export type AgentChatResponse = z.infer<typeof agentChatResponseSchema>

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
