import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { agentChatResponseSchema } from './ops-data'
import type { AgentChatResponse } from './ops-data'
import { errorText } from './hooks'

type ChatEntry = {
	id: string
	role: 'employee' | 'assistant'
	text: string
	citations?: AgentChatResponse['citations']
	nextStep?: string | null
}

type SpeechWindow = Window & {
	SpeechRecognition?: new () => {
		lang: string
		interimResults: boolean
		onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
		onend: (() => void) | null
		onerror: (() => void) | null
		start: () => void
		stop: () => void
	}
	webkitSpeechRecognition?: SpeechWindow['SpeechRecognition']
}

export function CopilotRail({
	scopeType,
	scopeId,
	title,
	subtitle,
	activeVoice,
	topContent,
	promptSeed,
	quickPrompts,
	onPromptConsumed,
	onQuickAction,
}: {
	scopeType: 'case' | 'situation' | 'global'
	scopeId?: string
	title: string
	subtitle: string
	activeVoice?: boolean
	topContent?: ReactNode
	promptSeed?: string
	quickPrompts?: { label: string; question: string }[]
	onPromptConsumed?: () => void
	onQuickAction?: (payload: { kind: 'ticket' | 'email'; title: string; detail: string; etaHours: number; scope: 'unit' | 'building' }) => Promise<void>
}) {
	const [messages, setMessages] = useState<ChatEntry[]>([])
	const [draft, setDraft] = useState('')
	const [busy, setBusy] = useState(false)
	const [listening, setListening] = useState(false)
	const [menuOpen, setMenuOpen] = useState(false)
	const [actionKind, setActionKind] = useState<'ticket' | 'email'>('ticket')
	const [actionTitle, setActionTitle] = useState('')
	const [actionDetail, setActionDetail] = useState('')
	const [etaHours, setEtaHours] = useState(2)
	const [ticketScope, setTicketScope] = useState<'unit' | 'building'>('unit')
	const [actionStatus, setActionStatus] = useState('')
	const [savingAction, setSavingAction] = useState(false)
	const [freshAnswerId, setFreshAnswerId] = useState<string>('')
	const ragScrollRef = useRef<HTMLDivElement>(null)
	const inputRef = useRef<HTMLInputElement>(null)
	const recRef = useRef<{ stop: () => void } | null>(null)

	useEffect(() => {
		const el = ragScrollRef.current
		if (el && (messages.length > 0 || busy)) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
	}, [messages.length, busy])

	useEffect(() => {
		if (promptSeed) inputRef.current?.focus()
	}, [promptSeed])

	const inputText = draft || promptSeed || ''

	async function sendQuestion(text: string) {
		const cleaned = text.trim()
		if (!cleaned || busy) return
		const entry: ChatEntry = { id: 'u-' + Date.now(), role: 'employee', text: cleaned }
		const nextHistory = [...messages, entry]
		setMessages(nextHistory)
		setDraft('')
		if (promptSeed) onPromptConsumed?.()
		setBusy(true)
		try {
			const res = await fetch('/api/ops/agent/chat', {
				method: 'POST',
				credentials: 'same-origin',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					scopeType,
					...(scopeId && { scopeId }),
					message: cleaned,
					history: nextHistory.slice(-6).map(m => ({ role: m.role, text: m.text })),
				}),
			})
			if (!res.ok) throw new Error('Copilot request failed')
			const parsed = agentChatResponseSchema.safeParse(await res.json())
			if (!parsed.success) throw new Error('Unexpected copilot payload')
			const answerId = 'a-' + Date.now()
			setFreshAnswerId(answerId)
			setMessages(prev => [...prev, {
				id: answerId,
				role: 'assistant',
				text: parsed.data.reply,
				citations: parsed.data.citations,
				nextStep: parsed.data.suggestedNextStep,
			}])
		} catch {
			setMessages(prev => [...prev, {
				id: 'e-' + Date.now(),
				role: 'assistant',
				text: 'Could not reach the RAG copilot right now. Check your staff session and retry.',
			}])
		} finally {
			setBusy(false)
		}
	}

	function toggleVoiceTalk() {
		if (listening) {
			recRef.current?.stop()
			setListening(false)
			return
		}
		const win = window as SpeechWindow
		const Ctor = win.SpeechRecognition ?? win.webkitSpeechRecognition
		if (!Ctor) {
			setActionStatus('Voice dictation is not supported in this browser; type your question below.')
			return
		}
		const rec = new Ctor()
		rec.lang = 'en-US'
		rec.interimResults = false
		rec.onresult = event => {
			const transcript = event.results[0]?.[0]?.transcript ?? ''
			if (transcript) void sendQuestion(transcript)
		}
		rec.onend = () => setListening(false)
		rec.onerror = () => setListening(false)
		recRef.current = rec
		setListening(true)
		rec.start()
	}

	async function submitQuickAction(event: React.FormEvent) {
		event.preventDefault()
		if (savingAction || !actionTitle.trim() || !actionDetail.trim() || !onQuickAction) return
		setSavingAction(true)
		setActionStatus('Logging to live timeline…')
		try {
			await onQuickAction({ kind: actionKind, title: actionTitle.trim(), detail: actionDetail.trim(), etaHours, scope: ticketScope })
			setActionTitle('')
			setActionDetail('')
			setMenuOpen(false)
			setActionStatus('Logged and synced to timeline.')
		} catch (cause) {
			setActionStatus(errorText(cause))
		} finally {
			setSavingAction(false)
		}
	}

	return <div className="copilot-shell">
		<div className="copilot-head">
			<span className={'bot-avatar' + (activeVoice || listening ? ' live' : '')} aria-hidden="true">
				<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
					<rect width="16" height="12" x="4" y="7" rx="3" />
					<path d="M12 7V3" />
					<circle cx="12" cy="2.5" r="1" fill="currentColor" />
					<circle cx="9.5" cy="13" r="1.2" fill="currentColor" />
					<circle cx="14.5" cy="13" r="1.2" fill="currentColor" />
					<path d="M2 12h2M20 12h2" />
				</svg>
			</span>
			<div className="copilot-head-text">
				<h2>{title}</h2>
				<p className="muted">{subtitle}</p>
			</div>
			{(activeVoice || listening) && <div className="voice-waves" aria-hidden="true"><span /><span /><span /><span /></div>}
		</div>

		<div className="copilot-feed">
			{topContent}
		</div>

		<section className="rag-dock" aria-label="Mid-call AI RAG assistant">
			<div className="rag-dock-head">
				<strong>Ask AI Copilot (Live RAG)</strong>
				<span className="muted">Instant search across stay, unit, emails &amp; staff</span>
			</div>
			{quickPrompts && quickPrompts.length > 0 && <div className="rag-quick-chips">
				{quickPrompts.map(item => <button
					key={item.label}
					type="button"
					className="chip-btn rag-chip"
					disabled={busy}
					onClick={() => void sendQuestion(item.question)}
				>{item.label}</button>)}
			</div>}
			{(messages.length > 0 || busy) && <div className="rag-thread rag-dock-scroll" aria-live="polite" ref={ragScrollRef}>
				{messages.map(msg => <div key={msg.id} className={'rag-bubble ' + msg.role + (msg.id === freshAnswerId ? ' item-fresh' : '')}>
					<p>{msg.text}</p>
					{msg.citations && msg.citations.length > 0 && <div className="rag-citations">
						{msg.citations.map(c => <span key={c.id} className="rag-cite" title={c.excerpt}>{c.label}</span>)}
					</div>}
					{msg.nextStep && <p className="rag-next">Next: {msg.nextStep}</p>}
				</div>)}
				{busy && <div className="rag-bubble assistant"><p className="muted">Searching stays, unit notes, emails &amp; ClickHouse…</p></div>}
			</div>}
		</section>

		{actionStatus && <p className="copilot-toast" role="status">{actionStatus}</p>}

		{menuOpen && onQuickAction && <form className="quick-popover" onSubmit={submitQuickAction}>
			<div className="quick-popover-head">
				<strong>Log to timeline</strong>
				<button type="button" className="icon-btn" aria-label="Close quick action" onClick={() => setMenuOpen(false)}>×</button>
			</div>
			<div className="quick-tabs">
				<button type="button" className={actionKind === 'ticket' ? 'chip-btn active' : 'chip-btn'} onClick={() => setActionKind('ticket')}>New ticket + ETA</button>
				<button type="button" className={actionKind === 'email' ? 'chip-btn active' : 'chip-btn'} onClick={() => setActionKind('email')}>Email / Gmail log</button>
			</div>
			<input aria-label={actionKind === 'ticket' ? 'Ticket title' : 'Email subject'} value={actionTitle} onChange={e => setActionTitle(e.target.value)} placeholder={actionKind === 'ticket' ? 'Ticket title' : 'Email subject'} maxLength={180} required />
			<textarea aria-label="Details" rows={2} value={actionDetail} onChange={e => setActionDetail(e.target.value)} placeholder="Details" maxLength={8000} required />
			{actionKind === 'ticket' && <>
				<label className="eta-row">Expected completion (hours)
					<input type="number" min={1} max={72} value={etaHours} onChange={e => setEtaHours(Number(e.target.value) || 2)} />
				</label>
				<label className="eta-row">Scope
					<select value={ticketScope} onChange={e => setTicketScope(e.target.value === 'building' ? 'building' : 'unit')}>
						<option value="unit">This apartment</option>
						<option value="building">Shared building repair</option>
					</select>
				</label>
			</>}
			<button type="submit" disabled={savingAction}>Save to timeline</button>
		</form>}

		<form className="copilot-composer" onSubmit={e => { e.preventDefault(); void sendQuestion(inputText) }}>
			{onQuickAction && <button type="button" className="composer-circle" aria-label="Add ticket or email" title="Create ticket with ETA or log email" onClick={() => setMenuOpen(v => !v)}>+</button>}
			<input
				ref={inputRef}
				type="text"
				value={inputText}
				onChange={e => { if (promptSeed) onPromptConsumed?.(); setDraft(e.target.value) }}
				placeholder={listening ? 'Listening… speak your question' : 'Ask AI anything about stay, unit, emails or policies…'}
				aria-label="Ask RAG copilot"
			/>
			<button type="submit" className="composer-send" disabled={busy || !inputText.trim()} aria-label="Send question">→</button>
			<button type="button" className={'composer-circle' + (listening ? ' listening' : '')} aria-label={listening ? 'Stop voice input' : 'Talk to RAG copilot'} title="Talk with RAG agent" onClick={toggleVoiceTalk}>
				<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
					<path d="M2 12c2-4 4-4 6 0s4 4 6 0 4-4 6 0 2 2 2 0" />
				</svg>
			</button>
		</form>
	</div>
}
