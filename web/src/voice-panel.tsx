import { createContext, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'
import {
	AssistantRuntimeProvider, MessagePartPrimitive, MessagePrimitive, ThreadPrimitive,
	useAuiState, useExternalStoreRuntime,
} from '@assistant-ui/react'
import type { ThreadMessageLike } from '@assistant-ui/react'
import { opsApi } from './api'
import type { CallState, OpsCase, Suggestion } from './contracts'
import { errorText, formatTime, usePoll } from './hooks'
import type { AgentChatResponse } from './ops-data'
import { useOpsLive } from './ops-live'
import { CallControls } from './staff-call'
import { callLabel } from './call-status'
import { useStaffCase } from './staff-live'
import { AiActionProposals } from './staff-proposals'
import { askVoiceAgent, attachmentTypes, maxAttachmentBytes } from './voice-panel-api'
import './voice-panel.css'

type Scope = { type: 'global' } | { type: 'situation'; id: string; caseIds: readonly string[] }
type ChatScope = { type: 'global' } | { type: 'situation' | 'case'; id: string }
type Speaker = 'Client' | 'Staff' | 'Voice agent' | 'You' | 'Staff copilot' | 'Private suggestion' | 'Actions'
type Entry = {
	id: string
	at: string
	speaker: Speaker
	text: string
	interim?: boolean
	attachments?: string[]
	answer?: AgentChatResponse
	suggestion?: Suggestion
}

const globalScope: Scope = { type: 'global' }
const loadCalls = () => opsApi.calls()
const emptyCases: readonly string[] = []
const identity = (message: ThreadMessageLike) => message
const readOnly = async () => {}
const speakerNames = { caller: 'Client', staff: 'Staff', assistant: 'Voice agent' } satisfies Record<string, Speaker>

function isActive(call: CallState) {
	return call.mode !== 'ended' && call.state !== 'ended' && call.state !== 'failed' && call.state !== 'callback'
}

function Orb({ call, connection }: { call?: CallState; connection?: string }) {
	const active = Boolean(call && isActive(call))
	const listening = call?.mode === 'staff_assist' && call.state === 'connected' && connection === 'live'
	return <header className="voice-head">
		<div>
			<h2>Voice agent</h2>
			<p role="status">
				{listening ? 'Listening privately' : call ? callLabel(call) : 'Ready for calls'}
				{connection === 'reconnecting' && ' · Reconnecting'}
			</p>
		</div>
		<span className="voice-orb" data-active={active} aria-hidden="true" />
	</header>
}

export function VoicePanel({ scope = globalScope }: { scope?: Scope }) {
	const id = useId()
	const calls = usePoll(loadCalls, 12000)
	useOpsLive(() => void calls.refresh())
	const [selection, setSelection] = useState<string>()
	const [unlinkedResult, setUnlinkedResult] = useState<CallState>()

	const scopedIds = scope.type === 'situation' ? scope.caseIds : emptyCases
	const roster = (calls.data?.items ?? []).filter(call => scope.type === 'global' || Boolean(call.caseId && scopedIds.includes(call.caseId)))
	const selected = selection ? roster.find(call => call.callId === selection) : undefined
	const offer = selected ?? roster.find(call => call.mode === 'handoff_pending' && isActive(call))
		?? roster.find(isActive) ?? roster[0]
	const choices = scopedIds.filter(caseId => !roster.some(call => call.caseId === caseId))
	const caseId = selection?.startsWith('case:') && choices.includes(selection.slice(5)) ? selection.slice(5)
		: offer?.caseId ?? choices[0]
	const call = offer && offer.callId === unlinkedResult?.callId && unlinkedResult.version > offer.version
		? unlinkedResult : offer

	return <section className="sit-col sit-col-voice voice-panel" aria-label="Voice agent">
		{roster.length + choices.length > 1 && <div className="voice-select">
			<label htmlFor={id}>Conversation</label>
			<select id={id} value={caseId && choices.includes(caseId) ? 'case:' + caseId : offer?.callId ?? ''} onChange={event => setSelection(event.target.value)}>
				{roster.map(item => <option key={item.callId} value={item.callId}>
					{item.callerContext?.guestName ?? item.callerContext?.unitName ?? item.summary ?? 'Caller'} · {callLabel(item)}
				</option>)}
				{choices.map(item => <option key={item} value={'case:' + item}>Case {item}</option>)}
			</select>
		</div>}
		{calls.error && <p className="voice-notice" role="status">{calls.error}</p>}
		{caseId ? <CaseVoice key={caseId} caseId={caseId} offeredCall={offer?.caseId === caseId ? offer : undefined} />
			: <VoiceThread key={scope.type === 'global' ? 'global' : scope.id} scope={scope} entries={[]}
				header={<><Orb call={call} />{call && <CallBrief call={call} refresh={() => calls.refresh(true)} onResult={result => {
					setUnlinkedResult(result)
					void calls.refresh()
				}} />}</>}
			/>}
	</section>
}

function CallBrief({ call, refresh, onResult }: { call: CallState; refresh: () => Promise<unknown>; onResult: (call: CallState) => void }) {
	const context = call.callerContext
	return <details className="voice-brief" open={call.mode === 'handoff_pending' || undefined}>
		<summary>{context?.guestName ?? 'Caller brief'}{context?.unitName ? ' · ' + context.unitName : ''}</summary>
		{(context?.problemSummary || call.summary) && <p>{context?.problemSummary || call.summary}</p>}
		{context && context.alreadyCovered.length > 0 && <ul>{context.alreadyCovered.map((text, index) => <li key={index}>{text}</li>)}</ul>}
		<CallControls call={call} refresh={refresh} onResult={onResult} />
	</details>
}

function CaseVoice({ caseId, offeredCall }: { caseId: string; offeredCall?: CallState }) {
	const live = useStaffCase(caseId)
	const call = live.call && (!offeredCall || live.call.version >= offeredCall.version)
		? { ...offeredCall, ...live.call } : offeredCall
	const { snapshot } = live
	const callId = call?.callId
	const segments = useMemo(() => live.segments.filter(segment => !callId || segment.callId === callId), [live.segments, callId])
	const suggestions = useMemo(() => live.suggestions.filter(suggestion => !callId || suggestion.callId === callId), [live.suggestions, callId])
	const entries = useMemo<Entry[]>(() => [
		...segments.map(segment => ({
			id: `caption:${segment.callId}:${segment.sequence}`,
			at: segment.occurredAt,
			speaker: speakerNames[segment.speaker],
			text: segment.text,
			interim: !segment.isFinal,
		})),
		...suggestions.map(suggestion => ({
			id: 'suggestion:' + suggestion.suggestionId,
			at: suggestion.createdAt,
			speaker: 'Private suggestion' as const,
			text: suggestion.suggestedReply,
			suggestion,
		})),
		...(snapshot ? [{ id: 'actions:' + caseId, at: '', speaker: 'Actions' as const, text: '' }] : []),
	], [caseId, segments, snapshot, suggestions])
	const finalCount = segments.filter(segment => segment.isFinal).length

	return <VoiceThread scope={{ type: 'case', id: caseId }} entries={entries} item={snapshot}
		header={<>
			<Orb call={call} connection={live.connection} />
			{call && <CallBrief call={call} refresh={live.refreshCall} onResult={live.syncCall} />}
			{live.error && <p className="voice-notice" role="status">{live.error}</p>}
		</>}
		actions={snapshot && <CaseActions item={snapshot} call={call} finalCount={finalCount} refresh={live.refresh} />}
	/>
}

function CaseActions({ item, call, finalCount, refresh }: {
	item: OpsCase; call?: CallState; finalCount: number; refresh: () => Promise<OpsCase>
}) {
	return <div className="voice-actions">
		{(!call || !isActive(call)) && <AiActionProposals item={item} callMode={call?.mode} callState={call?.state}
			finalTranscriptCount={finalCount} allowInstructions refresh={refresh} />}
		{item.workItems.length > 0 && <details>
			<summary>Tickets ({item.workItems.length})</summary>
			<ul>{item.workItems.map(work => <li key={work.workId}><strong>{work.kind}</strong> · {work.status} · {work.ownerTeam}<br />Due {formatTime(work.dueAt)}</li>)}</ul>
		</details>}
		{item.communications.length > 0 && <details>
			<summary>Outreach ({item.communications.length})</summary>
			<ul>{item.communications.map(comm => <li key={comm.communicationId}><strong>{comm.purpose}</strong> · {comm.channel} · {comm.status}</li>)}</ul>
		</details>}
	</div>
}

const Feed = createContext<{ entries: Map<string, Entry>; item?: OpsCase; actions?: React.ReactNode }>({ entries: new Map() })

function VoiceMessage() {
	const id = useAuiState(state => state.message.id)
	const { entries, item, actions } = useContext(Feed)
	const entry = entries.get(id)
	if (!entry) return null
	if (entry.speaker === 'Actions') return <MessagePrimitive.Root className="voice-action-row">{actions}</MessagePrimitive.Root>
	const evidence = entry.suggestion?.evidenceIds.map(evidenceId => ({
		id: evidenceId,
		label: item?.evidence.find(record => record.evidenceId === evidenceId)?.sourceRecordId ?? evidenceId,
		excerpt: item?.evidence.find(record => record.evidenceId === evidenceId)?.excerpt,
	}))
	const sources = entry.answer?.citations ?? evidence
	return <MessagePrimitive.Root className="voice-bubble" data-speaker={entry.speaker} data-interim={Boolean(entry.interim)}>
		<header><strong>{entry.speaker}</strong>{entry.interim && <span>Speaking</span>}</header>
		{entry.suggestion && <p className="voice-suggestion-summary">{entry.suggestion.summary}</p>}
		{entry.text && <div className="voice-msg-body"><MessagePrimitive.Parts components={{ Text: MessagePartPrimitive.Text }} /></div>}
		{entry.attachments?.length ? <ul className="voice-files">{entry.attachments.map((name, index) => <li key={index}>{name}</li>)}</ul> : null}
		{(entry.suggestion?.nextAction || entry.answer?.suggestedNextStep) && <p>{entry.suggestion?.nextAction || entry.answer?.suggestedNextStep}</p>}
		{sources?.length ? <details><summary>Sources ({sources.length})</summary><ul>
			{sources.map(source => <li key={source.id}><strong>{source.label}</strong>{source.excerpt && <p>{source.excerpt}</p>}</li>)}
		</ul></details> : null}
	</MessagePrimitive.Root>
}

function VoiceThread({ scope, entries, item, actions, header }: {
	scope: ChatScope; entries: Entry[]; item?: OpsCase; header: React.ReactNode; actions?: React.ReactNode
}) {
	const [chat, setChat] = useState<Entry[]>([])
	const [draft, setDraft] = useState('')
	const [files, setFiles] = useState<File[]>([])
	const [busy, setBusy] = useState(false)
	const [error, setError] = useState('')
	const fileInput = useRef<HTMLInputElement>(null)
	const pending = useRef<AbortController | null>(null)
	useEffect(() => () => pending.current?.abort(), [])
	const ordered = useMemo(() => [...entries, ...chat].sort((a, b) => {
		if (!a.at || !b.at) return Number(!a.at) - Number(!b.at)
		return Date.parse(a.at) - Date.parse(b.at)
	}), [entries, chat])
	const messages = useMemo(() => ordered.map<ThreadMessageLike>(entry => ({
		id: entry.id,
		role: entry.speaker === 'You' || entry.speaker === 'Staff' ? 'user' : 'assistant',
		content: entry.text,
	})), [ordered])
	const feed = useMemo(() => ({ entries: new Map(ordered.map(entry => [entry.id, entry])), item, actions }), [ordered, item, actions])
	const runtime = useExternalStoreRuntime({ messages, convertMessage: identity, onNew: readOnly })

	async function send(event: React.FormEvent) {
		event.preventDefault()
		if (pending.current || (!draft.trim() && files.length === 0)) return
		const controller = new AbortController()
		pending.current = controller
		setBusy(true)
		setError('')
		const question = draft.trim()
		const sent: Entry = { id: crypto.randomUUID(), at: new Date().toISOString(), speaker: 'You', text: question, attachments: files.map(file => file.name) }
		const reply: Entry = { id: crypto.randomUUID(), at: sent.at, speaker: 'Staff copilot', text: '' }
		setChat(current => [...current, sent])
		const updateReply = (entry: Entry) => setChat(current => current.some(previous => previous.id === entry.id)
			? current.map(previous => previous.id === entry.id ? entry : previous)
			: [...current, entry])
		try {
			const answer = await askVoiceAgent({
				scope, question, files, signal: controller.signal,
				history: chat.filter(entry => entry.text).slice(-6).map(entry => ({
					role: entry.speaker === 'You' ? 'employee' : 'assistant', text: entry.text,
				})),
				onText: text => updateReply({ ...reply, text }),
			})
			updateReply({ ...reply, text: answer.reply, answer })
			setDraft('')
			setFiles([])
		} catch (cause) {
			if (controller.signal.aborted) return
			setChat(current => current.filter(entry => entry.id !== sent.id && entry.id !== reply.id))
			setError(errorText(cause))
		} finally {
			pending.current = null
			setBusy(false)
		}
	}

	return <>
		{header}
		<AssistantRuntimeProvider runtime={runtime}>
			<Feed.Provider value={feed}>
				<ThreadPrimitive.Root className="voice-thread">
					<ThreadPrimitive.Viewport className="voice-feed" role="log" aria-label="Live conversation" aria-live="polite">
						{!ordered.some(entry => entry.speaker !== 'Actions') && <p className="voice-empty">Call captions and private suggestions appear here. Ask the copilot about a stay, policy, or ticket.</p>}
						<ThreadPrimitive.Messages components={{ Message: VoiceMessage }} />
					</ThreadPrimitive.Viewport>
				</ThreadPrimitive.Root>
			</Feed.Provider>
		</AssistantRuntimeProvider>
		<form className="voice-compose" onSubmit={event => void send(event)}>
			{error && <p className="voice-notice" role="alert">{error}</p>}
			{busy && <p role="status">Copilot is responding…</p>}
			{files.length > 0 && <ul className="voice-files">{files.map((file, index) => <li key={index}>{file.name}
				<button type="button" disabled={busy} aria-label={'Remove ' + file.name} onClick={() => setFiles(current => current.filter((_, position) => position !== index))}>×</button>
			</li>)}</ul>}
			<div className="voice-input-row">
				<input ref={fileInput} type="file" hidden multiple accept={attachmentTypes.join(',')} onChange={event => {
					const picked = Array.from(event.target.files ?? [])
					event.target.value = ''
					if (!picked.length) return
					const combined = [...files, ...picked]
					if (combined.length > 3 || combined.reduce((size, file) => size + file.size, 0) > maxAttachmentBytes) {
						setError('Attach up to 3 files totaling 5 MB.')
						return
					}
					if (picked.some(file => !attachmentTypes.some(type => type === file.type) || file.size === 0)) {
						setError('Choose a supported, nonempty image, audio clip, PDF, or plain text file.')
						return
					}
					setFiles(combined)
					setError('')
				}} />
				<button type="button" className="voice-add" disabled={busy} aria-label="Attach file" onClick={() => fileInput.current?.click()}>+</button>
				<input value={draft} onChange={event => setDraft(event.target.value)} maxLength={8000} readOnly={busy}
					aria-label="Ask staff copilot" placeholder="Ask staff copilot…" />
				<button type="submit" className="voice-send" disabled={busy || (!draft.trim() && !files.length)} aria-label="Send to staff copilot">↑</button>
			</div>
		</form>
	</>
}
