import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { guestApi } from './api'
import './guest-v3.css'
import { CaseFacts, Conversation, PageTitle } from './shared'
import { errorText, formatTime, usePoll, useRequestKey } from './hooks'

const recentCaseKey = 'arbioRecentCase'

function rememberCase(caseId: string) {
	sessionStorage.setItem(recentCaseKey, caseId)
}

function RecentCaseLink() {
	const [caseId] = useState(() => sessionStorage.getItem(recentCaseKey))
	return caseId && <a className="gv3-link" href={'/guest/cases/' + encodeURIComponent(caseId)}>View your support case</a>
}

function CallSupport({ caseId }: { caseId?: string }) {
	const [phone, setPhone] = useState<Awaited<ReturnType<typeof guestApi.phone>>>()
	const [expired, setExpired] = useState(false)
	const [busy, setBusy] = useState(false)
	const [error, setError] = useState('')
	useEffect(() => {
		if (!phone) return
		const timer = setTimeout(() => setExpired(true), Math.max(0, Date.parse(phone.expiresAt) - Date.now()))
		return () => clearTimeout(timer)
	}, [phone])

	async function getCode() {
		setBusy(true)
		setError('')
		try {
			const code = await guestApi.phone(caseId)
			setExpired(Date.parse(code.expiresAt) <= Date.now())
			setPhone(code)
		} catch (cause) { setError(errorText(cause)) }
		finally { setBusy(false) }
	}

	return <section className="gv3-section">
		<h2>Support by phone</h2>
		<p className="gv3-section-note">Get a one-time code to connect your call directly to your stay.</p>
		<button className="gv3-ghost" onClick={getCode} disabled={busy}>{busy ? 'Requesting code…' : phone ? 'Get a new code' : 'Call Support'}</button>
		{error && <p className="gv3-alert" role="alert">{error}</p>}
		<div aria-live="polite" style={{ width: '100%' }}>
			{phone && <div className="gv3-phone-code">
				{expired ? <p>Code expired. Get a new code before calling.</p> : <>
					<p>Enter this code when prompted.</p>
					<strong className="gv3-phone-digits">{phone.code}</strong>
					<p>Expires {formatTime(phone.expiresAt)}</p>
					<a className="gv3-cta" href={'tel:' + phone.dialNumber}>Call {phone.dialNumber}</a>
				</>}
			</div>}
		</div>
	</section>
}

function ReportIssue() {
	const [issueType, setIssueType] = useState('')
	const [text, setText] = useState('')
	const [busy, setBusy] = useState(false)
	const [error, setError] = useState('')
	const key = useRequestKey()
	async function submit(event: FormEvent) {
		event.preventDefault()
		const body = { issueType, text: text.trim() }
		if (!body.text || busy) return
		setBusy(true)
		setError('')
		try {
			const item = await guestApi.create({ ...body, requestId: key.for(body) })
			rememberCase(item.caseId)
			location.assign('/guest/cases/' + encodeURIComponent(item.caseId))
		} catch (cause) { setError(errorText(cause)); setBusy(false) }
	}

	return <>
		<div className="gv3-hero">
			<a className="gv3-back" href="/help">← Back to Get Help</a>
			<PageTitle>Report an issue</PageTitle>
			<p className="gv3-lead">Share what happened and our team will follow up right here.</p>
		</div>
		<form className="gv3-form" onSubmit={submit} aria-busy={busy}>
			<label className="gv3-field">
				Issue type
				<select required value={issueType} onChange={event => setIssueType(event.target.value)} disabled={busy}>
					<option value="">Choose an issue</option>
					<option value="internet">Internet and Wi-Fi</option>
					<option value="heating">Heating</option>
					<option value="other">Other issue</option>
				</select>
			</label>
			<label className="gv3-field">
				What happened?
				<textarea required rows={4} value={text} onChange={event => setText(event.target.value)} disabled={busy} placeholder="Describe the issue in your apartment…" />
			</label>
			{error && <p className="gv3-alert" role="alert">{error}</p>}
			<div className="gv3-actions">
				<button className="gv3-cta" disabled={busy || !text.trim() || !issueType}>{busy ? 'Sending…' : 'Send report'}</button>
			</div>
		</form>
	</>
}

function GuestCasePage({ caseId }: { caseId: string }) {
	const load = useCallback(() => guestApi.get(caseId), [caseId])
	const { data, error } = usePoll(load, 1500)
	const loadedId = data?.caseId
	useEffect(() => { if (loadedId) rememberCase(loadedId) }, [loadedId])
	const [text, setText] = useState('')
	const [busy, setBusy] = useState(false)
	const [sendError, setSendError] = useState('')
	const [notice, setNotice] = useState('')
	const key = useRequestKey()
	async function send(event: FormEvent) {
		event.preventDefault()
		const body = { text: text.trim() }
		if (!body.text || busy) return
		setBusy(true)
		setSendError('')
		setNotice('')
		try {
			await guestApi.turn(caseId, { ...body, requestId: key.for(body) })
			key.reset()
			setText('')
			setNotice('Message sent.')
		} catch (cause) { setSendError(errorText(cause)) }
		finally { setBusy(false) }
	}

	return <>
		<div className="gv3-hero">
			<a className="gv3-back" href="/help">← Back to Get Help</a>
			<PageTitle>Your support case</PageTitle>
		</div>
		{error && <p className="gv3-alert" role="alert">{error}</p>}
		{data ? <>
			<CaseFacts item={data} />
			<section className="gv3-section" style={{ borderTop: 'none', paddingTop: 0 }}>
				<h2>Conversation</h2>
				<Conversation messages={data.messages} />
				<div className="gv3-reply-wrap">
					<form className="gv3-form" onSubmit={send} aria-busy={busy}>
						<label className="gv3-field">
							Your message
							<textarea required rows={3} value={text} onChange={event => setText(event.target.value)} disabled={busy} placeholder="Write a reply…" />
						</label>
						{sendError && <p className="gv3-alert" role="alert">{sendError}</p>}
						<div className="gv3-actions">
							<button className="gv3-cta" disabled={busy || !text.trim()}>{busy ? 'Sending…' : 'Send message'}</button>
							<div className="gv3-notice" role="status">{notice}</div>
						</div>
					</form>
				</div>
			</section>
			<CallSupport caseId={caseId} />
		</> : !error && <p className="gv3-lead" role="status">Loading your case…</p>}
	</>
}

export function GuestPage({ path }: { path: string }) {
	const caseId = path.match(/^\/guest\/cases\/([^/]+)$/)?.[1]
	if (caseId) return <GuestCasePage caseId={decodeURIComponent(caseId)} />
	if (path === '/help/report') return <ReportIssue />
	return <>
		<div className="gv3-hero">
			<PageTitle focus={false}>Get Help</PageTitle>
			<p className="gv3-lead">Something wrong with your stay? Tell us what happened and follow live updates here.</p>
			<div className="gv3-actions">
				<a className="gv3-cta" href="/help/report">Report an issue</a>
				<RecentCaseLink />
			</div>
		</div>
		<CallSupport />
	</>
}
