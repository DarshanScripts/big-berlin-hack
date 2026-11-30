import { EvidenceCitationSource } from './citation-source'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { opsApi } from './api'
import type { CallOffer, CallerContextSummary, OpsCase, ProposedActionType, Suggestion, TranscriptSegment } from './contracts'
import { CaseFacts, Conversation, PageTitle } from './shared'
import { errorText, formatTime, usePoll } from './hooks'
import { CallControls } from './staff-call'
import { StaffActions } from './staff-actions'
import { AiActionProposals } from './staff-proposals'
import { useStaffCase } from './staff-live'
import type { LiveSection } from './staff-live'
import { OpsBoard } from './ops-board'
import { OpsSituation } from './ops-situation'
import { CaseTimeline } from './case-timeline'
import type { TimelineEvent } from './case-timeline'
import type { TimelineIntel } from './ops-data'
import { CopilotRail } from './copilot-rail'

const caseHref = (id: string) => '/ops/cases/' + encodeURIComponent(id)
const allCalls = () => opsApi.calls()
const loadMetrics = () => opsApi.metrics()

const midCallPrompts = [
	{ label: 'Guest & stay', question: 'Who is the guest, what are their stay dates, booking channel, and unit?' },
	{ label: 'Equipment & access', question: 'What equipment, router/boiler model, smart lock status, and unit notes are on file?' },
	{ label: 'Repairs & emails', question: 'What prior repairs, technician findings, or unread emails exist for this apartment?' },
	{ label: 'Who is on duty?', question: 'Which staff members or teams are on duty and available to help or escalate?' },
]

function OfferCard({ offer, update }: { offer: CallOffer; update: (offer: CallOffer) => void }) {
	const [fresh, setFresh] = useState<CallOffer>()
	const [unavailable, setUnavailable] = useState(false)
	const refresh = useCallback(async () => {
		const queue = await opsApi.calls()
		const latest = queue.items.find(item => item.callId === offer.callId)
		if (latest) setFresh(latest)
		else setUnavailable(true)
	}, [offer.callId])
	const latest = fresh && fresh.version >= offer.version ? fresh : offer
	const ctx = latest.callerContext
	return <article className="offer">
		<div className="offer-head">
			<h3>{offer.caseId ? 'Verified caller' : 'Unverified caller'}{ctx?.guestName ? ' · ' + ctx.guestName : ''}</h3>
			{ctx?.bookingChannel && <span className="badge">{ctx.bookingChannel}</span>}
		</div>
		{ctx && <div className="offer-context">
			<div className="context-pills">
				{ctx.unitName && <span className="context-pill">{ctx.unitName}</span>}
				{ctx.arrivalDate && ctx.departureDate && <span className="context-pill">{ctx.arrivalDate} → {ctx.departureDate}</span>}
				{ctx.reservationId && <span className="context-pill mono">{ctx.reservationId}</span>}
			</div>
			<p className="offer-problem"><strong>Problem:</strong> {ctx.problemSummary}</p>
			{ctx.alreadyCovered.length > 0 && <div className="offer-covered">
				<span className="context-label">Already covered by AI (don&apos;t repeat)</span>
				<ul>{ctx.alreadyCovered.slice(0, 2).map((line, idx) => <li key={idx}>{line}</li>)}</ul>
			</div>}
		</div>}
		<p className="muted">{offer.summary}</p>
		{offer.evidenceIds.length > 0 && <p className="muted">Sources: {offer.evidenceIds.join(', ')}</p>}
		{unavailable ? <p role="status">This offer is no longer available.</p>
			: <CallControls call={latest} onResult={call => update({ ...latest, ...call, caseId: latest.caseId, callerContext: latest.callerContext })} refresh={refresh} />}
		{offer.caseId && <a className="back" href={caseHref(offer.caseId)}>Open case workspace</a>}
	</article>
}

function StaffQueue() {
	const [cursor, setCursor] = useState<string>()
	const loadCases = useCallback(() => opsApi.cases(cursor), [cursor])
	const cases = usePoll(loadCases, 5000)
	const [callCursor, setCallCursor] = useState<string>()
	const loadPending = useCallback(() => opsApi.calls('handoff_pending', callCursor), [callCursor])
	const pending = usePoll(loadPending, 2000)
	const calls = usePoll(allCalls, 2000)
	const metrics = usePoll(loadMetrics, 10000)
	const [accepted, setAccepted] = useState<CallOffer[]>([])
	const tracked = new Map(accepted.map(offer => [offer.callId, offer]))
	for (const pendingOffer of pending.data?.items ?? []) {
		const existing = tracked.get(pendingOffer.callId)
		if (!existing || pendingOffer.version > existing.version) tracked.set(pendingOffer.callId, pendingOffer)
	}
	for (const current of calls.data?.items ?? []) {
		const existing = tracked.get(current.callId)
		if (existing && (current.version > existing.version || (current.version === existing.version && current.state))) {
			tracked.set(current.callId, current)
		}
	}
	const offers = [...tracked.values()]
	const [now, setNow] = useState(Date.now)
	useEffect(() => {
		const timer = setInterval(() => setNow(Date.now()), 5000)
		return () => clearInterval(timer)
	}, [])
	const sorted = useMemo(() => [...cases.data?.items ?? []].sort((a, b) => {
		const date = (item: typeof a) => item.status === 'closed' || !item.nextUpdateAt ? Infinity : Date.parse(item.nextUpdateAt)
		return date(a) - date(b)
	}), [cases.data])

	return <div className="overview-cockpit">
		<div className="cockpit-bar">
			<PageTitle focus={false}>Case queue & handoffs</PageTitle>
			<a className="text-link" href="/ops">Case overview</a>
		</div>
		{metrics.data && <section className="card" aria-label="Operations metrics">
			<div className="inline" style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.75rem' }}>
				<span><strong>Automation:</strong> {Math.round(metrics.data.automationRate * 100)}% ({metrics.data.autonomousCompleted}/{metrics.data.eligibleRoutineStarted})</span>
				<span><strong>Handoffs:</strong> {Math.round(metrics.data.handoffRate * 100)}% ({metrics.data.handoffCount})</span>
				<span><strong>Reopened:</strong> {Math.round(metrics.data.reopeningRate * 100)}% ({metrics.data.reopenedCount})</span>
				<span><strong>Follow-ups queued:</strong> {metrics.data.pendingFollowups}</span>
				<span><strong>Stuck jobs:</strong> {metrics.data.stuckJobs.length}</span>
				<span><strong>Callback alerts:</strong> {metrics.data.handoffFailures.length}</span>
				{metrics.data.inboundReviewCount > 0 && <span className="badge waiting">Mail review: {metrics.data.inboundReviewCount}</span>}
			</div>
		</section>}
		<div className="desk-grid compact-grid">
			<section className="card">
				<h2>Case queue</h2>
				{cases.error && <p role="alert">{cases.error}</p>}
				{cases.data ? sorted.length ? <ul className="records">
					{sorted.map(item => <li key={item.caseId}>
						<a className="case-link" href={caseHref(item.caseId)}><strong>{item.title ?? (item.playbookId === 'S09' ? 'Internet connectivity' : item.playbookId === 'S01' ? 'Heating repair' : item.caseId)}</strong>
							<span className={'badge ' + item.status}>{item.status}</span></a>
						<p>{item.ownerTeam}</p>
						{item.nextUpdateAt && <p className="muted">{item.status !== 'closed' && Date.parse(item.nextUpdateAt) < now ? 'Overdue' : 'Next update'} · {formatTime(item.nextUpdateAt)}</p>}
					</li>)}
				</ul> : <p>No cases found.</p> : !cases.error && <p role="status">Loading cases…</p>}
				<div className="inline">
					{cursor && <button className="secondary" onClick={() => setCursor(undefined)}>First page</button>}
					{cases.data?.nextCursor && <button className="secondary" onClick={() => setCursor(cases.data?.nextCursor ?? undefined)}>Next page</button>}
				</div>
			</section>
			<section className="card">
				<h2>Pending handoffs</h2>
				{(pending.error || calls.error) && <p role="alert">{pending.error || calls.error}</p>}
				{offers.map(offer => <OfferCard key={offer.callId} offer={offer} update={value => setAccepted(items => [...items.filter(item => item.callId !== value.callId), value])} />)}
				{offers.length === 0 && !pending.error && <p role="status">{pending.data ? 'No pending handoffs.' : 'Loading handoffs…'}</p>}
				<div className="inline">
					{callCursor && <button className="secondary" onClick={() => setCallCursor(undefined)}>First handoff page</button>}
					{pending.data?.nextCursor && <button className="secondary" onClick={() => setCallCursor(pending.data?.nextCursor ?? undefined)}>Next handoff page</button>}
				</div>
			</section>
		</div>
	</div>
}

function Sources({ ids, evidence, caseId }: { ids: string[]; evidence: OpsCase['evidence']; caseId: string }) {
	return <ul className="sources">{ids.map(id => <li key={id}>
		<EvidenceCitationSource caseId={caseId} id={id} records={evidence} />
	</li>)}</ul>
}

function UpdatedTag({ active }: { active?: boolean }) {
	if (!active) return null
	return <span className="updated-pill"><span className="live-dot" />Updated</span>
}

function CaseRecords({
	item,
	isHighlighted,
	freshIds,
}: {
	item: OpsCase
	isHighlighted: (section: LiveSection) => boolean
	freshIds: { work: string[]; evidence: string[]; communications: string[] }
}) {
	return <div className="compact-records-grid">
		<section className="card">
			<div className="card-head">
				<h2>Attempted fixes</h2>
			</div>
			{item.attempts.length === 0 && <p className="muted">No fixes recorded.</p>}
			<ul className="records">{item.attempts.map(attempt => <li key={attempt.eventId}>
				<p>{attempt.summary}</p><time className="muted" dateTime={attempt.occurredAt}>{formatTime(attempt.occurredAt)}</time>
				<Sources ids={attempt.evidenceIds} evidence={item.evidence} caseId={item.caseId} />
			</li>)}</ul>
		</section>
		<section className={'card' + (isHighlighted('work') ? ' live-updated' : '')} id="work-items">
			<div className="card-head">
				<h2>Work items</h2>
				<UpdatedTag active={isHighlighted('work')} />
			</div>
			{item.workItems.length === 0 && <p className="muted">No work assigned.</p>}
			<ul className="records">{item.workItems.map(work => <li key={work.workId} className={freshIds.work.includes(work.workId) ? 'item-fresh' : ''}>
				<div className="case-link"><strong>{work.kind}</strong><span className={'badge ' + work.status}>{work.status}</span></div>
				{work.detail && <p>{work.detail}</p>}
				<p>{work.ownerTeam} · {work.blocking ? 'Blocks closure' : 'Follow-up work'}</p><p className="muted">Due {formatTime(work.dueAt)}</p>
			</li>)}</ul>
		</section>
		<section className={'card' + (isHighlighted('evidence') ? ' live-updated' : '')} id="case-evidence">
			<div className="card-head">
				<h2>Evidence</h2>
				<UpdatedTag active={isHighlighted('evidence')} />
			</div>
			{item.evidence.length === 0 && <p className="muted">No evidence recorded.</p>}
			<ul className="records">{item.evidence.map(source => <li
				key={source.evidenceId}
				id={'source-' + encodeURIComponent(source.evidenceId)}
				tabIndex={-1}
				className={freshIds.evidence.includes(source.evidenceId) ? 'item-fresh' : ''}
			>
				<strong>{source.sourceRecordId}</strong><p>{source.excerpt}</p><p className="muted">{source.sourceType} · {formatTime(source.effectiveAt)}</p>
			</li>)}</ul>
		</section>
		<section className={'card' + (isHighlighted('communications') ? ' live-updated' : '')} id="case-communications">
			<div className="card-head">
				<h2>Communications</h2>
				<UpdatedTag active={isHighlighted('communications')} />
			</div>
			{item.communications.length === 0 && <p className="muted">No communications recorded.</p>}
			<ul className="records">{item.communications.map(comms => <li
				key={comms.communicationId}
				className={freshIds.communications.includes(comms.communicationId) ? 'item-fresh' : ''}
			>
				<div className="case-link"><strong>{comms.purpose}</strong><span className="badge">{comms.status}</span></div>
				<p className="muted">{comms.channel} · {formatTime(comms.updatedAt)}</p>
			</li>)}</ul>
		</section>
	</div>
}

function LiveNotes({
	segments,
	suggestion,
	evidence,
	transcriptUpdated,
	suggestionUpdated,
	freshSegmentIds,
}: {
	segments: TranscriptSegment[]
	suggestion?: Suggestion
	evidence: OpsCase['evidence']
	transcriptUpdated?: boolean
	suggestionUpdated?: boolean
	freshSegmentIds: string[]
}) {
	const transcriptListRef = useRef<HTMLOListElement>(null)
	const lastSegmentText = segments.at(-1)?.text ?? ''
	useEffect(() => {
		const el = transcriptListRef.current
		if (el) el.scrollTop = el.scrollHeight
	}, [segments.length, lastSegmentText])

	return <>
		<section className={'card compact-card' + (transcriptUpdated ? ' live-updated' : '')} id="call-transcript">
			<div className="card-head">
				<h2>Call transcript</h2>
				<UpdatedTag active={transcriptUpdated} />
			</div>
			{segments.length === 0 && <p className="muted">No captions yet.</p>}
			<ol aria-label="Call transcript" className="records transcript-scroll" ref={transcriptListRef}>
				{segments.map(segment => <li
					key={segment.sequence}
					className={(segment.isFinal ? '' : 'muted') + (freshSegmentIds.includes(segment.segmentId) ? ' item-fresh' : '')}
				>
					<strong className="speaker">{segment.speaker}</strong>{!segment.isFinal && <span> · Interim</span>}
					<p>{segment.text}</p>
				</li>)}
			</ol>
		</section>
		<section className={'card compact-card' + (suggestionUpdated ? ' live-updated' : '')} id="private-suggestion">
			<div className="card-head">
				<h2>Private suggestion</h2>
				<UpdatedTag active={suggestionUpdated} />
			</div>
			{suggestion ? <div className="stack" aria-live="polite">
				<p>{suggestion.summary}</p>
				<p><strong>Suggested reply</strong><br />{suggestion.suggestedReply}</p>
				<p><strong>Next action</strong><br />{suggestion.nextAction}</p>
				<Sources ids={suggestion.evidenceIds} evidence={evidence} caseId={suggestion.caseId} />
			</div> : <p className="muted">Auto-surfaces cited RAG facts while talking.</p>}
		</section>
	</>
}

function CallerContextCard({
	context,
	onAsk,
}: {
	context?: CallerContextSummary
	onAsk: (question: string) => void
}) {
	if (!context) return null
	return <section className="card compact-card caller-context-card" id="caller-context" aria-labelledby="caller-context-title">
		<div className="card-head">
			<div className="card-head-left">
				<h2 id="caller-context-title">Caller &amp; handoff brief</h2>
				{context.guestName && <span className="badge context-guest-badge">{context.guestName}</span>}
				{context.unitName && <span className="context-pill">{context.unitName}</span>}
				{context.arrivalDate && context.departureDate && <span className="context-pill">{context.arrivalDate} → {context.departureDate}</span>}
				{context.bookingChannel && <span className="context-pill">{context.bookingChannel}</span>}
			</div>
			<button
				type="button"
				className="secondary compact-btn"
				onClick={() => onAsk(`Give me a quick 3-bullet call cheat-sheet for ${context.guestName ?? 'this guest'} in ${context.unitName ?? 'this apartment'}, including unit access/equipment notes and any open alerts.`)}
			>Ask AI for details</button>
		</div>
		<div className="context-grid">
			<div className="context-col">
				<span className="context-label">What&apos;s happening</span>
				<p className="context-problem">{context.problemSummary}</p>
				{context.alreadyCovered.length > 0 && <>
					<span className="context-label">Already discussed (don&apos;t repeat)</span>
					<ul className="context-list">
						{context.alreadyCovered.map((line, idx) => <li key={idx}>{line}</li>)}
					</ul>
				</>}
			</div>
			<div className="context-col">
				{context.unitNotes && <>
					<span className="context-label">Apartment &amp; access notes</span>
					<p className="context-note">{context.unitNotes}</p>
				</>}
				{context.equipmentHighlights.length > 0 && <>
					<span className="context-label">Unit equipment</span>
					<div className="context-pills">
						{context.equipmentHighlights.map((eq, idx) => <span key={idx} className="context-pill">{eq}</span>)}
					</div>
				</>}
				{context.recentAlerts.length > 0 && <>
					<span className="context-label">Relevant emails &amp; alerts</span>
					<ul className="context-list context-alerts">
						{context.recentAlerts.map((line, idx) => <li key={idx}>{line}</li>)}
					</ul>
				</>}
			</div>
		</div>
	</section>
}

function StaffWorkspace({ caseId }: { caseId: string }) {
	const live = useStaffCase(caseId)
	const [caseIntel, setCaseIntel] = useState<TimelineIntel>()
	const [promptSeed, setPromptSeed] = useState<string>()
	const [callerContext, setCallerContext] = useState<CallerContextSummary>()
	const item = live.snapshot
	const call = live.call
	const waiting = call?.mode === 'handoff_pending'
	const connected = call?.mode === 'staff_assist' || call?.mode === 'staff_only'
	const lookup = connected && (!call.state || call.state === 'connected') ? call.callId : undefined
	const brief = call?.summary ?? caseIntel?.brief
	const events: TimelineEvent[] = [...live.signals]
	const blockers = item?.workItems.filter(work => work.blocking && work.status !== 'done') ?? []
	const caseTitle = item?.workItems[0]?.kind ?? 'Support case'
	const itemVersion = item?.version ?? 0

	useEffect(() => {
		let cancelled = false
		void opsApi.context(caseId).then(data => {
			if (!cancelled) setCallerContext(data)
		}).catch(() => undefined)
		return () => { cancelled = true }
	}, [caseId, itemVersion])

	if (item) {
		const first = item.messages[0]
		if (first) events.push({
			id: 'open-' + item.caseId, kind: 'case', timestamp: first.occurredAt,
			title: 'Case opened', detail: '',
		})
		events.push(...item.messages.map((message): TimelineEvent => ({
			id: message.messageId, kind: message.channel === 'phone' ? 'transcript' : 'message', timestamp: message.occurredAt,
			channel: message.channel === 'phone' ? 'transcript' : message.channel === 'email' ? 'gmail' : undefined,
			title: message.channel === 'phone'
				? message.direction === 'inbound' ? 'Guest phone transcript' : 'Voice assistant reply'
				: message.channel === 'email' ? 'Email received'
					: message.direction === 'inbound' || message.direction === 'guest' ? 'Guest message' : 'Support reply',
			detail: message.text,
		})))
		events.push(...item.attempts.map((attempt): TimelineEvent => ({
			id: attempt.eventId, kind: 'repair', timestamp: attempt.occurredAt, title: attempt.summary, detail: '',
		})))
		events.push(...item.evidence.filter(source => ['technician_finding', 'guest_confirmation', 'inbound_email', 'auto_text_notification'].includes(source.sourceType))
			.map((source): TimelineEvent => ({
				id: source.evidenceId,
				kind: 'update',
				channel: source.sourceType === 'inbound_email' ? 'gmail' : undefined,
				state: source.sourceType === 'guest_confirmation' ? 'completed' : source.sourceType === 'technician_finding' ? 'critical' : 'assigned',
				timestamp: source.effectiveAt,
				title: source.sourceType.replaceAll('_', ' '),
				detail: source.excerpt,
			})))
		for (const source of item.evidence.filter(source => source.sourceType === 'work_ticket')) {
			const work = item.workItems.find(work => work.workId === source.sourceRecordId || work.workId.slice(0, 10) === source.sourceRecordId)
			events.push({
				id: source.evidenceId, kind: 'repair', channel: 'repair', state: work?.status === 'done' ? 'completed' : 'assigned',
				timestamp: source.effectiveAt, title: work?.kind ?? 'Work ticket', snap: work?.kind,
				detail: work ? [work.detail, work.ownerTeam, 'Due ' + formatTime(work.dueAt)].filter(Boolean).join(' · ') : source.excerpt,
			})
		}
		events.push(...item.communications.map((communication): TimelineEvent => ({
			id: communication.communicationId,
			kind: communication.channel === 'phone' ? 'call' : 'update',
			channel: communication.channel === 'email' ? 'gmail' : communication.channel === 'phone' ? 'call' : 'chat',
			state: communication.status === 'bounced' || communication.status === 'failed'
				? 'critical'
				: communication.status === 'delivered' || communication.status === 'sent' || communication.status === 'received'
					? 'completed'
					: 'assigned',
			timestamp: communication.sentAt ?? communication.updatedAt,
			title: communication.purpose,
			detail: [communication.channel + ' · ' + communication.status, communication.text].filter(Boolean).join('\n\n'),
		})))
	}
	events.push(...live.segments.filter(segment => segment.isFinal).map((segment): TimelineEvent => ({
		id: segment.segmentId, kind: 'transcript', channel: 'transcript', state: 'assigned', timestamp: segment.occurredAt,
		title: 'Call transcript · ' + segment.speaker, detail: segment.text,
	})))
	if (live.latestSuggestion) events.push({
		id: live.latestSuggestion.suggestionId, kind: 'suggestion', channel: 'suggestion', state: 'assigned', timestamp: live.latestSuggestion.createdAt,
		title: 'Assist suggestion', detail: live.latestSuggestion.summary,
	})
	const callSegments = live.segments.filter(segment => segment.callId === call?.callId && (segment.isFinal || call?.mode === 'staff_assist'))
	const finalTranscriptCount = callSegments.filter(segment => segment.isFinal).length
	const activeSuggestion = live.latestSuggestion?.callId === call?.callId ? live.latestSuggestion : undefined
	const voiceActive = Boolean(call && call.mode !== 'ended')
	const highlights = live.highlights
	const markSection = highlights.markSection

	const handleProposalExecuted = useCallback((actionType: ProposedActionType, title: string) => {
		const target: Record<ProposedActionType, LiveSection> = {
			create_work: 'work',
			update_work: 'work',
			delete_work: 'work',
			send_update: 'messages',
			contact_party: 'communications',
			record_observation: 'evidence',
			schedule_followup: 'followup',
		}
		markSection(target[actionType], `Approved: ${title}`)
	}, [markSection])

	const handleProposalsUpdated = useCallback((count: number) => {
		markSection('proposals', `${count} action option${count === 1 ? '' : 's'} ready for review`)
	}, [markSection])

	const callPhaseText = waiting
		? 'Call waiting · Accept to join guest'
		: call?.mode === 'staff_assist'
			? 'Live call · Transcribing caller & staff'
			: call?.mode === 'staff_only'
				? 'Live call · Staff only'
				: call?.mode === 'ended'
					? 'Call ended · Review AI suggested actions'
					: undefined

	async function handleQuickAction(payload: { kind: 'ticket' | 'email'; title: string; detail: string; etaHours: number; scope: 'unit' | 'building' }) {
		if (!item) return
		const current = await live.refresh()
		const dueAt = new Date(Date.now() + payload.etaHours * 3600 * 1000).toISOString()
		if (payload.kind === 'ticket') {
			await opsApi.action(item.caseId, {
				requestId: 'qt-' + Date.now(),
				expectedVersion: current.version,
				type: 'create_work',
				data: { kind: payload.title, detail: payload.detail, scope: payload.scope, ownerTeam: current.ownerTeam, dueAt, blocking: true },
			})
		} else {
			await opsApi.action(item.caseId, {
				requestId: 'qe-' + Date.now(),
				expectedVersion: current.version,
				type: 'send_update',
				data: { channel: 'email', text: `${payload.title}: ${payload.detail}` },
			})
		}
		await live.refresh()
	}

	return <div className="detail-cockpit case-cockpit">
		<div className="cockpit-bar">
			<div className="cockpit-bar-left">
				<a className="back" href="/ops">← Overview</a>
				<PageTitle>Case workspace</PageTitle>
				<span role="status" className="badge">{live.connection === 'live' ? 'Live' : live.connection === 'connecting' ? 'Connecting' : 'Reconnecting'}</span>
			</div>
			{item && <CaseFacts item={item} />}
		</div>
		{item && (callPhaseText || highlights.latestActivity) && <div className={'live-activity-bar' + (highlights.latestActivity ? ' has-update' : '')} aria-live="polite">
			<div className="live-activity-left">
				<span className="live-dot" aria-hidden="true" />
				{callPhaseText && <strong className="live-phase-tag">{callPhaseText}</strong>}
				{highlights.latestActivity && <span className="live-activity-text">
					Updated: <strong>{highlights.latestActivity.label}</strong> — {highlights.latestActivity.detail}
				</span>}
			</div>
			{highlights.latestActivity && <a className="live-jump-link" href={'#' + highlights.latestActivity.sectionId}>
				Jump to update →
			</a>}
		</div>}
		{item && <nav className="quick-tabs workspace-tabs" aria-label="Case workspace sections">
			{callerContext && <a className="tab-pill" href="#caller-context">Caller brief</a>}
			<a className={'tab-pill' + (highlights.isHighlighted('proposals') ? ' tab-updated' : '')} href="#ai-actions">
				{highlights.isHighlighted('proposals') && <span className="live-dot" />}AI Actions
			</a>
			{(call?.mode === 'staff_assist' || callSegments.length > 0) && <a
				className={'tab-pill' + (highlights.isHighlighted('transcript') ? ' tab-updated' : '')}
				href="#call-transcript"
			>
				{highlights.isHighlighted('transcript') && <span className="live-dot" />}Call transcript
			</a>}
			<a className={'tab-pill' + (highlights.isHighlighted('messages') ? ' tab-updated' : '')} href="#guest-conversation">
				{highlights.isHighlighted('messages') && <span className="live-dot" />}Guest conversation
			</a>
			<a className="tab-pill" href="#timeline-title">Case timeline</a>
			<a className={'tab-pill' + (highlights.isHighlighted('work') ? ' tab-updated' : '')} href="#work-items">
				{highlights.isHighlighted('work') && <span className="live-dot" />}Work items
			</a>
			<a className={'tab-pill' + (highlights.isHighlighted('evidence') ? ' tab-updated' : '')} href="#case-evidence">
				{highlights.isHighlighted('evidence') && <span className="live-dot" />}Evidence
			</a>
			<a className={'tab-pill' + (highlights.isHighlighted('communications') ? ' tab-updated' : '')} href="#case-communications">
				{highlights.isHighlighted('communications') && <span className="live-dot" />}Communications
			</a>
		</nav>}
		{live.error && <p role="alert">{live.error}</p>}
		{item ? <CaseTimeline
			events={events}
			scopeId={item.caseId}
			caseId={item.caseId}
			title={caseTitle}
			onIntel={setCaseIntel}
			onAskCopilot={q => setPromptSeed(q)}
			primary={<>
				<CallerContextCard context={callerContext} onAsk={q => setPromptSeed(q)} />
				<AiActionProposals
					item={item}
					callMode={call?.mode}
					callState={call?.state}
					finalTranscriptCount={finalTranscriptCount}
					refresh={live.refresh}
					highlighted={highlights.isHighlighted('proposals')}
					onProposalsUpdated={handleProposalsUpdated}
					onExecuted={handleProposalExecuted}
				/>
				<section
					className={'card compact-card' + (highlights.isHighlighted('messages') ? ' live-updated' : '')}
					id="guest-conversation"
					aria-labelledby="guest-conversation-title"
				>
					<div className="card-head">
						<h2 id="guest-conversation-title">Guest conversation</h2>
						<UpdatedTag active={highlights.isHighlighted('messages')} />
					</div>
					{item.messages.length ? <Conversation messages={item.messages} /> : <p className="muted">No messages yet.</p>}
				</section>
			</>}
			footer={<div className="case-dock">
				<div className="case-dock-col">
					<CaseRecords item={item} isHighlighted={highlights.isHighlighted} freshIds={highlights.freshIds} />
				</div>
				<div className="case-dock-col">
					<StaffActions item={item} lookupCallId={lookup} refresh={live.refresh} />
				</div>
			</div>}
			context={<CopilotRail
				scopeType="case"
				scopeId={item.caseId}
				title={waiting ? 'Pending call offer' : 'Arbio Copilot · Voice'}
				subtitle={call ? 'Real-time transcription & ClickHouse RAG' : 'Live RAG assistant & voice handoff'}
				activeVoice={voiceActive}
				promptSeed={promptSeed}
				quickPrompts={midCallPrompts}
				onPromptConsumed={() => setPromptSeed(undefined)}
				onQuickAction={handleQuickAction}
				topContent={<div className="voice-studio-stack">
					<section
						id="call-panel"
						className={'card compact-card call-card' + (voiceActive ? ' voice-active' : '') + (highlights.isHighlighted('call') ? ' live-updated' : '')}
					>
						{highlights.isHighlighted('call') && <div className="card-head"><span className="muted">Voice call</span><UpdatedTag active /></div>}
						{brief && <p className="studio-brief">{brief}</p>}
						{!call && caseIntel?.nextAction && <div className="studio-action-block">
							<span className="studio-action-label">Recommended next step</span>
							<p>{caseIntel.nextAction}</p>
						</div>}
						{call?.evidenceIds && <Sources ids={call.evidenceIds} evidence={item.evidence} caseId={item.caseId} />}
						{call ? <CallControls key={call.callId} call={call} onResult={live.syncCall} refresh={live.refreshCall} /> : <p className="muted">No active voice call.</p>}
					</section>
					{(call?.mode === 'staff_assist' || callSegments.length > 0 || activeSuggestion) &&
						<LiveNotes
							segments={callSegments}
							suggestion={activeSuggestion}
							evidence={item.evidence}
							transcriptUpdated={highlights.isHighlighted('transcript')}
							suggestionUpdated={highlights.isHighlighted('suggestion')}
							freshSegmentIds={highlights.freshIds.segments}
						/>}
					<section
						id="case-followup"
						className={'card compact-card timeline-followup' + (highlights.isHighlighted('followup') ? ' live-updated' : '')}
					>
						<div className="card-head">
							<h2>Follow-up & verification</h2>
							<UpdatedTag active={highlights.isHighlighted('followup')} />
						</div>
						<dl className="followup-dl">
							<div><dt>Next reminder</dt><dd>{item.nextUpdateAt ? formatTime(item.nextUpdateAt) : '—'}</dd></div>
							<div><dt>Verification</dt><dd>{item.status === 'closed' ? 'Case closed' : blockers.length
								? blockers.length + ' blocking work ' + (blockers.length === 1 ? 'item' : 'items')
								: 'Awaiting confirmation or guest update'}</dd></div>
						</dl>
					</section>
				</div>}
			/>}
		/> : !live.error && <p role="status">Loading case workspace…</p>}
	</div>
}

export function StaffPage({ path }: { path: string }) {
	if (path === '/ops/queue') return <StaffQueue />
	const scenarioId = path.match(/^\/ops\/situations\/([^/]+)$/)?.[1]
	if (scenarioId) return <OpsSituation id={decodeURIComponent(scenarioId)} />
	const caseId = path.match(/^\/ops\/cases\/([^/]+)$/)?.[1]
	return caseId ? <StaffWorkspace caseId={decodeURIComponent(caseId)} /> : <OpsBoard />
}

const autoEnrolledTokens = new Set<string>()

export function Enrollment() {
	const [initialParams] = useState(() => {
		const params = new URLSearchParams(location.search)
		return {
			token: params.get('token') ?? '',
			destination: (params.get('role') === 'staff' ? 'staff' : 'guest') as 'guest' | 'staff',
			staffPath: params.get('home') === '1' ? '/' : '/ops',
			auto: params.get('auto') === '1',
		}
	})
	const [token, setToken] = useState(initialParams.token)
	const [destination, setDestination] = useState<'guest' | 'staff'>(initialParams.destination)
	const [error, setError] = useState('')
	const [busy, setBusy] = useState(() => Boolean(initialParams.auto && initialParams.token.trim()))

	useEffect(() => {
		if (location.search) history.replaceState(null, '', location.pathname)
		const trimmed = initialParams.token.trim()
		if (!initialParams.auto || !trimmed || autoEnrolledTokens.has(trimmed)) return
		autoEnrolledTokens.add(trimmed)
		void fetch('/api/session/enroll', {
			method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ token: trimmed }),
		}).then(response => {
			if (response.status !== 204) throw new Error('This enrollment link could not be used.')
			sessionStorage.removeItem('arbioRecentCase')
			location.replace(initialParams.destination === 'staff' ? initialParams.staffPath : '/help')
		}).catch(cause => {
			setError(errorText(cause))
			setBusy(false)
		})
	}, [initialParams])

	return <>
		<PageTitle>Sign in to Arbio Support</PageTitle>
		<form className="card form" onSubmit={async event => {
			event.preventDefault()
			if (busy) return
			setBusy(true)
			setError('')
			try {
				const response = await fetch('/api/session/enroll', {
					method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
					body: JSON.stringify({ token: token.trim() }),
				})
				if (response.status !== 204) throw new Error('This enrollment link could not be used.')
				sessionStorage.removeItem('arbioRecentCase')
				location.replace(destination === 'staff' ? initialParams.staffPath : '/help')
			} catch (cause) { setError(errorText(cause)); setBusy(false) }
		}}>
			<label>Enrollment token<input type="password" value={token} onChange={event => setToken(event.target.value)} required /></label>
			<label>Continue to<select value={destination} onChange={event => setDestination(event.target.value === 'staff' ? 'staff' : 'guest')}>
				<option value="guest">Guest portal</option><option value="staff">Support desk</option>
			</select></label>
			<button disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
			{error && <p role="alert">{error}</p>}
		</form>
	</>
}
