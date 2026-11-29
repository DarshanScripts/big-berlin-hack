import type { CallOffer, OpsCase } from '../src/contracts.ts'

export const now = () => new Date().toISOString()
export const next = () => new Date(Date.now() + 30 * 60_000).toISOString()

const evidence = {
	evidenceId: 'evidence-prior-reset', sourceType: 'repair', sourceRecordId: 'S01 prior repair',
	scope: 'unit', scopeId: 'unt-a80ad179fd0b', effectiveAt: now(),
	excerpt: 'The technician reset the heating system. Heat loss returned after the visit.',
	visibility: 'staff',
} satisfies OpsCase['evidence'][number]

export function heatingCase(): OpsCase {
	return {
		caseId: 'case-s01', status: 'open', ownerTeam: 'Guest Communication', nextUpdateAt: next(),
		version: 4, replyOwner: 'assistant',
		messages: [
			{ messageId: 's01-report', direction: 'inbound', channel: 'phone', text: 'The gas boiler is showing error F.28 and the radiators are cold.', occurredAt: now() },
			{ messageId: 's01-reply', direction: 'outbound', channel: 'phone', text: 'I recorded the F.28 fault. Berlin Property Management has an open heating repair.', occurredAt: now() },
		],
		attempts: [{ eventId: 's01-reset', summary: 'Technician reset the heater on the prior visit.', occurredAt: now(), evidenceIds: [evidence.evidenceId] }],
		evidence: [evidence],
		workItems: [{
			workId: 'work-heating', incidentId: 'incident-s01', kind: 'Heating repair', scope: 'unit',
			scopeId: evidence.scopeId, ownerTeam: 'Berlin Property Management', status: 'open', dueAt: next(), blocking: true,
		}],
		communications: [],
		activeCall: heatingOffer(),
		latestSuggestion: null,
	}
}

export function heatingOffer(): CallOffer {
	return {
		callId: 'call-s01', caseId: 'case-s01', mode: 'handoff_pending', version: 7,
		summary: 'Caller reports persistent heat loss after a technician visit and asks for a person.',
		evidenceIds: [evidence.evidenceId],
	}
}

export function connectivityCase(caseId: string, text: string): OpsCase {
	return {
		caseId, status: 'waiting', ownerTeam: 'Guest Communication', nextUpdateAt: next(),
		version: 1, replyOwner: 'assistant',
		messages: [
			{ messageId: caseId + '-report', direction: 'inbound', text, occurredAt: now() },
			{
				messageId: caseId + '-ack', direction: 'outbound', occurredAt: now(),
				text: 'Thanks for trying a reboot. Your unit has a FRITZ!Box 5590 Fiber. We’re checking the outage and will follow up here.',
			},
		],
		attempts: [{ eventId: caseId + '-reboot', summary: 'Guest already rebooted the router.', occurredAt: now(), evidenceIds: [] }],
		evidence: [
			{
				evidenceId: 'evidence-router', sourceType: 'inventory', sourceRecordId: 'ame-5bdcdd085228',
				scope: 'unit', scopeId: 'unt-467bd4d4d64f', effectiveAt: now(),
				excerpt: 'Current router: FRITZ!Box 5590 Fiber. Replacement recorded in repair 31906841.', visibility: 'staff',
			},
		],
		workItems: [{
			workId: caseId + '-monitor', incidentId: caseId, kind: 'Connectivity monitoring', scope: 'unit',
			scopeId: 'unt-467bd4d4d64f', ownerTeam: 'Guest Communication', status: 'waiting', dueAt: next(), blocking: true,
		}],
		communications: [],
		activeCall: null,
		latestSuggestion: null,
	}
}

export function guestProjection({ caseId, status, ownerTeam, nextUpdateAt, messages }: OpsCase) {
	return { caseId, status, ownerTeam, nextUpdateAt, messages }
}
