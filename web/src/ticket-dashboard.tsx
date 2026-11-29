import { useCallback, useEffect, useRef, useState } from 'react'
import { opsApi, ApiError } from './api'
import type { OpsCase, StaffAction } from './contracts'
import { errorText, formatTime } from './hooks'
import { useOpsLive } from './ops-live'
import './ticket-dashboard.css'

type Work = OpsCase['workItems'][number]
type Ticket = { item: OpsCase; work: Work }

export function TicketDashboard({ caseIds, unitIds, onClose }: {
	caseIds: string[]; unitIds: string[]; onClose: () => void
}) {
	const dialog = useRef<HTMLDialogElement>(null)
	const sequence = useRef(0)
	const [cases, setCases] = useState<OpsCase[]>([])
	const [error, setError] = useState('')
	const [busy, setBusy] = useState(false)
	const [adding, setAdding] = useState(false)
	const [title, setTitle] = useState('')
	const [team, setTeam] = useState('')
	const [details, setDetails] = useState('')
	const [caseId, setCaseId] = useState('')
	const [editing, setEditing] = useState<string>()
	const [deleting, setDeleting] = useState<string>()
	const [status, setStatus] = useState<Work['status']>('open')
	const [dueAt, setDueAt] = useState('')
	const [reason, setReason] = useState('')
	const ids = caseIds.join('|')
	const refresh = useCallback(async () => {
		const current = ++sequence.current
		try {
			const items = await Promise.all(ids ? ids.split('|').map(id => opsApi.get(id)) : [])
			if (current === sequence.current) { setCases(items); setError('') }
		} catch (cause) {
			if (current === sequence.current) setError(errorText(cause))
		}
	}, [ids])
	useEffect(() => { dialog.current?.showModal() }, [])
	useEffect(() => { void refresh() }, [refresh])
	useOpsLive(() => void refresh())

	const tickets: Ticket[] = cases.flatMap(item => item.workItems.map(work => ({ item, work })))
	const uniqueTickets = tickets.filter((ticket, index) => tickets.findIndex(entry => entry.work.workId === ticket.work.workId) === index)
	const groups = [
		{ name: 'Urgent', items: uniqueTickets.filter(({ work }) => work.status !== 'done' && Date.parse(work.dueAt) <= Date.now()) },
		{ name: 'Open', items: uniqueTickets.filter(({ work }) => work.status === 'open' && Date.parse(work.dueAt) > Date.now()) },
		{ name: 'Pending', items: uniqueTickets.filter(({ work }) => work.status === 'waiting' && Date.parse(work.dueAt) > Date.now()) },
		{ name: 'Completed', items: uniqueTickets.filter(({ work }) => work.status === 'done') },
	]

	async function apply(item: OpsCase, action: StaffAction) {
		setBusy(true)
		setError('')
		try {
			await opsApi.action(item.caseId, { ...action, expectedVersion: item.version, requestId: crypto.randomUUID() })
			setEditing(undefined)
			setDeleting(undefined)
			await refresh()
		} catch (cause) {
			if (cause instanceof ApiError && cause.status === 409) {
				await refresh()
				setError('Ticket changed. Review the latest details and try again.')
				setEditing(undefined)
				setDeleting(undefined)
			} else setError(errorText(cause))
		} finally { setBusy(false) }
	}

	function edit(ticket: Ticket) {
		setEditing(ticket.work.workId)
		setTitle(ticket.work.kind)
		setTeam(ticket.work.ownerTeam)
		setDetails(ticket.work.detail ?? '')
		setStatus(ticket.work.status)
		setDueAt(ticket.work.dueAt)
		setDeleting(undefined)
	}

	async function create(event: React.FormEvent) {
		event.preventDefault()
		if (!title.trim() || !team.trim() || !dueAt) return
		setBusy(true)
		setError('')
		try {
			const ticket = { kind: title.trim(), detail: details.trim() || undefined, ownerTeam: team.trim(), scope: 'unit' as const, dueAt: new Date(dueAt).toISOString(), blocking: true }
			const selected = cases.find(item => item.caseId === caseId)
			if (selected) {
				await opsApi.action(selected.caseId, { type: 'create_work', data: ticket, expectedVersion: selected.version, requestId: crypto.randomUUID() })
			} else if (unitIds.length === 1) {
				await opsApi.createCase({ unitId: unitIds[0], ticket, requestId: crypto.randomUUID() })
			} else {
				throw new Error('Select a case to add a ticket.')
			}
			setAdding(false)
			setTitle(''); setTeam(''); setDetails('')
			await refresh()
		} catch (cause) {
			if (cause instanceof ApiError && cause.status === 409) await refresh()
			setError(errorText(cause))
		} finally { setBusy(false) }
	}

	return <dialog className="ticket-board" ref={dialog} aria-labelledby="ticket-board-title" onClose={onClose}>
		<header className="ticket-board-header">
			<h2 id="ticket-board-title">Tickets</h2>
			<div><button type="button" onClick={() => {
				setAdding(true); setEditing(undefined); setTitle(''); setTeam(''); setDetails('')
				setDueAt(new Date(Date.now() + 3600000).toISOString())
				setCaseId(cases[0]?.caseId ?? '')
			}}>New ticket</button><button type="button" onClick={() => dialog.current?.close()} aria-label="Close dashboard">Close</button></div>
		</header>
		{error && <p className="ticket-board-error" role="alert">{error}</p>}
		{adding && <form className="ticket-board-form" onSubmit={event => void create(event)}>
			<label>Title<input value={title} onChange={event => setTitle(event.target.value)} required /></label>
			<label>Team<input list="arbio-staff-teams" value={team} onChange={event => setTeam(event.target.value)} placeholder="IT STAFF, ROOM STAFF, or FINANCE STAFF" required /></label>
			<label>Details<textarea value={details} onChange={event => setDetails(event.target.value)} /></label>
			<label>Due<input type="datetime-local" value={dueAt ? toLocal(dueAt) : ''} onChange={event => setDueAt(event.target.value ? new Date(event.target.value).toISOString() : '')} required /></label>
			{cases.length > 0 && <label>Case<select value={caseId} onChange={event => setCaseId(event.target.value)}>
				{cases.map(item => <option key={item.caseId} value={item.caseId}>{item.workItems[0]?.kind ?? 'Support case'} · {item.caseId.slice(0, 8)}</option>)}
				{unitIds.length === 1 && <option value="">New case</option>}
			</select></label>}
			<div><button disabled={busy}>Create ticket</button><button type="button" onClick={() => setAdding(false)}>Cancel</button></div>
		</form>}
		<div className="ticket-board-grid">
			{groups.map(group => <section key={group.name} aria-label={group.name}>
				<h3>{group.name} <span>{group.items.length}</span></h3>
				{group.items.map(ticket => <article className="ticket-board-note" key={ticket.work.workId}>
					{editing === ticket.work.workId ? <form onSubmit={event => {
						event.preventDefault()
						void apply(ticket.item, { type: 'update_work', data: {
							workId: ticket.work.workId, status, ownerTeam: team.trim(), dueAt: new Date(dueAt).toISOString(),
							detail: details.trim() || null, evidenceIds: [],
						} })
					}}>
						<strong>{ticket.work.kind}</strong>
						<label>Team<input list="arbio-staff-teams" value={team} onChange={event => setTeam(event.target.value)} required /></label>
						<label>Status<select value={status} onChange={event => setStatus(event.target.value as Work['status'])}>
							<option value="open">Open</option><option value="waiting">Pending</option><option value="done">Completed</option>
						</select></label>
						<label>Due<input type="datetime-local" value={toLocal(dueAt)} onChange={event => setDueAt(event.target.value ? new Date(event.target.value).toISOString() : '')} required /></label>
						<label>Details<textarea value={details} onChange={event => setDetails(event.target.value)} /></label>
						<div><button disabled={busy}>Save</button><button type="button" onClick={() => setEditing(undefined)}>Cancel</button></div>
					</form> : <>
						<h4>{ticket.work.kind}</h4>
						<p>{ticket.work.ownerTeam} · {ticket.work.status === 'waiting' ? 'Pending' : ticket.work.status === 'done' ? 'Completed' : 'Open'}</p>
						<p>Due {formatTime(ticket.work.dueAt)}</p>
						{ticket.work.detail && <p className="ticket-board-detail">{ticket.work.detail}</p>}
						<div><button type="button" onClick={() => edit(ticket)}>Edit</button>
							{ticket.work.scope !== 'building' && <button type="button" onClick={() => { setDeleting(ticket.work.workId); setReason('') }}>Delete</button>}</div>
						{deleting === ticket.work.workId && <form onSubmit={event => {
							event.preventDefault()
							void apply(ticket.item, { type: 'delete_work', data: { workId: ticket.work.workId, reason: reason.trim() } })
						}}>
							<label>Reason<input value={reason} onChange={event => setReason(event.target.value)} required /></label>
							<div><button disabled={busy}>Confirm deletion</button><button type="button" onClick={() => setDeleting(undefined)}>Cancel</button></div>
						</form>}
					</>}
				</article>)}
			</section>)}
		</div>
		<datalist id="arbio-staff-teams">
			<option value="IT STAFF" />
			<option value="ROOM STAFF" />
			<option value="FINANCE STAFF" />
		</datalist>
	</dialog>
}

function toLocal(value: string) {
	const date = new Date(value)
	if (!Number.isFinite(date.getTime())) return ''
	return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
