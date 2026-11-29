import { EvidenceCitationSource } from './citation-source'
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { ApiError, opsApi } from './api'
import type { CaseProposalsResponse, OpsCase, ProposedActionType, ProposedStaffAction, StaffAction } from './contracts'
import { errorText, formatTime, useRequestKey } from './hooks'

const actionBadgeLabel: Record<ProposedActionType, string> = {
	create_work: 'New ticket',
	update_work: 'Update work',
	delete_work: 'Delete ticket',
	send_update: 'Guest update',
	contact_party: 'Contact party',
	record_observation: 'Log finding',
	schedule_followup: 'Follow-up',
}

const str = (record: Record<string, unknown>, key: string, fallback = '') =>
	typeof record[key] === 'string' ? record[key] : fallback

const bool = (record: Record<string, unknown>, key: string, fallback = false) =>
	typeof record[key] === 'boolean' ? record[key] : fallback

function hoursFromNow(iso: string, fallback: number) {
	const parsed = Date.parse(iso)
	if (!Number.isFinite(parsed)) return fallback
	return Math.max(1, Math.min(168, Math.round((parsed - Date.now()) / 3600_000)))
}

function minutesFromNow(iso: string, fallback: number) {
	const parsed = Date.parse(iso)
	if (!Number.isFinite(parsed)) return fallback
	return Math.max(1, Math.min(1440, Math.round((parsed - Date.now()) / 60_000)))
}

function buildActionPayload(proposal: ProposedStaffAction, draft: Record<string, unknown>): StaffAction | undefined {
	switch (proposal.actionType) {
		case 'create_work': {
			const kind = str(draft, 'kind').trim()
			const ownerTeam = str(draft, 'ownerTeam').trim()
			const rawScope = str(draft, 'scope', 'unit')
			const scope = rawScope === 'building' ? 'building' : rawScope === 'reservation' ? 'reservation' : 'unit'
			const detail = str(draft, 'detail').trim()
			const dueAt = str(draft, 'dueAt') || new Date(Date.now() + 2 * 3600_000).toISOString()
			if (!kind || !ownerTeam) return undefined
			return {
				type: 'create_work',
				data: { kind, ...(detail ? { detail } : {}), scope, ownerTeam, dueAt, blocking: bool(draft, 'blocking', true) },
			}
		}
		case 'update_work': {
			const workId = str(draft, 'workId').trim()
			const rawStatus = str(draft, 'status', 'waiting')
			const status = rawStatus === 'done' ? 'done' : rawStatus === 'open' ? 'open' : 'waiting'
			const ownerTeam = str(draft, 'ownerTeam').trim()
			const dueAt = str(draft, 'dueAt') || new Date(Date.now() + 2 * 3600_000).toISOString()
			const evidenceIds = Array.isArray(draft.evidenceIds) ? draft.evidenceIds.map(String) : []
			const detail = 'detail' in draft ? str(draft, 'detail').trim() || null : undefined
			if (!workId || !ownerTeam) return undefined
			return { type: 'update_work', data: { workId, status, ownerTeam, dueAt, evidenceIds, detail } }
		}
		case 'delete_work': {
			const workId = str(draft, 'workId').trim()
			const reason = str(draft, 'reason').trim()
			if (!workId || !reason) return undefined
			return { type: 'delete_work', data: { workId, reason } }
		}
		case 'send_update': {
			const text = str(draft, 'text').trim()
			const channel = str(draft, 'channel') === 'email' ? 'email' : 'web'
			if (!text) return undefined
			return { type: 'send_update', data: { channel, text } }
		}
		case 'contact_party': {
			const contactId = str(draft, 'contactId').trim()
			const channel = str(draft, 'channel') === 'phone' ? 'phone' : 'email'
			const purpose = str(draft, 'purpose').trim()
			const message = str(draft, 'message').trim()
			if (!contactId || !purpose || !message) return undefined
			return { type: 'contact_party', data: { contactId, channel, purpose, message } }
		}
		case 'record_observation': {
			const kind = str(draft, 'kind').trim()
			const sourceRef = str(draft, 'sourceRef', 'call-transcript').trim()
			const summary = str(draft, 'summary').trim()
			if (!kind || !sourceRef || !summary) return undefined
			return { type: 'record_observation', data: { kind, sourceRef, summary } }
		}
		case 'schedule_followup': {
			const purpose = str(draft, 'purpose').trim()
			const dueAt = str(draft, 'dueAt') || new Date(Date.now() + 60 * 60_000).toISOString()
			if (!purpose) return undefined
			return { type: 'schedule_followup', data: { dueAt, purpose } }
		}
	}
}

function previewSummary(proposal: ProposedStaffAction, data: Record<string, unknown>) {
	const dueAt = str(data, 'dueAt')
	const due = Number.isFinite(Date.parse(dueAt)) ? 'Due ' + formatTime(dueAt) : ''
	switch (proposal.actionType) {
		case 'create_work':
			return [
				str(data, 'kind'),
				str(data, 'ownerTeam'),
				'Scope: ' + str(data, 'scope', 'unit'),
				due,
				str(data, 'detail'),
			].filter(Boolean).join(' · ')
		case 'update_work':
			return [
				'Set status: ' + str(data, 'status', 'waiting').toUpperCase(),
				str(data, 'ownerTeam'),
				due,
				'detail' in data ? str(data, 'detail') || 'Clear details' : '',
			].filter(Boolean).join(' · ')
		case 'delete_work': return str(data, 'reason')
		case 'send_update':
			return (str(data, 'channel') === 'email' ? 'Email: ' : 'Guest portal: ') + str(data, 'text')
		case 'contact_party':
			return `${str(data, 'contactId')} via ${str(data, 'channel')} · ${str(data, 'purpose')} — ${str(data, 'message')}`
		case 'record_observation':
			return `${str(data, 'kind')} (${str(data, 'sourceRef')}): ${str(data, 'summary')}`
		case 'schedule_followup':
			return `In ~${minutesFromNow(str(data, 'dueAt'), 60)} min · ${str(data, 'purpose')}`
	}
}

export function AiActionProposals({
	item,
	callMode,
	callState,
	finalTranscriptCount,
	allowInstructions = false,
	refresh,
	highlighted,
	onProposalsUpdated,
	onExecuted,
	ticketDraft,
}: {
	item: Pick<OpsCase, 'caseId' | 'version'> & Partial<Pick<OpsCase, 'evidence'>>
	callMode?: string
	callState?: string | null
	finalTranscriptCount: number
	allowInstructions?: boolean
	refresh: () => Promise<OpsCase>
	highlighted?: boolean
	onProposalsUpdated?: (count: number) => void
	onExecuted?: (actionType: ProposedActionType, title: string) => void
	ticketDraft?: { label: string; proposal: ProposedStaffAction; newUnitId?: string | null }
}) {
	const headingId = useId()
	const [response, setResponse] = useState<CaseProposalsResponse>()
	const [loading, setLoading] = useState(false)
	const [instruction, setInstruction] = useState('')
	const [requestedInstruction, setRequestedInstruction] = useState<string>()
	const requestSequence = useRef(0)
	const approvalKey = useRequestKey()
	const [loadError, setLoadError] = useState('')
	const [editingId, setEditingId] = useState<string | null>(null)
	const [drafts, setDrafts] = useState<Record<string, Record<string, unknown>>>({})
	const [busyId, setBusyId] = useState<string | null>(null)
	const [createdCaseId, setCreatedCaseId] = useState<string>()
	const [approvedIds, setApprovedIds] = useState<Record<string, string>>({})
	const [dismissedIds, setDismissedIds] = useState<Record<string, boolean>>({})
	const [cardErrors, setCardErrors] = useState<Record<string, string>>({})
	const [stale, setStale] = useState(false)
	const lastGeneratedRef = useRef<string>('')
	const hasLoadedOnce = useRef(false)
	const onUpdatedRef = useRef(onProposalsUpdated)
	useEffect(() => { onUpdatedRef.current = onProposalsUpdated }, [onProposalsUpdated])

	const fetchProposals = useCallback(async (forceRefresh = false, requested?: string) => {
		const sequence = ++requestSequence.current
		setLoading(true)
		setLoadError('')
		try {
			const data = await opsApi.proposals(item.caseId, forceRefresh, requested)
			if (sequence !== requestSequence.current) return
			setResponse(data)
			const sig = data.proposals.map(p => p.proposalId).join('|') + ':' + data.transcriptCount
			if (hasLoadedOnce.current && sig !== lastGeneratedRef.current && data.proposals.length > 0) {
				onUpdatedRef.current?.(data.proposals.length)
			}
			hasLoadedOnce.current = true
			lastGeneratedRef.current = sig
			if (forceRefresh) setDismissedIds({})
		} catch (cause) {
			if (sequence === requestSequence.current) setLoadError(errorText(cause))
		} finally {
			if (sequence === requestSequence.current) setLoading(false)
		}
	}, [item.caseId])

	useEffect(() => {
		if (ticketDraft) return
		const delay = hasLoadedOnce.current ? 750 : 0
		const timer = setTimeout(() => { void fetchProposals(false, requestedInstruction) }, delay)
		return () => clearTimeout(timer)
	}, [fetchProposals, finalTranscriptCount, callMode, callState, requestedInstruction, ticketDraft])

	function currentDraft(proposal: ProposedStaffAction) {
		return drafts[proposal.proposalId] ?? proposal.data
	}

	function patchDraft(proposal: ProposedStaffAction, patch: Record<string, unknown>) {
		setDrafts(prev => ({
			...prev,
			[proposal.proposalId]: { ...(prev[proposal.proposalId] ?? proposal.data), ...patch },
		}))
	}

	async function approve(proposal: ProposedStaffAction) {
		if (busyId || stale) return
		const draft = currentDraft(proposal)
		const action = buildActionPayload(proposal, draft)
		if (!action) {
			setCardErrors(prev => ({ ...prev, [proposal.proposalId]: 'Fill in the required fields before approving.' }))
			return
		}
		setBusyId(proposal.proposalId)
		setCardErrors(prev => {
			const next = { ...prev }
			delete next[proposal.proposalId]
			return next
		})
		const body = { ...action, expectedVersion: item.version }
		try {
			if (ticketDraft?.newUnitId && action.type === 'create_work') {
				const newCase = { unitId: ticketDraft.newUnitId, ticket: { ...action.data, scope: 'unit' as const } }
				const created = await opsApi.createCase({ ...newCase, requestId: approvalKey.for(newCase) })
				setCreatedCaseId(created.caseId)
			} else {
				await opsApi.action(item.caseId, { ...body, requestId: approvalKey.for(body) })
			}
			approvalKey.reset()
			setApprovedIds(prev => ({ ...prev, [proposal.proposalId]: ticketDraft ? 'Approved' : 'Approved · Executed' }))
			setEditingId(current => current === proposal.proposalId ? null : current)
			onExecuted?.(proposal.actionType, proposal.title)
			if (!ticketDraft?.newUnitId) await refresh()
		} catch (cause) {
			let message = errorText(cause)
			if (cause instanceof ApiError && cause.status === 409) {
				approvalKey.reset()
				if (ticketDraft) setStale(true)
				try {
					await refresh()
					message = ticketDraft ? 'Case changed. Ask the copilot for a fresh draft.'
						: 'Case refreshed. Review the current ticket before approving again.'
				} catch { message = 'The case changed. Refresh the workspace before approving again.' }
			}
			setCardErrors(prev => ({ ...prev, [proposal.proposalId]: message }))
		} finally {
			setBusyId(null)
		}
	}

	const allProposals = ticketDraft ? [ticketDraft.proposal] : response?.proposals ?? []
	const visibleProposals = allProposals.filter(p => !dismissedIds[p.proposalId] && !approvedIds[p.proposalId])
	const dismissedCount = allProposals.length - visibleProposals.length
	const contacts = response?.verifiedContacts ?? []

	if (ticketDraft && (approvedIds[ticketDraft.proposal.proposalId] || dismissedIds[ticketDraft.proposal.proposalId])) return null

	return <section
		className={'card compact-card proposals-card' + (ticketDraft ? ' inline-ticket-approval' : '') + (highlighted ? ' live-updated' : '')}
		id={ticketDraft ? undefined : 'ai-actions'}
		aria-labelledby={headingId}
	>
		<div className="card-head">
			<div className="card-head-left">
				<h2 id={headingId}>{ticketDraft ? 'Ticket approval' : 'AI suggested actions'}</h2>

				{highlighted && <span className="updated-pill"><span className="live-dot" />Updated</span>}
			</div>
			{!ticketDraft && <button
				type="button"
				className="secondary compact-btn"
				disabled={loading}
				onClick={() => void fetchProposals(true, requestedInstruction)}
			>
				{loading ? 'Analyzing…' : 'Refresh options'}
			</button>}
		</div>
		{ticketDraft && <p className="ticket-case-label">{ticketDraft.label}</p>}

		{allowInstructions && <form className="voice-action-request" onSubmit={event => {
			event.preventDefault()
			const requested = instruction.trim()
			if (!requested) return
			if (requested === requestedInstruction) void fetchProposals(true, requested)
			else setRequestedInstruction(requested)
		}}>
			<label>Ask for a case action
				<input value={instruction} onChange={event => setInstruction(event.target.value)} maxLength={1500} placeholder="Create a ticket, email the guest…" />
			</label>
			<button type="submit" className="secondary compact-btn" disabled={loading || !instruction.trim()}>Draft action</button>
			{requestedInstruction && <button type="button" className="secondary compact-btn" onClick={() => {
				setRequestedInstruction(undefined)
				setInstruction('')
			}}>Show suggested actions</button>}
		</form>}

		{response?.summary && <p className="proposals-summary">{response.summary}</p>}
		{loadError && <p className="muted">Could not load AI action options: {loadError}</p>}
		{!response && loading && <p className="muted" role="status">Analyzing call transcript and case records…</p>}

		{visibleProposals.length > 0 ? <ul className="proposal-list">
			{visibleProposals.map(proposal => {
				const draft = currentDraft(proposal)
				const isEditing = editingId === proposal.proposalId
				const isApproved = Boolean(approvedIds[proposal.proposalId])
				const isBusy = busyId === proposal.proposalId
				const cardError = cardErrors[proposal.proposalId]
				return <li
					key={proposal.proposalId}
					className={'proposal-item' + (isApproved ? ' proposal-done' : '')}
				>
					<div className="proposal-top">
						<div className="proposal-badges">
							{!ticketDraft && <span className={'proposal-kind kind-' + proposal.actionType}>{actionBadgeLabel[proposal.actionType]}</span>}

						</div>
						{isApproved && <span className="badge done">{approvedIds[proposal.proposalId]}</span>}
						{isApproved && createdCaseId && <a href={'/ops/cases/' + encodeURIComponent(createdCaseId)}>Open case</a>}
					</div>
					<h3>{proposal.title}</h3>

					{proposal.evidenceIds.length > 0 && <ul className="sources">{proposal.evidenceIds.map(id => <li key={id}>
						<EvidenceCitationSource caseId={item.caseId} id={id} records={item.evidence} />
					</li>)}</ul>}
					{!isEditing && !(ticketDraft && proposal.actionType === 'delete_work' && str(draft, 'reason') === 'Requested deletion by employee') && <p className="proposal-preview">{previewSummary(proposal, draft)}</p>}
					{!isEditing && proposal.actionType === 'send_update' && str(draft, 'channel') === 'email' &&
						<p className="proposal-preview">To: {contacts.find(contact => contact.contactId === 'guest')?.email ?? 'Guest email unavailable'}</p>}
					{!isEditing && proposal.actionType === 'contact_party' && <p className="proposal-preview">To: {(() => {
						const contact = contacts.find(entry => entry.contactId === str(draft, 'contactId'))
						return str(draft, 'channel') === 'phone' ? contact?.phone ?? 'Phone unavailable' : contact?.email ?? 'Email unavailable'
					})()}</p>}

					{isEditing && !isApproved && <div className="proposal-editor">
						{proposal.actionType === 'create_work' && <>
							<label>Work title
								<input value={str(draft, 'kind')} onChange={e => patchDraft(proposal, { kind: e.target.value })} />
							</label>
							<div className="proposal-edit-row">
								<label>Scope
									<select disabled={Boolean(ticketDraft?.newUnitId)} value={str(draft, 'scope', 'unit')} onChange={e => patchDraft(proposal, { scope: e.target.value })}>
										<option value="unit">Unit</option>
										<option value="building">Shared building</option>
										<option value="reservation">Reservation</option>
									</select>
								</label>
								<label>Owner team
									<input list="arbio-proposal-teams" value={str(draft, 'ownerTeam')} onChange={e => patchDraft(proposal, { ownerTeam: e.target.value })} />
								</label>
								<label>Due in (hours)
									<input
										type="number"
										min={1}
										max={168}
										value={hoursFromNow(str(draft, 'dueAt'), 3)}
										onChange={e => patchDraft(proposal, { dueAt: new Date(Date.now() + Math.max(1, Number(e.target.value) || 1) * 3600_000).toISOString() })}
									/>
								</label>
							</div>
							<label>Details
								<textarea rows={2} value={str(draft, 'detail')} onChange={e => patchDraft(proposal, { detail: e.target.value })} />
							</label>
							<label className="checkbox">
								<input type="checkbox" checked={bool(draft, 'blocking', true)} onChange={e => patchDraft(proposal, { blocking: e.target.checked })} />
								Blocks case closure
							</label>
						</>}

						{proposal.actionType === 'update_work' && <div className="proposal-edit-row">
							<label>New status
								<select value={str(draft, 'status', 'waiting')} onChange={e => patchDraft(proposal, { status: e.target.value })}>
									<option value="open">Open</option>
									<option value="waiting">Waiting</option>
									<option value="done">Done</option>
								</select>
							</label>
							<label>Owner team
								<input list="arbio-proposal-teams" value={str(draft, 'ownerTeam')} onChange={e => patchDraft(proposal, { ownerTeam: e.target.value })} />
							</label>
							<label>Due in (hours)
								<input
									type="number"
									min={1}
									max={168}
									value={hoursFromNow(str(draft, 'dueAt'), 2)}
									onChange={e => patchDraft(proposal, { dueAt: new Date(Date.now() + Math.max(1, Number(e.target.value) || 1) * 3600_000).toISOString() })}
								/>
							</label>
						</div>}

						{proposal.actionType === 'delete_work' && <label>Reason for deleting
							<textarea rows={2} value={str(draft, 'reason')} onChange={event => patchDraft(proposal, { reason: event.target.value })} />
						</label>}
						{ticketDraft && proposal.actionType === 'update_work' && <label>Details
							<textarea rows={2} value={str(draft, 'detail')} onChange={e => patchDraft(proposal, { detail: e.target.value })} />
						</label>}

						{proposal.actionType === 'send_update' && <>
							<label>Channel
								<select value={str(draft, 'channel', 'web')} onChange={e => patchDraft(proposal, { channel: e.target.value })}>
									<option value="web">Guest portal</option>
									<option value="email">Email</option>
								</select>
							</label>
							<label>Message to guest
								<textarea rows={3} value={str(draft, 'text')} onChange={e => patchDraft(proposal, { text: e.target.value })} />
							</label>
						</>}

						{proposal.actionType === 'contact_party' && <>
							<div className="proposal-edit-row">
								<label>Verified contact
									{contacts.length > 0 ? <select value={str(draft, 'contactId')} onChange={e => patchDraft(proposal, { contactId: e.target.value })}>
										{contacts.map(c => <option key={c.contactId} value={c.contactId}>{c.contactId} · {[c.email, c.phone].filter(Boolean).join(' · ')}</option>)}
									</select> : <input value={str(draft, 'contactId')} onChange={e => patchDraft(proposal, { contactId: e.target.value })} />}
								</label>
								<label>Channel
									<select value={str(draft, 'channel', 'email')} onChange={e => patchDraft(proposal, { channel: e.target.value })}>
										<option value="email">Email</option>
										<option value="phone">Phone</option>
									</select>
								</label>
							</div>
							<label>Purpose
								<input value={str(draft, 'purpose')} onChange={e => patchDraft(proposal, { purpose: e.target.value })} />
							</label>
							<label>Message
								<textarea rows={3} value={str(draft, 'message')} onChange={e => patchDraft(proposal, { message: e.target.value })} />
							</label>
						</>}

						{proposal.actionType === 'record_observation' && <>
							<div className="proposal-edit-row">
								<label>Kind
									<input value={str(draft, 'kind')} onChange={e => patchDraft(proposal, { kind: e.target.value })} />
								</label>
								<label>Source ref
									<input value={str(draft, 'sourceRef')} onChange={e => patchDraft(proposal, { sourceRef: e.target.value })} />
								</label>
							</div>
							<label>Finding summary
								<textarea rows={2} value={str(draft, 'summary')} onChange={e => patchDraft(proposal, { summary: e.target.value })} />
							</label>
						</>}

						{proposal.actionType === 'schedule_followup' && <>
							<label>Send in (minutes)
								<input
									type="number"
									min={1}
									max={1440}
									value={minutesFromNow(str(draft, 'dueAt'), 60)}
									onChange={e => patchDraft(proposal, { dueAt: new Date(Date.now() + Math.max(1, Number(e.target.value) || 1) * 60_000).toISOString() })}
								/>
							</label>
							<label>Follow-up purpose
								<textarea rows={2} value={str(draft, 'purpose')} onChange={e => patchDraft(proposal, { purpose: e.target.value })} />
							</label>
						</>}
					</div>}

					{cardError && <p className="proposal-error" role="status">{cardError}</p>}

					{!isApproved && <div className="proposal-actions">
						<button
							type="button"
							className="compact-btn"
							disabled={Boolean(busyId) || stale}
							onClick={() => void approve(proposal)}
						>
							{isBusy ? 'Running…' : proposal.actionType === 'delete_work' ? 'Approve deletion' : isEditing ? 'Save & Approve' : ticketDraft ? 'Approve' : 'Yes · Approve'}
						</button>
						<button
							type="button"
							className="secondary compact-btn"
							disabled={Boolean(busyId)}
							onClick={() => setEditingId(isEditing ? null : proposal.proposalId)}
						>
							{isEditing ? 'Cancel edit' : 'Edit'}
						</button>
						<button
							type="button"
							className="ghost-btn compact-btn"
							disabled={Boolean(busyId)}
							onClick={() => {
								setEditingId(current => current === proposal.proposalId ? null : current)
								setDismissedIds(prev => ({ ...prev, [proposal.proposalId]: true }))
							}}
						>
							{ticketDraft ? 'Dismiss' : 'No · Dismiss'}
						</button>
					</div>}
				</li>
			})}
		</ul> : response && !loading && <p className="muted">All suggested actions reviewed. Click Refresh options anytime for updated suggestions.</p>}

		{dismissedCount > 0 && <div className="proposal-footer">
			<button type="button" className="secondary compact-btn" onClick={() => setDismissedIds({})}>
				Restore dismissed ({dismissedCount})
			</button>
		</div>}
		<datalist id="arbio-proposal-teams">
			<option value="IT STAFF" />
			<option value="ROOM STAFF" />
			<option value="FINANCE STAFF" />
		</datalist>
	</section>
}
