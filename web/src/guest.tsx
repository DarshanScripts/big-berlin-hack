import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { guestApi } from './api'
import { CaseFacts, Conversation, PageTitle } from './shared'
import { errorText, formatTime, usePoll, useRequestKey } from './hooks'

const recentCaseKey = 'arbioRecentCase'

const issueOptions = [
	{
		value: 'internet',
		label: 'Internet and Wi-Fi',
		hint: 'Router, connection, speed',
	},
	{
		value: 'heating',
		label: 'Heating',
		hint: 'Boiler, radiators, hot water',
	},
	{
		value: 'other',
		label: 'Other issue',
		hint: 'Access, lock, stay request',
	},
] as const

function IssueIcon({ kind }: { kind: (typeof issueOptions)[number]['value'] }) {
	if (kind === 'internet') {
		return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
			<path d="M5 12.55a11 11 0 0 1 14.08 0" />
			<path d="M1.42 9a16 16 0 0 1 21.16 0" />
			<path d="M8.53 16.11a6 6 0 0 1 6.95 0" />
			<circle cx="12" cy="20" r="1" fill="currentColor" />
		</svg>
	}
	if (kind === 'heating') {
		return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
			<path d="M12 2c2 3 5 5.5 5 10a5 5 0 1 1-10 0c0-2 .8-3.8 2-5.2.3 1.5 1.2 2.2 2 2.2-.2-2.5.4-5 1-7Z" />
		</svg>
	}
	return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
		<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
	</svg>
}

function PhoneIcon() {
	return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
		<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.127.96.362 1.903.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.907.338 1.85.573 2.81.7A2 2 0 0 1 22 16.92z" />
	</svg>
}

function rememberCase(caseId: string) {
	sessionStorage.setItem(recentCaseKey, caseId)
}

function RecentCaseLink() {
	const [caseId] = useState(() => sessionStorage.getItem(recentCaseKey))
	return caseId && <a className="back guest-resume-link" href={'/guest/cases/' + encodeURIComponent(caseId)}>View your support case →</a>
}

function CallSupport({ caseId }: { caseId?: string }) {
	const [phone, setPhone] = useState<Awaited<ReturnType<typeof guestApi.phone>>>()
	const [expired, setExpired] = useState(false)
	const [busy, setBusy] = useState(false)
	const [copied, setCopied] = useState(false)
	const [error, setError] = useState('')
	useEffect(() => {
		if (!phone) return
		const timer = setTimeout(() => setExpired(true), Math.max(0, Date.parse(phone.expiresAt) - Date.now()))
		return () => clearTimeout(timer)
	}, [phone])

	async function getCode() {
		setBusy(true)
		setError('')
		setCopied(false)
		try {
			const code = await guestApi.phone(caseId)
			setExpired(Date.parse(code.expiresAt) <= Date.now())
			setPhone(code)
		} catch (cause) { setError(errorText(cause)) }
		finally { setBusy(false) }
	}

	async function copyCode() {
		if (!phone) return
		try {
			await navigator.clipboard.writeText(phone.code)
			setCopied(true)
			setTimeout(() => setCopied(false), 2000)
		} catch { setCopied(false) }
	}

	return <section className="card phone guest-card guest-phone-card" aria-labelledby="phone-support-title">
		<div className="guest-card-head">
			<span className="guest-icon-badge" aria-hidden="true"><PhoneIcon /></span>
			<div>
				<h2 id="phone-support-title">Support by phone</h2>
				<p className="guest-card-sub">Need urgent help? Talk live with our 24/7 voice assistant or human team.</p>
			</div>
		</div>
		<ol className="phone-steps">
			<li><span>1</span>Generate your one-time code</li>
			<li><span>2</span>Dial our 24/7 support line</li>
			<li><span>3</span>Enter or speak the code when prompted</li>
		</ol>
		<div className="phone-cta-row">
			<button type="button" className={phone ? 'secondary' : 'button-full'} onClick={getCode} disabled={busy}>
				{busy ? 'Requesting code…' : phone ? 'Get a new code' : 'Call Support'}
			</button>
		</div>
		{error && <p role="alert">{error}</p>}
		<div aria-live="polite">
			{phone && <div className="phone-code">
				{expired ? <p>Code expired. Get a new code before calling.</p> : <>
					<div className="phone-code-top">
						<span className="phone-code-label">Enter this code when prompted</span>
						<button type="button" className="secondary compact-btn" onClick={() => void copyCode()}>
							{copied ? 'Copied' : 'Copy code'}
						</button>
					</div>
					<strong>{phone.code}</strong>
					<p className="muted">Expires {formatTime(phone.expiresAt)}</p>
					<a className="button button-full" href={'tel:' + phone.dialNumber}>Call {phone.dialNumber}</a>
				</>}
			</div>}
		</div>
	</section>
}

function ReportIssueCard() {
	const [issueType, setIssueType] = useState('')
	const [text, setText] = useState('')
	const [busy, setBusy] = useState(false)
	const [error, setError] = useState('')
	const key = useRequestKey()

	async function submit(event: FormEvent) {
		event.preventDefault()
		const body = { issueType, text: text.trim() }
		if (!body.text || !body.issueType || busy) return
		setBusy(true)
		setError('')
		try {
			const item = await guestApi.create({ ...body, requestId: key.for(body) })
			rememberCase(item.caseId)
			location.assign('/guest/cases/' + encodeURIComponent(item.caseId))
		} catch (cause) { setError(errorText(cause)); setBusy(false) }
	}

	return <section className="card entry guest-card guest-report-card" aria-labelledby="report-issue-title">
		<div className="guest-card-head">
			<span className="guest-icon-badge accent" aria-hidden="true"><IssueIcon kind="other" /></span>
			<div>
				<h2 id="report-issue-title">Report an issue</h2>
				<p className="guest-card-sub">Tell us what happened and follow updates directly here.</p>
			</div>
		</div>
		<form className="form" onSubmit={submit} aria-busy={busy}>
			<fieldset className="issue-picker">
				<legend>Issue type</legend>
				<div className="issue-options">
					{issueOptions.map(option => {
						const selected = issueType === option.value
						return <label key={option.value} className={'issue-option' + (selected ? ' selected' : '')}>
							<input
								className="sr-only"
								type="radio"
								name="issueType"
								value={option.value}
								checked={selected}
								disabled={busy}
								onChange={() => setIssueType(option.value)}
							/>
							<span className="issue-option-icon"><IssueIcon kind={option.value} /></span>
							<span className="issue-option-text">
								<strong>{option.label}</strong>
								<span className="muted">{option.hint}</span>
							</span>
							<span className="issue-option-check" aria-hidden="true">{selected ? '✓' : ''}</span>
						</label>
					})}
				</div>
			</fieldset>
			<label>What happened?
				<textarea
					required
					rows={4}
					value={text}
					placeholder="Describe the issue and anything you have already tried…"
					onChange={event => setText(event.target.value)}
					disabled={busy}
				/>
			</label>
			{error && <p role="alert">{error}</p>}
			<button className="button-full" disabled={busy || !text.trim() || !issueType}>
				{busy ? 'Sending…' : 'Send report'}
			</button>
		</form>
	</section>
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

	return <div className="guest-shell">
		<div className="guest-hero">
			<div>
				<a className="back" href="/">← Back to Get Help</a>
				<PageTitle>Your support case</PageTitle>
			</div>
			{data && <CaseFacts item={data} />}
		</div>
		{error && <p role="alert">{error}</p>}
		{data ? <div className="guest-case-grid">
			<section className="card guest-card">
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
		</div> : !error && <p role="status">Loading your case…</p>}
	</div>
}

export function GuestPage({ path }: { path: string }) {
	const caseId = path.match(/^\/guest\/cases\/([^/]+)$/)?.[1]
	if (caseId) return <GuestCasePage caseId={decodeURIComponent(caseId)} />
	return <div className="guest-shell">
		<div className="guest-hero">
			<div>
				<PageTitle focus={false}>Get Help</PageTitle>
				<p className="guest-hero-sub">Send a quick report for regular issues or call our 24/7 support line — everything is right here on one page.</p>
			</div>
			<RecentCaseLink />
		</div>
		<div className="guest-hub-grid">
			<ReportIssueCard />
			<CallSupport />
		</div>
	</div>
}
