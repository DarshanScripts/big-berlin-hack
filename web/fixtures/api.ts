import type { CallOffer, OpsCase, StaffEvent, TranscriptSegment } from '../src/contracts.ts'
import { connectivityCase, guestProjection, heatingCase, heatingOffer, now } from './scenarios.ts'

type EventData = StaffEvent extends infer Event ? Event extends StaffEvent ? Pick<Event, 'type' | 'data'> : never : never
type FixtureResponse = { status: number; json?: unknown }
const accepted = (status: number, json?: unknown): FixtureResponse => ({ status, json })
const failure = (status: number, message: string) => accepted(status, { error: { code: 'fixture', message } })

export function createFixtureApi() {
	const cases = new Map<string, OpsCase>([['case-s01', heatingCase()]])
	let offer = heatingOffer()
	let nextId = 0
	const events: StaffEvent[] = []
	const listeners = new Map<string, Set<(event: StaffEvent) => void>>()
	const opsListeners = new Set<() => void>()
	const requests = new Map<string, { fingerprint: string; response: FixtureResponse }>()
	const id = () => 'fixture-' + ++nextId

	function emit(caseId: string, event: EventData) {
		const resumable = event.type !== 'transcript.segment' || event.data.isFinal
		const envelope = { ...event, caseId, eventId: resumable ? id() : null, occurredAt: now() }
		if (resumable) events.push(envelope)
		listeners.get(caseId)?.forEach(listener => listener(envelope))
		if (event.type === 'case.updated' || event.type === 'call.state') opsListeners.forEach(listener => listener())
	}

	function changeCall(update: Partial<CallOffer>) {
		offer = { ...offer, ...update, version: offer.version + 1 }
		const item = cases.get('case-s01')
		if (item) {
			item.activeCall = offer
			if (offer.state === 'connected') item.replyOwner = 'staff'
			item.version++
		}
		emit('case-s01', { type: 'call.state', data: offer })
	}

	function suggest(item: OpsCase, basedOnSegmentId: string | null) {
		const result = {
			suggestionId: id(), caseId: item.caseId, callId: offer.callId, basedOnSegmentId,
			summary: 'The fault returned after the previous reset.',
			suggestedReply: 'I see that the last reset did not hold. I’ll keep the repair open and confirm the next visit.',
			nextAction: 'Ask Berlin Property Management to confirm the replacement part.',
			evidenceIds: ['evidence-prior-reset'], createdAt: now(),
		}
		item.latestSuggestion = result
		emit(item.caseId, { type: 'suggestion.updated', data: result })
	}

	function connect(allowLiveAssist: boolean) {
		if (offer.mode !== 'handoff_pending' || offer.state !== 'ringing') return
		changeCall({ mode: allowLiveAssist ? 'staff_assist' : 'staff_only', state: 'connected' })
		if (!allowLiveAssist) return
		const segment: TranscriptSegment = {
			callId: offer.callId, segmentId: id(), sequence: 1, speaker: 'caller',
			occurredAt: now(), text: 'Is the heating', isFinal: false,
		}
		emit('case-s01', { type: 'transcript.segment', data: segment })
		setTimeout(() => {
			if (offer.mode !== 'staff_assist') return
			const item = cases.get('case-s01')
			if (!item) return
			const final = { ...segment, segmentId: id(), text: 'Is the heating repair still open?', isFinal: true }
			emit('case-s01', { type: 'transcript.segment', data: final })
			emit('case-s01', { type: 'transcript.segment', data: {
				...final, segmentId: id(), sequence: 2, speaker: 'staff',
				text: 'I will check the repair record and confirm the next visit.',
			} })
			suggest(item, final.segmentId)
		}, 550)
	}

	function subscribe(caseId: string, cursor: string | undefined, listener: (event: StaffEvent) => void) {
		if (!cases.has(caseId)) return
		const start = cursor ? events.findIndex(event => event.eventId === cursor && event.caseId === caseId) : -1
		if (cursor && start < 0) return
		events.slice(start + 1).filter(event => event.caseId === caseId).forEach(listener)
		let subscribers = listeners.get(caseId)
		if (!subscribers) { subscribers = new Set(); listeners.set(caseId, subscribers) }
		subscribers.add(listener)
		return () => subscribers.delete(listener)
	}

	function handle(method: string, url: URL, body: unknown): FixtureResponse {
		const path = url.pathname
		const [, , area, resource, recordId, operation, evidenceId, suffix] = path.split('/')
		const data = body && typeof body === 'object' ? body : {}
		const requestId = 'requestId' in data && typeof data.requestId === 'string' ? data.requestId : undefined
		const fingerprint = JSON.stringify({ path, body })
		const saved = requestId && requests.get(requestId)
		if (saved) return saved.fingerprint === fingerprint ? saved.response : failure(409, 'Request ID conflict.')
		const result = dispatch()
		if (requestId && result.status < 300) requests.set(requestId, { fingerprint, response: structuredClone(result) })
		return result

		function dispatch(): FixtureResponse {
			if (method === 'GET' && path === '/api/ops/portfolio') return accepted(200, { units: [], buildings: [], sharedLinks: [] })
			if (method === 'POST' && path === '/api/internal/voice/fixture/reset') {
				const item = heatingCase()
				cases.set(item.caseId, item)
				offer = heatingOffer()
				for (let index = events.length - 1; index >= 0; index--) {
					if (events[index].caseId === item.caseId) events.splice(index, 1)
				}
				opsListeners.forEach(listener => listener())
				return accepted(204)
			}
			if (method === 'POST' && path === '/api/internal/voice/fixture/finish') {
				changeCall({ mode: 'ended', state: 'ended' })
				return accepted(204)
			}
			if (method === 'POST' && path === '/api/session/enroll') return accepted(204)
			if (method === 'POST' && path === '/api/guest/phone-code') return accepted(200, { code: '493821', dialNumber: '+12025550117', expiresAt: new Date(Date.now() + 10 * 60_000).toISOString() })
			if (method === 'POST' && path === '/api/guest/cases') {
				if (!('issueType' in data) || data.issueType !== 'internet') return failure(422, 'This fixture supports Internet and Wi-Fi reports.')
				if (!('text' in data) || typeof data.text !== 'string' || !data.text.trim()) return failure(422, 'Enter a report.')
				const item = connectivityCase('case-s09-' + id(), data.text)
				cases.set(item.caseId, item)
				return accepted(201, guestProjection(item))
			}
			if (method === 'GET' && path === '/api/ops/cases') return accepted(200, {
				items: [...cases.values()].map(item => ({ ...guestProjection(item), playbookId: item.caseId === 'case-s01' ? 'S01' : 'S09' })),
				nextCursor: null,
			})
			if (method === 'GET' && path === '/api/ops/metrics') {
				const all = [...cases.values()]
				return accepted(200, {
					totalCases: all.length,
					eligibleRoutineStarted: all.length,
					autonomousCompleted: all.filter(c => c.status === 'closed').length,
					automationRate: all.length ? all.filter(c => c.status === 'closed').length / all.length : 0,
					handoffCount: 1,
					handoffRate: all.length ? 1 / all.length : 0,
					reopenedCount: 0,
					reopeningRate: 0,
					pendingFollowups: 0,
					stuckJobs: [],
					handoffFailures: [],
					inboundReviewCount: 0,
					consentRecordsCount: 1,
					outreachAuditCount: 0,
				})
			}
			if (method === 'GET' && path === '/api/ops/calls') {
				const mode = url.searchParams.get('mode')
				const s01 = cases.get('case-s01')
				const enriched = s01 ? { ...offer, callerContext: buildContext(s01) } : offer
				return accepted(200, { items: !mode || (offer.mode === mode && !offer.state) ? [enriched] : [], nextCursor: null })
			}
			if (method === 'POST' && path === '/api/ops/agent/chat') {
				const scopeId = 'scopeId' in data && typeof data.scopeId === 'string' ? data.scopeId : undefined
				const question = 'message' in data && typeof data.message === 'string' ? data.message : ''
				return handleAgentChat(scopeId, question)
			}
			if (method === 'POST' && area === 'ops' && resource === 'calls' && recordId === offer.callId) {
				if (!('expectedVersion' in data) || data.expectedVersion !== offer.version) return failure(409, 'Call version changed.')
				if (operation === 'accept' && offer.mode === 'handoff_pending' && !offer.state) {
					changeCall({ state: 'ringing' })
					const allow = 'allowLiveAssist' in data && data.allowLiveAssist === true
					setTimeout(() => connect(allow), 1800)
					return accepted(202, offer)
				}
				if (operation === 'pause-assist' && offer.mode === 'staff_assist') {
					changeCall({ mode: 'staff_only' })
					return accepted(200, offer)
				}
				return failure(409, 'Call is no longer available for that action.')
			}
			const item = recordId ? cases.get(recordId) : undefined
			if (!item || resource !== 'cases') return failure(404, 'Case not found.')
			if (area === 'guest' && item.caseId === 'case-s01') return failure(404, 'Case not found.')
			if (method === 'GET' && !operation) return accepted(200, area === 'guest' ? guestProjection(item) : item)
			if (method === 'GET' && area === 'ops' && operation === 'evidence' && evidenceId && suffix === 'source') {
				const evidence = item.evidence.find(entry => entry.evidenceId === decodeURIComponent(evidenceId))
				if (!evidence) return failure(404, 'Evidence not found.')
				return accepted(200, {
					text: evidence.sourceRecordId + '\n\n' + evidence.excerpt,
					passages: [evidence.excerpt], excerptOnly: false,
				})
			}
			if (method === 'POST' && area === 'guest' && operation === 'turns' && 'text' in data && typeof data.text === 'string') {
				item.messages.push({ messageId: id(), direction: 'inbound', text: data.text, occurredAt: now() })
				if (item.status !== 'closed' && /^(?:the )?(?:internet is working again|service is back|connection is working)[.!]?$/i.test(data.text)) {
					item.evidence.push({
						evidenceId: id(), sourceType: 'guest confirmation', sourceRecordId: item.messages.at(-1)?.messageId ?? id(),
						scope: 'unit', scopeId: 'unt-467bd4d4d64f', effectiveAt: now(), excerpt: data.text, visibility: 'guest',
					})
					item.nextUpdateAt = null
					for (const work of item.workItems) work.status = 'done'
					item.messages.push({
						messageId: id(), direction: 'outbound', occurredAt: now(),
						text: 'You confirmed your connection is back. We’ve finished monitoring and closed your case.',
					})
					item.communications.push({ communicationId: id(), channel: 'web', status: 'posted', purpose: 'Closing update', updatedAt: now() })
					item.status = 'closed'
				}
				item.version++
				emit(item.caseId, { type: 'case.updated', data: {} })
				return accepted(202, { eventId: id(), caseId: item.caseId })
			}
			if (method === 'GET' && area === 'ops' && operation === 'context') return accepted(200, buildContext(item))
			if (method === 'POST' && area === 'ops' && operation === 'proposals') {
				const instruction = 'instruction' in data && typeof data.instruction === 'string' ? data.instruction : ''
				const target = item.workItems.find(work => work.scope !== 'building' && instruction.toLowerCase().includes(work.kind.toLowerCase()))
				if (/^delete\b/i.test(instruction) && target) return accepted(200, {
					caseId: item.caseId, source: 'derived', summary: 'Review this requested deletion.',
					transcriptCount: 0, generatedAt: now(), proposals: [{
						proposalId: 'delete-' + target.workId, priority: 'high', actionType: 'delete_work', title: 'Delete ' + target.kind,
						rationale: instruction, data: { workId: target.workId, reason: instruction },
					}],
				})
				return buildProposals(item)
			}
			if (method === 'POST' && area === 'ops' && operation === 'actions') return staffAction(item, data)
			return failure(404, 'Fixture route not found.')
		}
	}

	function buildContext(item: OpsCase) {
		const isS01 = item.caseId === 'case-s01'
		const inbound = item.messages.filter(m => m.direction === 'inbound')
		const outbound = item.messages.filter(m => m.direction === 'outbound')
		const alreadyCovered: string[] = []
		if (inbound[0]) alreadyCovered.push(`Guest already reported: "${inbound[0].text}"`)
		if (outbound.at(-1)) alreadyCovered.push(`AI assistant already replied: "${outbound.at(-1)?.text}"`)
		if (item.attempts[0]) alreadyCovered.push(`Prior attempt on record: ${item.attempts[0].summary}`)
		return {
			guestName: isS01 ? 'Lukas Weber' : 'Clara Hoffmann',
			reservationId: isS01 ? 'rsv-3eeb36b503f1' : 'rsv-c3c3c18f9dec',
			listingName: isS01 ? 'Kreuzberg Loft HH 3. OG' : 'Kanalblick Studio 1.2',
			unitId: item.workItems[0]?.scopeId ?? (isS01 ? 'unt-a80ad179fd0b' : 'unt-467bd4d4d64f'),
			unitName: isS01 ? 'Kreuzberg Loft HH 3. OG' : 'Kanalblick Studio 1.2',
			bookingChannel: isS01 ? 'Airbnb' : 'Booking.com',
			arrivalDate: isS01 ? '2026-11-26' : '2026-11-21',
			departureDate: isS01 ? '2026-12-01' : '2026-12-03',
			stayPhase: 'during_stay',
			unitNotes: isS01
				? 'Vaillant ecoTEC gas boiler is in the hallway cupboard; spare Rowenta electric heater is in the bedroom closet.'
				: 'FRITZ!Box 5590 Fiber router is behind the hallway cabinet; backup keybox is by the courtyard entrance.',
			problemSummary: isS01
				? 'Heating repair — Gas boiler shows error F.28 and radiators are cold after prior reset.'
				: `Connectivity check — ${inbound.at(-1)?.text ?? 'Internet outage reported.'}`,
			alreadyCovered,
			equipmentHighlights: isS01
				? ['Vaillant ecoTEC plus Gas Boiler', 'Rowenta Electric Heater (bedroom closet)']
				: ['FRITZ!Box 5590 Fiber Router', 'Nuki Smart Lock · battery 82%'],
			priorRepairs: item.attempts.map(a => a.summary),
			recentAlerts: isS01
				? ['Unread email from Heizungstechnik GmbH: Replacement quote for Vaillant ecoTEC (4,380 EUR)']
				: [],
			openWork: item.workItems.map(w => `${w.kind} · ${w.ownerTeam} (${w.status})`),
		}
	}

	function handleAgentChat(scopeId: string | undefined, question: string): FixtureResponse {
		const item = (scopeId ? cases.get(scopeId) : undefined) ?? cases.get('case-s01')
		if (!item) return accepted(200, { reply: 'No case loaded.', citations: [], suggestedNextStep: null, source: 'rag_derived' })
		const ctx = buildContext(item)
		const q = question.toLowerCase()
		if (q.includes('duty') || q.includes('staff') || q.includes('who')) {
			return accepted(200, {
				reply: 'Berlin Property Management and Guest Communication are on shift (07:00–23:00 daily; single on-call phone line overnight). For heating parts, escalate to Berlin Property Management.',
				citations: [{ id: 'person-ops', sourceType: 'people', label: 'Guest Communication', excerpt: 'Shifts 07:00 to 23:00 every day; Berlin Property Management handles heating.' }],
				suggestedNextStep: 'Use AI suggested actions to contact the verified heating contractor or open a Central Ops relocation check.',
				source: 'rag_derived',
			})
		}
		if (q.includes('guest') || q.includes('stay') || q.includes('who is') || q.includes('reservation')) {
			return accepted(200, {
				reply: `Guest is ${ctx.guestName} in ${ctx.unitName} (${ctx.bookingChannel}, ${ctx.arrivalDate} to ${ctx.departureDate}). Issue already reported: ${ctx.problemSummary}`,
				citations: [{ id: 'res-' + ctx.reservationId, sourceType: 'reservation', label: `Guest & stay (${ctx.guestName})`, excerpt: `${ctx.unitName} · ${ctx.arrivalDate} to ${ctx.departureDate}` }],
				suggestedNextStep: 'Skip repeating intake questions and address their latest request directly.',
				source: 'rag_derived',
			})
		}
		if (q.includes('email') || q.includes('repair') || q.includes('quote') || q.includes('prior')) {
			return accepted(200, {
				reply: `${ctx.priorRepairs[0] ?? 'Prior visit logged.'} ${ctx.recentAlerts[0] ?? 'No unread emails on file.'}`,
				citations: item.evidence.slice(0, 2).map(e => ({ id: e.evidenceId, sourceType: e.sourceType, label: e.sourceRecordId, excerpt: e.excerpt })),
				suggestedNextStep: 'Keep the blocking repair open until the contractor confirms part availability.',
				source: 'rag_derived',
			})
		}
		return accepted(200, {
			reply: `${ctx.unitName} records: ${ctx.unitNotes} Equipment: ${ctx.equipmentHighlights.join(', ')}.`,
			citations: [
				{ id: 'unit-' + ctx.unitId, sourceType: 'unit_notes', label: ctx.unitName, excerpt: ctx.unitNotes },
				...item.evidence.slice(0, 1).map(e => ({ id: e.evidenceId, sourceType: e.sourceType, label: e.sourceRecordId, excerpt: e.excerpt })),
			],
			suggestedNextStep: 'Share the verified unit details directly with the caller.',
			source: 'rag_derived',
		})
	}

	function buildProposals(item: OpsCase): FixtureResponse {
		const finalTranscriptCount = events.filter(e => e.caseId === item.caseId && e.type === 'transcript.segment' && e.data.isFinal).length
		const openWork = item.workItems.find(w => w.status !== 'done')
		const evidenceIds = item.evidence.slice(0, 1).map(e => e.evidenceId)
		const twoHours = new Date(Date.now() + 2 * 3600_000).toISOString()
		const oneHour = new Date(Date.now() + 60 * 60_000).toISOString()
		const proposals = item.caseId === 'case-s01' ? [
			...(openWork ? [{
				proposalId: 'prop-s01-wait',
				title: 'Keep Heating repair waiting for part ETA',
				rationale: 'The F.28 boiler fault returned after the prior reset; keep the blocking repair open until part arrival is confirmed.',
				priority: 'high' as const,
				actionType: 'update_work' as const,
				data: {
					workId: openWork.workId,
					status: 'waiting',
					ownerTeam: openWork.ownerTeam,
					dueAt: twoHours,
					evidenceIds,
				},
				evidenceIds,
			}] : []),
			{
				proposalId: 'prop-s01-reloc',
				title: 'Escalate relocation check to Central Ops',
				rationale: 'Prepare a Central Ops relocation check in case the replacement heating part cannot arrive today.',
				priority: 'high' as const,
				actionType: 'create_work' as const,
				data: {
					kind: 'Relocation check',
					detail: 'Guest requested alternative options if boiler F.28 repair takes overnight.',
					scope: 'reservation',
					ownerTeam: 'Central Ops',
					dueAt: twoHours,
					blocking: false,
				},
				evidenceIds,
			},
			{
				proposalId: 'prop-s01-update',
				title: 'Send guest recap in portal',
				rationale: 'Confirm in writing that Berlin Property Management is verifying the part and next technician arrival window.',
				priority: 'medium' as const,
				actionType: 'send_update' as const,
				data: {
					channel: 'web',
					text: 'Thank you for speaking with us. Berlin Property Management is confirming the boiler replacement part ETA and we will update you within 2 hours.',
				},
				evidenceIds,
			},
			{
				proposalId: 'prop-s01-followup',
				title: 'Schedule 60-minute follow-up check',
				rationale: 'Automatic check-in reminder if no contractor ETA arrives first.',
				priority: 'low' as const,
				actionType: 'schedule_followup' as const,
				data: {
					dueAt: oneHour,
					purpose: 'Confirm heating contractor ETA and guest comfort',
				},
				evidenceIds,
			},
		] : [
			{
				proposalId: 'prop-s09-update',
				title: 'Send connectivity update to guest',
				rationale: 'Share the confirmed troubleshooting status and next check-in window.',
				priority: 'medium' as const,
				actionType: 'send_update' as const,
				data: {
					channel: 'web',
					text: 'We checked your apartment router records and are monitoring the line—please reply here if it drops again.',
				},
				evidenceIds,
			},
			{
				proposalId: 'prop-s09-followup',
				title: 'Schedule 60-minute stability check',
				rationale: 'Confirm Wi-Fi stability before closing the case.',
				priority: 'low' as const,
				actionType: 'schedule_followup' as const,
				data: {
					dueAt: oneHour,
					purpose: 'Confirm internet stability with guest',
				},
				evidenceIds,
			},
		]
		return accepted(200, {
			caseId: item.caseId,
			source: 'derived',
			summary: finalTranscriptCount > 0
				? `Analyzed ${finalTranscriptCount} call transcript turn(s). Approve, edit, or dismiss suggested actions below.`
				: 'Suggested next steps prepared from the call brief and case records. Nothing runs until you approve.',
			transcriptCount: finalTranscriptCount,
			generatedAt: now(),
			verifiedContacts: [
				{ contactId: 'contractor-heating', channels: ['email', 'phone'] },
				{ contactId: 'guest', channels: ['phone'] },
			],
			proposals,
		})
	}

	function staffAction(item: OpsCase, data: object) {
		if (!('expectedVersion' in data) || data.expectedVersion !== item.version) return failure(409, 'Case version changed.')
		const payload = 'data' in data && data.data && typeof data.data === 'object' ? data.data : {}
		const type = 'type' in data ? data.type : undefined
		let communicationId: string | undefined
		switch (type) {
			case 'take_over': item.replyOwner = 'staff'; break
			case 'request_lookup': suggest(item, null); break
			case 'create_work': {
				if (!('kind' in payload && typeof payload.kind === 'string' &&
					'dueAt' in payload && typeof payload.dueAt === 'string' &&
					'scope' in payload && (payload.scope === 'unit' || payload.scope === 'building' || payload.scope === 'reservation'))) {
					return failure(422, 'Supply a title, scope and due time.')
				}
				const workId = id()
				const scopeId = item.workItems[0]?.scopeId ?? item.caseId
				const detail = 'detail' in payload && typeof payload.detail === 'string' ? payload.detail : undefined
				const ownerTeam = 'ownerTeam' in payload && typeof payload.ownerTeam === 'string' ? payload.ownerTeam : item.ownerTeam
				const blocking = 'blocking' in payload && typeof payload.blocking === 'boolean' ? payload.blocking : true
				item.workItems.push({
					workId, incidentId: item.caseId, scope: payload.scope, scopeId,
					kind: payload.kind, detail, ownerTeam, status: 'open', dueAt: payload.dueAt, blocking,
				})
				item.evidence.push({
					evidenceId: id(), sourceType: 'work_ticket', sourceRecordId: workId, scope: payload.scope, scopeId,
					effectiveAt: now(), excerpt: [payload.kind, detail].filter(Boolean).join(' · '), visibility: 'staff',
				})
				item.nextUpdateAt = payload.dueAt
				break
			}
			case 'schedule_followup': {
				if ('dueAt' in payload && typeof payload.dueAt === 'string') {
					item.nextUpdateAt = payload.dueAt
				}
				break
			}
			case 'record_observation':
				if ('summary' in payload && typeof payload.summary === 'string') item.evidence.push({
					evidenceId: id(), sourceType: 'staff observation', sourceRecordId: 'sourceRef' in payload ? String(payload.sourceRef) : id(),
					scope: 'unit', scopeId: 'unt-a80ad179fd0b', effectiveAt: now(), excerpt: payload.summary, visibility: 'staff',
				})
				break
			case 'update_work': {
				const work = 'workId' in payload ? item.workItems.find(work => work.workId === payload.workId) : undefined
				if (work && 'status' in payload && (payload.status === 'waiting' || payload.status === 'open' || payload.status === 'done')) {
					work.status = payload.status
					if ('ownerTeam' in payload && typeof payload.ownerTeam === 'string') work.ownerTeam = payload.ownerTeam
					if ('dueAt' in payload && typeof payload.dueAt === 'string') work.dueAt = payload.dueAt
					if ('detail' in payload && (typeof payload.detail === 'string' || payload.detail === null)) work.detail = payload.detail ?? undefined
				}
				break
			}
			case 'delete_work': {
				const workId = 'workId' in payload ? payload.workId : undefined
				const work = item.workItems.find(entry => entry.workId === workId)
				if (!work || work.scope === 'building') return failure(422, 'Select a nonshared ticket.')
				item.workItems = item.workItems.filter(entry => entry !== work)
				break
			}
			case 'send_update':
			case 'contact_party': {
				communicationId = id()
				const channel = 'channel' in payload && (payload.channel === 'phone' || payload.channel === 'email') ? payload.channel : 'web'
				item.communications.push({ communicationId, channel, status: channel === 'web' ? 'posted' : 'queued', purpose: String('purpose' in payload ? payload.purpose : 'Guest update'), updatedAt: now() })
				if (type === 'send_update' && channel === 'web' && 'text' in payload && typeof payload.text === 'string') {
					item.messages.push({ messageId: id(), direction: 'outbound', text: payload.text, occurredAt: now() })
				}
				break
			}
			default: return failure(422, 'Unknown case action.')
		}
		item.version++
		emit(item.caseId, { type: 'case.updated', data: {} })
		return accepted(202, { eventId: id(), caseId: item.caseId, version: item.version, communicationId })
	}

	return { handle, subscribe, subscribeOps(listener: () => void) {
		opsListeners.add(listener)
		return () => opsListeners.delete(listener)
	} }
}
