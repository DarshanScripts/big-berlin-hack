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
	const requests = new Map<string, { fingerprint: string; response: FixtureResponse }>()
	const id = () => 'fixture-' + ++nextId

	function emit(caseId: string, event: EventData) {
		const resumable = event.type !== 'transcript.segment' || event.data.isFinal
		const envelope = { ...event, caseId, eventId: resumable ? id() : null, occurredAt: now() }
		if (resumable) events.push(envelope)
		listeners.get(caseId)?.forEach(listener => listener(envelope))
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
		const [, , area, resource, recordId, operation] = path.split('/')
		const data = body && typeof body === 'object' ? body : {}
		const requestId = 'requestId' in data && typeof data.requestId === 'string' ? data.requestId : undefined
		const fingerprint = JSON.stringify({ path, body })
		const saved = requestId && requests.get(requestId)
		if (saved) return saved.fingerprint === fingerprint ? saved.response : failure(409, 'Request ID conflict.')
		const result = dispatch()
		if (requestId && result.status < 300) requests.set(requestId, { fingerprint, response: structuredClone(result) })
		return result

		function dispatch(): FixtureResponse {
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
				return accepted(200, { items: !mode || (offer.mode === mode && !offer.state) ? [offer] : [], nextCursor: null })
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
			if (method === 'POST' && area === 'ops' && operation === 'actions') return staffAction(item, data)
			return failure(404, 'Fixture route not found.')
		}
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
					'scope' in payload && (payload.scope === 'unit' || payload.scope === 'building'))) {
					return failure(422, 'Supply a title, scope and due time.')
				}
				const workId = id()
				const scopeId = item.workItems[0]?.scopeId ?? item.caseId
				const detail = 'detail' in payload && typeof payload.detail === 'string' ? payload.detail : undefined
				item.workItems.push({
					workId, incidentId: item.caseId, scope: payload.scope, scopeId,
					kind: payload.kind, detail, ownerTeam: item.ownerTeam, status: 'open', dueAt: payload.dueAt, blocking: true,
				})
				item.evidence.push({
					evidenceId: id(), sourceType: 'work_ticket', sourceRecordId: workId, scope: payload.scope, scopeId,
					effectiveAt: now(), excerpt: [payload.kind, detail].filter(Boolean).join(' · '), visibility: 'staff',
				})
				item.nextUpdateAt = payload.dueAt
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
				}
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

	return { handle, subscribe }
}
