import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { ApiError, opsApi } from './api'
import { workStatus } from './contracts'
import type { OpsCase, StaffAction } from './contracts'
import { errorText, useRequestKey } from './hooks'

type SubmitAction = (action: StaffAction) => Promise<boolean>

function ActionForm({ title, fields, action, submit, disabled }: {
	title: string
	fields: ReactNode
	action: (form: FormData) => StaffAction | undefined
	submit: SubmitAction
	disabled: boolean
}) {
	async function onSubmit(event: FormEvent<HTMLFormElement>) {
		event.preventDefault()
		const form = event.currentTarget
		const value = action(new FormData(form))
		if (value && await submit(value)) form.reset()
	}
	return <details className="action">
		<summary>{title}</summary>
		<form className="form" onSubmit={onSubmit}>
			{fields}
			<button disabled={disabled}>{title}</button>
		</form>
	</details>
}

const value = (form: FormData, key: string) => String(form.get(key) ?? '').trim()

function WorkFields({ work }: { work: OpsCase['workItems'][number] }) {
	const due = new Date(work.dueAt)
	const localDate = new Date(due.getTime() - due.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
	return <>
		<label>Work status<select name="status" defaultValue={work.status}>
			<option value="open">Open</option><option value="waiting">Waiting</option><option value="done">Done</option>
		</select></label>
		<label>Work owner<input name="ownerTeam" required defaultValue={work.ownerTeam} /></label>
		<label>Due at<input name="dueAt" type="datetime-local" defaultValue={localDate} required /></label>
	</>
}

export function StaffActions({ item, lookupCallId, refresh }: {
	item: OpsCase
	lookupCallId?: string
	refresh: () => Promise<OpsCase>
}) {
	const [busy, setBusy] = useState(false)
	const [needsRefresh, setNeedsRefresh] = useState(false)
	const [error, setError] = useState('')
	const [notice, setNotice] = useState('')
	const key = useRequestKey()
	const disabled = busy || needsRefresh

	async function refreshCase() {
		try { await refresh(); setNeedsRefresh(false); return true }
		catch { setNeedsRefresh(true); return false }
	}

	async function submit(action: StaffAction) {
		if (disabled) return false
		setBusy(true)
		setError('')
		setNotice('')
		const body = { ...action, expectedVersion: item.version }
		try {
			const result = await opsApi.action(item.caseId, { ...body, requestId: key.for(body) })
			key.reset()
			setNotice(result.communicationId ? 'Outreach queued. Check communication status below.' : 'Action accepted.')
			if (!await refreshCase()) setError('Action accepted. Refresh the case before the next edit.')
			return true
		} catch (cause) {
			if (cause instanceof ApiError && cause.status === 409) {
				key.reset()
				const refreshed = await refreshCase()
				setError(refreshed ? 'Case changed and was refreshed. Review it before resubmitting.' : 'Case changed. Refresh before trying again.')
			} else setError(errorText(cause))
			return false
		} finally { setBusy(false) }
	}

	return <section className="card">
		<h2>Case actions</h2>
		<div className="stack">
			<p>Reply owner: <strong>{item.replyOwner ?? 'Unspecified'}</strong></p>
			{item.replyOwner !== 'staff' && <button disabled={disabled} onClick={() => void submit({ type: 'take_over', data: {} })}>Take over conversation</button>}
			{lookupCallId && <ActionForm title="Request lookup" submit={submit} disabled={disabled}
				fields={<label>Question<input name="question" required /></label>}
				action={form => ({ type: 'request_lookup', data: { callId: lookupCallId, question: value(form, 'question') } })} />}
			<ActionForm title="Send update" submit={submit} disabled={disabled} fields={<>
				<label>Update channel<select name="channel"><option value="web">Guest portal</option><option value="email">Email</option></select></label>
				<label>Update message<textarea name="text" required /></label>
			</>} action={form => ({ type: 'send_update', data: { channel: value(form, 'channel') === 'email' ? 'email' : 'web', text: value(form, 'text') } })} />
			<ActionForm title="Contact party" submit={submit} disabled={disabled} fields={<>
				<label>Verified contact ID<input name="contactId" required /></label>
				<label>Contact channel<select name="channel"><option value="phone">Phone</option><option value="email">Email</option></select></label>
				<label>Purpose<input name="purpose" required /></label>
				<label>Outreach message<textarea name="message" required /></label>
			</>} action={form => ({ type: 'contact_party', data: {
				contactId: value(form, 'contactId'), channel: value(form, 'channel') === 'email' ? 'email' : 'phone',
				purpose: value(form, 'purpose'), message: value(form, 'message'),
			} })} />
			<ActionForm title="Record observation" submit={submit} disabled={disabled} fields={<>
				<label>Observation kind<input name="kind" required /></label>
				<label>Source reference<input name="sourceRef" required /></label>
				<label>Finding<textarea name="summary" required /></label>
			</>} action={form => ({ type: 'record_observation', data: {
				kind: value(form, 'kind'), sourceRef: value(form, 'sourceRef'), summary: value(form, 'summary'),
			} })} />
			<ActionForm title="Create work / Shared repair" submit={submit} disabled={disabled} fields={<>
				<label>Work kind<input name="kind" placeholder="e.g. Building boiler repair or Relocation check" required /></label>
				<label>Scope<select name="scope" defaultValue="unit">
					<option value="unit">Unit</option>
					<option value="building">Shared building</option>
					<option value="reservation">Reservation</option>
				</select></label>
				<label>Owner team<input name="ownerTeam" defaultValue="Berlin Property Management" required /></label>
				<label>Details<input name="detail" placeholder="Optional scope / part / ETA note" /></label>
				<label>Due in (hours)<input name="hours" type="number" min={1} max={168} defaultValue={4} required /></label>
				<label className="checkbox"><input name="blocking" type="checkbox" defaultChecked /> Blocks case closure</label>
			</>} action={form => {
				const hrs = Math.max(1, Number(value(form, 'hours')) || 4)
				const dueAt = new Date(Date.now() + hrs * 3600_000).toISOString()
				const rawScope = value(form, 'scope')
				const scope = rawScope === 'building' ? 'building' : rawScope === 'reservation' ? 'reservation' : 'unit'
				return {
					type: 'create_work',
					data: {
						kind: value(form, 'kind'),
						detail: value(form, 'detail') || undefined,
						scope,
						ownerTeam: value(form, 'ownerTeam'),
						dueAt,
						blocking: form.get('blocking') === 'on',
					},
				}
			}} />
			<ActionForm title="Schedule follow-up" submit={submit} disabled={disabled} fields={<>
				<label>Send in (minutes)<input name="minutes" type="number" min={0} max={1440} defaultValue={1} required /></label>
				<label>Follow-up purpose<textarea name="purpose" required /></label>
			</>} action={form => {
				const mins = Math.max(0, Number(value(form, 'minutes')) || 0)
				const dueAt = new Date(Date.now() + mins * 60_000).toISOString()
				return { type: 'schedule_followup', data: { dueAt, purpose: value(form, 'purpose') } }
			}} />
			{item.workItems.map(work => <ActionForm key={work.workId} title={'Update work: ' + work.kind} submit={submit} disabled={disabled} fields={<>
				<WorkFields key={work.status + work.ownerTeam + work.dueAt} work={work} />
				{item.evidence.length > 0 && <fieldset><legend>Supporting evidence</legend>
					{item.evidence.map(evidence => <label className="checkbox" key={evidence.evidenceId}>
						<input name="evidenceId" type="checkbox" value={evidence.evidenceId} /> {evidence.sourceRecordId}
					</label>)}
				</fieldset>}
			</>} action={form => {
				const status = workStatus.safeParse(form.get('status'))
				const dueAt = new Date(value(form, 'dueAt'))
				if (!status.success || Number.isNaN(dueAt.getTime())) return
				return { type: 'update_work', data: {
					workId: work.workId, status: status.data, ownerTeam: value(form, 'ownerTeam'), dueAt: dueAt.toISOString(),
					evidenceIds: form.getAll('evidenceId').map(String),
				} }
			}} />)}
			{notice && <p role="status">{notice}</p>}
			{error && <p role="alert">{error}</p>}
			{needsRefresh && <button className="secondary" disabled={busy} onClick={() => void refreshCase()}>Refresh case</button>}
		</div>
	</section>
}
