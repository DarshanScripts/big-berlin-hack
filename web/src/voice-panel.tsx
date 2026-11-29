import { createContext, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import {
	AssistantRuntimeProvider, MessagePartPrimitive, MessagePrimitive, ThreadPrimitive,
	useAuiState, useExternalStoreRuntime,
} from '@assistant-ui/react'
import type { ThreadMessageLike } from '@assistant-ui/react'
import { MarkdownTextPrimitive } from '@assistant-ui/react-markdown'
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
import { CitationTrail } from './citation-source'
import { GrainOrb } from './registry/orbe/grain-orb/grain-orb'
import { OrbPill } from './registry/lib/orb-pill'
import { OrbStatus } from './registry/lib/orb-status'
import { openStaffVoice } from './staff-voice-session'
import type { StaffVoicePhase } from './staff-voice-session'
import type { OrbState } from './registry/lib/orb-state'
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
	streaming?: boolean
	attachments?: string[]
	answer?: AgentChatResponse
	suggestion?: Suggestion
}

const globalScope: Scope = { type: 'global' }
const loadCalls = () => opsApi.calls()
const emptyCases: readonly string[] = []
const identity = (message: ThreadMessageLike) => message
const readOnly = async () => {}
function CopilotMarkdown() {
	return <MarkdownTextPrimitive className="voice-markdown" smooth={false} skipHtml disallowedElements={['img']} />
}
function TranscriptText() {
	return <MessagePartPrimitive.Text smooth={false} />
}
const speakerNames = { caller: 'Client', staff: 'Staff', assistant: 'Voice agent' } satisfies Record<string, Speaker>
const SOOTHING_EASE = [0.16, 1, 0.3, 1] as const
const GRAIN_COLOR_FROM = '#cfc6b1'
const GRAIN_COLOR_TO = '#ea6a28'
const GRAIN_SPEED = 1
const GRAIN_ORB_FALLBACK_SIZE = 196

function workStatusTone(status: string): string {
	if (status === 'done') return 'completed-latest'
	if (status === 'waiting') return 'assigned'
	return 'critical'
}

function workStatusLabel(status: string): string {
	if (status === 'done') return 'Accomplished'
	if (status === 'waiting') return 'Pending'
	return 'Open'
}

function useCompactViewport() {
	const [narrow, setNarrow] = useState(() =>
		typeof window !== 'undefined' && window.matchMedia('(max-width: 768px)').matches,
	)
	useEffect(() => {
		const mq = window.matchMedia('(max-width: 768px)')
		const update = () => setNarrow(mq.matches)
		mq.addEventListener('change', update)
		return () => mq.removeEventListener('change', update)
	}, [])
	return narrow
}

function useContainerWidth(ref: React.RefObject<HTMLElement | null>) {
	const [width, setWidth] = useState(0)
	useEffect(() => {
		const el = ref.current
		if (!el) return
		const update = () => {
			const next = Math.round(el.getBoundingClientRect().width)
			setWidth(prev => (prev === next ? prev : next))
		}
		update()
		if (typeof ResizeObserver === 'undefined') return
		const observer = new ResizeObserver(update)
		observer.observe(el)
		return () => observer.disconnect()
	}, [ref])
	return width
}

function isActive(call: CallState) {
	return call.mode !== 'ended' && call.state !== 'ended' && call.state !== 'failed' && call.state !== 'callback'
}

function resolveOrbState({
	call,
	connection,
	busy,
	humanToHuman,
	voiceListening,
	voiceSpeaking,
}: {
	call?: CallState
	connection?: string
	busy?: boolean
	humanToHuman: boolean
	voiceListening?: boolean
	voiceSpeaking?: boolean
}): OrbState {
	if (call?.state === 'failed') return 'error'
	if (connection === 'reconnecting' || call?.state === 'ringing') return 'connecting'
	if (voiceSpeaking || call?.mode === 'autonomous' || call?.mode === 'intake') return 'speaking'
	if (busy) return 'thinking'
	if (humanToHuman || voiceListening) return 'listening'
	return 'thinking'
}

function BottomOrbDock({
	call,
	connection,
	compact,
	busy,
	hasHumanDialogue,
	voiceListening,
	voiceSpeaking,
	voicePhase,
	onAttach,
	onStartVoice,
	onEndVoice,
}: {
	call?: CallState
	connection?: string
	compact?: boolean
	busy?: boolean
	hasHumanDialogue?: boolean
	voiceListening: boolean
	voiceSpeaking: boolean
	voicePhase?: StaffVoicePhase
	onAttach: () => void
	onStartVoice: () => void
	onEndVoice: () => void
}) {
	const dockRef = useRef<HTMLDivElement>(null)
	const narrow = useCompactViewport()
	const dockWidth = useContainerWidth(dockRef)
	const activeCall = Boolean(call && isActive(call))
	const humanToHuman = Boolean(
		!voicePhase && activeCall &&
			(((call?.mode === 'staff_assist' || call?.mode === 'staff_only') && call.state === 'connected')
				|| Boolean(hasHumanDialogue)),
	)
	const orbState = voicePhase ?? resolveOrbState({ call, connection, busy, humanToHuman, voiceListening, voiceSpeaking })
	const voiceStatus = { connecting: 'Connecting…', listening: 'Listening', thinking: 'Thinking', speaking: 'Speaking' }
	const statusLine = voicePhase ? voiceStatus[voicePhase] : humanToHuman ? '' : call ? callLabel(call) : ''
	const maxSideFit = dockWidth > 0 ? Math.max(118, dockWidth - 188) : GRAIN_ORB_FALLBACK_SIZE
	const targetWidth = dockWidth > 0 ? Math.round(dockWidth * 0.6) : GRAIN_ORB_FALLBACK_SIZE
	const fullOrbSize = Math.round(Math.min(targetWidth, maxSideFit, 232))
	const orbSize = Math.round(0.72 * (narrow ? 96 : compact ? Math.min(fullOrbSize, 136) : fullOrbSize))
	const canEnd = Boolean(voiceListening || voiceSpeaking || busy || (activeCall && call?.mode === 'staff_assist'))

	return <div ref={dockRef} className={`voice-dock${humanToHuman ? ' is-pill' : compact ? ' is-compact' : ''}`}>
		{!humanToHuman && (statusLine || connection === 'reconnecting') && <p className="voice-orb-status" role="status">
			{statusLine}
			{connection === 'reconnecting' && (statusLine ? ' · Reconnecting' : 'Reconnecting')}
		</p>}
		<div className="voice-dock-controls">
			<button
				type="button"
				className="voice-add"
				disabled={busy}
				aria-label="Attach file"
				title="Attach image, PDF, text, or audio"
				onClick={onAttach}
			>+</button>

			<div className="voice-dock-center">
				<AnimatePresence mode="wait">
					{humanToHuman ? (
						<motion.div
							key="listening-pill"
							className="voice-pill-wrap"
							initial={{ opacity: 0, scale: 0.88, y: 6 }}
							animate={{ opacity: 1, scale: 1, y: 0 }}
							exit={{ opacity: 0, scale: 0.88, y: 6 }}
							transition={{ duration: 0.34, ease: SOOTHING_EASE }}
						>
							<OrbPill
								orb={GrainOrb}
								state={connection === 'reconnecting' ? 'connecting' : 'listening'}
								text={connection === 'reconnecting' ? 'Reconnecting' : 'Listening'}
								size="md"
								speed={GRAIN_SPEED}
								colorFrom={GRAIN_COLOR_FROM}
								colorTo={GRAIN_COLOR_TO}
								shimmer="auto"
								className="voice-listening-pill"
							/>
						</motion.div>
					) : (
						<motion.button
							key="grain-orb"
							type="button"
							className="voice-orb-stage"
							aria-label={voiceListening ? 'End voice chat' : 'Start voice chat'}
							disabled={busy && !voiceListening}
							aria-pressed={voiceListening}
							onClick={onStartVoice}
							initial={{ opacity: 0, scale: 0.9 }}
							animate={{ opacity: 1, scale: 1 }}
							exit={{ opacity: 0, scale: 0.9 }}
							transition={{ duration: 0.36, ease: SOOTHING_EASE }}
						>
							<GrainOrb
								state={orbState}
								size={orbSize}
								speed={GRAIN_SPEED}
								colorFrom={GRAIN_COLOR_FROM}
								colorTo={GRAIN_COLOR_TO}
								label="Voice agent orb"
								className="voice-grain-orb"
							/>
							<OrbStatus state={orbState} className="sr-only" />
						</motion.button>
					)}
				</AnimatePresence>
			</div>

			<div className="voice-call-actions">
				<button
					type="button"
					className={`voice-call-btn${voiceListening ? ' is-listening' : ''}`}
					disabled={busy && !voiceListening}
					aria-label={voiceListening ? 'End voice conversation' : 'Start voice conversation'}
					aria-pressed={voiceListening}
					title={voiceListening ? 'End voice conversation' : 'Start voice conversation'}
					onClick={onStartVoice}
				>
					<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
						{voiceListening ? <rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" />
							: <><rect x="9" y="2.5" width="6" height="12" rx="3" /><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v3.5" /></>}
					</svg>
				</button>
				<button
					type="button"
					className={`voice-end-btn${canEnd ? ' is-active' : ''}`}
					disabled={!canEnd}
					aria-label="End call"
					title="End voice chat or live assist"
					onClick={onEndVoice}
				>
					<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
						<path d="M10.68 13.31a16 16 0 0 0 3.41 2.6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7 2 2 0 0 1 1.72 2v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.42 19.42 0 0 1-3.33-2.67" />
						<path d="M14.5 2.5 2 15" />
						<path d="M5.11 5.11a19.79 19.79 0 0 0-3.07 8.67A2 2 0 0 0 4.11 16h.5" />
					</svg>
				</button>
			</div>
		</div>
	</div>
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
			: <VoiceThread
				key={scope.type === 'global' ? 'global' : scope.id}
				scope={scope}
				entries={[]}
				call={call}
				topBrief={call && <CallBrief call={call} refresh={() => calls.refresh(true)} onResult={result => {
					setUnlinkedResult(result)
					void calls.refresh()
				}} />}
				onPauseActiveCall={call && call.mode === 'staff_assist' && isActive(call) ? async () => {
					const result = await opsApi.pause(call.callId, { expectedVersion: call.version, requestId: crypto.randomUUID() })
					setUnlinkedResult({ ...call, ...result })
					void calls.refresh()
				} : undefined}
			/>}
	</section>
}

function CallBrief({ call, refresh, onResult }: { call: CallState; refresh: () => Promise<unknown>; onResult: (call: CallState) => void }) {
	const context = call.callerContext
	return <motion.details
		className="voice-brief"
		open={call.mode === 'handoff_pending' || undefined}
		initial={{ opacity: 0, y: 8 }}
		animate={{ opacity: 1, y: 0 }}
		transition={{ duration: 0.34, ease: SOOTHING_EASE }}
	>
		<summary>{context?.guestName ?? 'Caller brief'}{context?.unitName ? ' · ' + context.unitName : ''}</summary>
		{(context?.problemSummary || call.summary) && <p>{context?.problemSummary || call.summary}</p>}
		{context && context.alreadyCovered.length > 0 && <ul>{context.alreadyCovered.map((text, index) => <li key={index}>{text}</li>)}</ul>}
		<CallControls call={call} refresh={refresh} onResult={onResult} />
	</motion.details>
}

function CaseVoice({ caseId, offeredCall }: { caseId: string; offeredCall?: CallState }) {
	const live = useStaffCase(caseId)
	const call = live.call && (!offeredCall || live.call.version >= offeredCall.version)
		? { ...offeredCall, ...live.call } : offeredCall
	const { snapshot } = live
	const callId = call?.callId
	const segments = useMemo(() => live.segments.filter(segment => !callId || segment.callId === callId), [live.segments, callId])
	const suggestions = useMemo(() => live.suggestions.filter(suggestion => !callId || suggestion.callId === callId), [live.suggestions, callId])
	const showActions = Boolean(snapshot && (
		snapshot.workItems.length || snapshot.communications.length || (call && !isActive(call))
	))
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
		...(showActions ? [{ id: 'actions:' + caseId, at: '', speaker: 'Actions' as const, text: '' }] : []),
	], [caseId, segments, showActions, suggestions])
	const finalCount = segments.filter(segment => segment.isFinal).length
	const hasHumanDialogue = segments.some(segment => segment.speaker === 'staff' || segment.speaker === 'caller')

	return <VoiceThread
		scope={{ type: 'case', id: caseId }}
		entries={entries}
		item={snapshot}
		call={call}
		connection={live.connection}
		hasHumanDialogue={hasHumanDialogue}
		topBrief={<>
			{call && <CallBrief call={call} refresh={live.refreshCall} onResult={live.syncCall} />}
			{live.error && <p className="voice-notice" role="status">{live.error}</p>}
		</>}
		onPauseActiveCall={call && call.mode === 'staff_assist' && isActive(call) ? async () => {
			const result = await opsApi.pause(call.callId, { expectedVersion: call.version, requestId: crypto.randomUUID() })
			live.syncCall({ ...call, ...result })
		} : undefined}
		actions={snapshot && <CaseActions item={snapshot} call={call} finalCount={finalCount} refresh={live.refresh} />}
	/>
}

function CaseActions({ item, call, finalCount, refresh }: {
	item: OpsCase; call?: CallState; finalCount: number; refresh: () => Promise<OpsCase>
}) {
	return <motion.div
		className="voice-actions"
		layout
		initial={{ opacity: 0, y: 10 }}
		animate={{ opacity: 1, y: 0 }}
		transition={{ duration: 0.36, ease: SOOTHING_EASE }}
	>
		{(!call || !isActive(call)) && <AiActionProposals item={item} callMode={call?.mode} callState={call?.state}
			finalTranscriptCount={finalCount} allowInstructions refresh={refresh} />}
		<AnimatePresence>
			{item.workItems.length > 0 && <motion.details
				key="work-list"
				layout
				initial={{ opacity: 0, y: 8 }}
				animate={{ opacity: 1, y: 0 }}
				exit={{ opacity: 0, y: -6 }}
				transition={{ duration: 0.3, ease: SOOTHING_EASE }}
			>
				<summary>Tickets ({item.workItems.length})</summary>
				<ul className="voice-ticket-list">{item.workItems.map(work => <motion.li
					key={work.workId}
					className="voice-ticket-item"
					layout
					initial={{ opacity: 0, x: -6 }}
					animate={{ opacity: 1, x: 0 }}
					transition={{ duration: 0.28, ease: SOOTHING_EASE }}
				>
					<div className="voice-ticket-item-top">
						<strong>{work.kind}</strong>
						<span className="sit-status-pill" data-tone={workStatusTone(work.status)}>{workStatusLabel(work.status)}</span>
					</div>
					<span className="voice-ticket-item-meta">{work.ownerTeam} · Due {formatTime(work.dueAt)}</span>
				</motion.li>)}</ul>
			</motion.details>}
			{item.communications.length > 0 && <motion.details
				key="comm-list"
				layout
				initial={{ opacity: 0, y: 8 }}
				animate={{ opacity: 1, y: 0 }}
				exit={{ opacity: 0, y: -6 }}
				transition={{ duration: 0.3, ease: SOOTHING_EASE }}
			>
				<summary>Outreach ({item.communications.length})</summary>
				<ul className="voice-ticket-list">{item.communications.map(comm => <motion.li
					key={comm.communicationId}
					className="voice-ticket-item"
					layout
					initial={{ opacity: 0, x: -6 }}
					animate={{ opacity: 1, x: 0 }}
					transition={{ duration: 0.28, ease: SOOTHING_EASE }}
				>
					<div className="voice-ticket-item-top">
						<strong>{comm.purpose}</strong>
						<span className="sit-status-pill" data-tone="completed-latest">{comm.status}</span>
					</div>
					<span className="voice-ticket-item-meta">{comm.channel}</span>
				</motion.li>)}</ul>
			</motion.details>}
		</AnimatePresence>
	</motion.div>
}

const Feed = createContext<{ entries: Map<string, Entry>; item?: OpsCase; actions?: React.ReactNode }>({ entries: new Map() })

function AttachmentLabel({ name }: { name: string }) {
	return <>
		<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
			<path d="M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10z" />
			<path d="M13 3v5a2 2 0 0 0 2 2h5M8 14h8M8 17h8" />
		</svg>
		<span>{name}</span>
	</>
}

function VoiceMessage() {
	const id = useAuiState(state => state.message.id)
	const reduceMotion = useReducedMotion()
	const { entries, item, actions } = useContext(Feed)
	const entry = entries.get(id)
	if (!entry) return null
	if (entry.speaker === 'Actions') return <MessagePrimitive.Root className="voice-action-row">{actions}</MessagePrimitive.Root>
	const suggestion = entry.suggestion
	const evidence = suggestion?.evidenceIds.map(id => ({
		id,
		...evidenceCitation(suggestion.caseId, id, item?.evidence),
	}))
	const sources = entry.answer?.citations ?? evidence
	const ticket = entry.answer?.ticketDraft
	const isRight = entry.speaker === 'Staff' || entry.speaker === 'You'
	return <MessagePrimitive.Root className={`voice-bubble-slot${isRight ? ' is-right' : ''}`}>
		<motion.div
			className="voice-bubble"
			data-speaker={entry.speaker}
			initial={reduceMotion ? false : { opacity: 0, y: 8, scale: 0.94 }}
			animate={{ opacity: 1, y: 0, scale: 1 }}
			transition={{ type: 'spring', duration: 0.32, bounce: 0.14 }}
		>
			<header><strong>{entry.speaker}</strong>{entry.interim && <span className="voice-speaking-tag">Speaking</span>}</header>
			{entry.suggestion && <p className="voice-suggestion-summary">{entry.suggestion.summary}</p>}
			{entry.text && <div className="voice-msg-body"><MessagePrimitive.Parts components={{
				Text: entry.speaker === 'Staff copilot' ? CopilotMarkdown : TranscriptText,
			}} /></div>}
			{entry.attachments?.length ? <ul className="voice-files">{entry.attachments.map((name, index) => <li key={index}><AttachmentLabel name={name} /></li>)}</ul> : null}
			{(entry.suggestion?.nextAction || entry.answer?.suggestedNextStep) && <p className="voice-next-step">{entry.suggestion?.nextAction || entry.answer?.suggestedNextStep}</p>}
			{sources?.length ? <CitationTrail citations={sources} /> : null}
			{ticket && <AiActionProposals
				item={{ caseId: ticket.caseId, version: ticket.caseVersion }}
				finalTranscriptCount={0}
				refresh={() => opsApi.get(ticket.caseId)}
				ticketDraft={{ label: ticket.caseLabel, proposal: ticket.proposal }}
			/>}
		</motion.div>
	</MessagePrimitive.Root>
}

function VoiceThread({
	scope,
	entries,
	item,
	call,
	connection,
	hasHumanDialogue,
	topBrief,
	actions,
	onPauseActiveCall,
}: {
	scope: ChatScope
	entries: Entry[]
	item?: OpsCase
	call?: CallState
	connection?: string
	hasHumanDialogue?: boolean
	topBrief?: React.ReactNode
	actions?: React.ReactNode
	onPauseActiveCall?: () => Promise<void>
}) {
	const [chat, setChat] = useState<Entry[]>([])
	const [draft, setDraft] = useState('')
	const [files, setFiles] = useState<File[]>([])
	const [busy, setBusy] = useState(false)
	const [error, setError] = useState('')
	const [voicePhase, setVoicePhase] = useState<StaffVoicePhase>()
	const voiceListening = Boolean(voicePhase)
	const voiceSpeaking = voicePhase === 'speaking'
	const fileInput = useRef<HTMLInputElement>(null)
	const textInput = useRef<HTMLInputElement>(null)
	const pending = useRef<AbortController | null>(null)
	const voice = useRef<ReturnType<typeof openStaffVoice> | null>(null)

	useEffect(() => () => {
		pending.current?.abort()
		voice.current?.close()
	}, [])

	const ordered = useMemo(() => [...entries, ...chat].sort((a, b) => {
		if (!a.at || !b.at) return Number(!a.at) - Number(!b.at)
		return Date.parse(a.at) - Date.parse(b.at)
	}), [entries, chat])
	const messages = useMemo(() => ordered.map<ThreadMessageLike>(entry => ({
		id: entry.id,
		role: entry.speaker === 'You' || entry.speaker === 'Staff' ? 'user' : 'assistant',
		content: entry.text,
		...(entry.streaming && { status: { type: 'running' } }),
	})), [ordered])
	const feed = useMemo(() => ({ entries: new Map(ordered.map(entry => [entry.id, entry])), item, actions }), [ordered, item, actions])
	const runtime = useExternalStoreRuntime({ messages, convertMessage: identity, onNew: readOnly })

	const hasPayload = Boolean(draft.trim() || files.length > 0)
	const hasStageContent = ordered.some(entry => entry.speaker !== 'Actions') || Boolean(call)

	async function submitQuestion(rawQuestion: string, attachedFiles: File[]) {
		const question = rawQuestion.trim()
		if (pending.current || (!question && attachedFiles.length === 0)) return
		const controller = new AbortController()
		pending.current = controller
		setBusy(true)
		setError('')
		const sent: Entry = { id: crypto.randomUUID(), at: new Date().toISOString(), speaker: 'You', text: question, attachments: attachedFiles.map(file => file.name) }
		const reply: Entry = { id: crypto.randomUUID(), at: sent.at, speaker: 'Staff copilot', text: '' }
		setChat(current => [...current, sent])
		const updateReply = (entry: Entry) => setChat(current => current.some(previous => previous.id === entry.id)
			? current.map(previous => previous.id === entry.id ? entry : previous)
			: [...current, entry])
		try {
			const answer = await askVoiceAgent({
				scope, question, files: attachedFiles, signal: controller.signal,
				history: chat.filter(entry => entry.text && !entry.interim && !entry.streaming).slice(-6).map(entry => ({
					role: entry.speaker === 'You' ? 'employee' : 'assistant', text: entry.text,
				})),
				onText: text => updateReply({ ...reply, text, streaming: true }),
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

	function send(event: React.FormEvent) {
		event.preventDefault()
		void submitQuestion(draft, files)
	}

	function stopVoice() {
		voice.current?.close()
		voice.current = null
		setVoicePhase(undefined)
		setChat(current => current.filter(entry => !entry.interim).map(entry => (
			entry.streaming && entry.id.startsWith('voice-reply:') ? { ...entry, streaming: false } : entry
		)))
	}

	function startVoiceChat() {
		if (voice.current) { stopVoice(); return }
		setError('')
		voice.current = openStaffVoice({
			scope,
			onPhase: setVoicePhase,
			onCaption: ({ id, text, final }) => setChat(current => {
				const previous = current.find(entry => entry.id === id)
				if (previous && !previous.interim) return current
				const entry: Entry = { id, text, interim: !final, speaker: 'You', at: previous?.at ?? new Date().toISOString() }
				return previous ? current.map(item => item.id === id ? entry : item) : [...current, entry]
			}),
			onTurn: turn => setChat(current => {
				const id = 'voice-reply:' + turn.id
				const previous = current.find(entry => entry.id === id)
				if (previous && !previous.streaming) return current
				const entry: Entry = {
					id, at: previous?.at ?? new Date().toISOString(),
					speaker: turn.role === 'user' ? 'You' : 'Staff copilot',
					text: turn.text, streaming: !turn.final, answer: turn.answer,
				}
				return previous ? current.map(item => item.id === entry.id ? entry : item) : [...current, entry]
			}),
			onError: message => {
				stopVoice()
				setError(message)
				textInput.current?.focus()
			},
		})
	}

	function endVoiceOrCall() {
		if (voice.current) { stopVoice(); return }
		if (pending.current) {
			pending.current.abort()
			pending.current = null
			setBusy(false)
		}
		if (onPauseActiveCall) void onPauseActiveCall().catch(cause => setError(errorText(cause)))
	}

	return <>
		<div className="voice-upper">
			{topBrief}
			<AssistantRuntimeProvider runtime={runtime}>
				<Feed.Provider value={feed}>
					<ThreadPrimitive.Root className="voice-thread">
						<ThreadPrimitive.Viewport className="voice-feed" role="log" aria-label="Live conversation" aria-live="polite">
							<ThreadPrimitive.Messages components={{ Message: VoiceMessage }} />
						</ThreadPrimitive.Viewport>
					</ThreadPrimitive.Root>
				</Feed.Provider>
			</AssistantRuntimeProvider>
		</div>

		<form className={`voice-compose${hasPayload ? ' has-payload' : ''}`} onSubmit={send}>
			{error && <p className="voice-notice" role="alert">{error}</p>}
			{busy && <p className="voice-busy" role="status">Responding…</p>}
			<AnimatePresence>
				{files.length > 0 && <motion.ul
					className="voice-files"
					initial={{ opacity: 0, y: 6 }}
					animate={{ opacity: 1, y: 0 }}
					exit={{ opacity: 0, y: 4 }}
					transition={{ duration: 0.24, ease: SOOTHING_EASE }}
				>
					{files.map((file, index) => <li key={index}><AttachmentLabel name={file.name} />
						<button type="button" className="voice-file-remove" disabled={busy} aria-label={'Remove ' + file.name} onClick={() => setFiles(current => current.filter((_, position) => position !== index))}>×</button>
					</li>)}
				</motion.ul>}
			</AnimatePresence>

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
				<input
					ref={textInput}
					className="voice-inline-input"
					value={draft}
					onChange={event => setDraft(event.target.value)}
					maxLength={8000}
					readOnly={busy}
					aria-label="Ask staff copilot"
					placeholder={error ? 'Type a question' : ''}
				/>
				<button
					type="submit"
					className={`voice-send${hasPayload ? ' is-ready' : ''}`}
					disabled={busy || !hasPayload}
					aria-label="Send to staff copilot"
				>↑</button>
			</div>

			<BottomOrbDock
				call={call}
				connection={connection}
				compact={hasStageContent}
				busy={busy}
				hasHumanDialogue={hasHumanDialogue}
				voiceListening={voiceListening}
				voiceSpeaking={voiceSpeaking}
				voicePhase={voicePhase}
				onAttach={() => fileInput.current?.click()}
				onStartVoice={startVoiceChat}
				onEndVoice={endVoiceOrCall}
			/>
		</form>
	</>
}

function evidenceCitation(caseId: string, evidenceId: string, evidence?: OpsCase['evidence']) {
	const item = evidence?.find(entry => entry.evidenceId === evidenceId)
	return {
		label: item?.sourceRecordId ?? evidenceId,
		sourceType: item?.sourceType,
		excerpt: item?.excerpt,
		evidence: { caseId, id: evidenceId },
	}
}
