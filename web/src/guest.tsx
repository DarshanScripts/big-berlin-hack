import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { guestApi } from './api'
import { CaseFacts, Conversation, PageTitle } from './shared'
import { errorText, formatTime, usePoll, useRequestKey } from './hooks'

const recentCaseKey = 'arbioRecentCase'

function rememberCase(caseId: string) {
	sessionStorage.setItem(recentCaseKey, caseId)
}

function RecentCaseLink() {
	const [caseId] = useState(() => sessionStorage.getItem(recentCaseKey))
	return caseId && <a className="back" href={'/guest/cases/' + encodeURIComponent(caseId)}>View your support case</a>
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

	return <section className="card phone">
		<h2>Support by phone</h2>
		<p>Get a one-time code to connect your call to your stay.</p>
		<button className="secondary" onClick={getCode} disabled={busy}>{busy ? 'Requesting code…' : phone ? 'Get a new code' : 'Call Support'}</button>
		{error && <p role="alert">{error}</p>}
		<div aria-live="polite">
			{phone && <div className="phone-code">
				{expired ? <p>Code expired. Get a new code before calling.</p> : <>
					<p>Enter this code when prompted.</p>
					<strong>{phone.code}</strong>
					<p>Expires {formatTime(phone.expiresAt)}</p>
					<a className="button" href={'tel:' + phone.dialNumber}>Call {phone.dialNumber}</a>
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
		<a className="back" href="/help">Back to Get Help</a>
		<PageTitle>Report an issue</PageTitle>
		<form className="card form" onSubmit={submit} aria-busy={busy}>
			<label>Issue type<select required value={issueType} onChange={event => setIssueType(event.target.value)} disabled={busy}>
				<option value="">Choose an issue</option>
				<option value="internet">Internet and Wi-Fi</option>
				<option value="heating">Heating</option>
				<option value="other">Other issue</option>
			</select></label>
			<label>What happened?<textarea required rows={5} value={text} onChange={event => setText(event.target.value)} disabled={busy} /></label>
			{error && <p role="alert">{error}</p>}
			<button disabled={busy || !text.trim() || !issueType}>{busy ? 'Sending…' : 'Send report'}</button>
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
		<a className="back" href="/help">Back to Get Help</a>
		<PageTitle>Your support case</PageTitle>
		{error && <p role="alert">{error}</p>}
		{data ? <>
			<CaseFacts item={data} />
			<section className="card">
				<h2>Conversation</h2>
				<Conversation messages={data.messages} />
				<form className="form" onSubmit={send} aria-busy={busy}>
					<label>Your message<textarea required rows={3} value={text} onChange={event => setText(event.target.value)} disabled={busy} /></label>
					{sendError && <p role="alert">{sendError}</p>}
					<button disabled={busy || !text.trim()}>{busy ? 'Sending…' : 'Send message'}</button>
					<div role="status">{notice}</div>
				</form>
			</section>
			<CallSupport caseId={caseId} />
		</> : !error && <p role="status">Loading your case…</p>}
	</>
}

export function GuestPage({ path }: { path: string }) {
	const caseId = path.match(/^\/guest\/cases\/([^/]+)$/)?.[1]
	if (caseId) return <GuestCasePage caseId={decodeURIComponent(caseId)} />
	if (path === '/help/report') return <ReportIssue />
	if (path === '/help') return <>
		<a className="back" href="/">Back to reservation</a>
		<PageTitle>Get Help</PageTitle>
		<section className="card entry">
			<h2>Something wrong with your stay?</h2>
			<p>Tell us what happened and follow the updates here.</p>
			<a className="button" href="/help/report">Report an issue</a>
		</section>
		<RecentCaseLink />
		<CallSupport />
	</>
	return <>
		<PageTitle focus={false}>Your reservation</PageTitle>
		<section className="card entry">
			<h2>Support during your stay</h2>
			<p>Report a problem, track your case, or call Arbio Support.</p>
			<a className="button" href="/help">Get Help</a>
		</section>
	</>
}
