import { useCallback, useEffect, useRef, useState } from 'react'
import { opsApi, opsCasePath } from './api'
import { staffEvent } from './contracts'
import type { CallState, OpsCase, StaffEvent, Suggestion, TranscriptSegment } from './contracts'
import { errorText } from './hooks'

import { mergeSegment } from './transcript'
import type { TimelineEvent } from './case-timeline'

const eventTypes = ['case.updated', 'handoff.requested', 'call.state', 'transcript.segment', 'suggestion.updated']

export type LiveSection =
	| 'call'
	| 'transcript'
	| 'suggestion'
	| 'proposals'
	| 'messages'
	| 'work'
	| 'evidence'
	| 'communications'
	| 'followup'

export type LiveActivity = {
	section: LiveSection
	sectionId: string
	label: string
	detail: string
	at: number
}

const sectionMeta: Record<LiveSection, { id: string; label: string }> = {
	call: { id: 'call-panel', label: 'Call status' },
	transcript: { id: 'call-transcript', label: 'Call transcript' },
	suggestion: { id: 'private-suggestion', label: 'Private suggestion' },
	proposals: { id: 'ai-actions', label: 'AI suggested actions' },
	messages: { id: 'guest-conversation', label: 'Guest conversation' },
	work: { id: 'work-items', label: 'Work items' },
	evidence: { id: 'case-evidence', label: 'Evidence' },
	communications: { id: 'case-communications', label: 'Communications' },
	followup: { id: 'case-followup', label: 'Follow-up & verification' },
}

const HIGHLIGHT_MS = 8500

type SnapshotBaseline = {
	caseId: string
	msgIds: Set<string>
	workSig: Map<string, string>
	evIds: Set<string>
	commSig: Map<string, string>
	nextUpdateAt: string
}

function buildBaseline(data: OpsCase): SnapshotBaseline {
	return {
		caseId: data.caseId,
		msgIds: new Set(data.messages.map(m => m.messageId)),
		workSig: new Map(data.workItems.map(w => [w.workId, `${w.status}:${w.ownerTeam}:${w.dueAt}`])),
		evIds: new Set(data.evidence.map(e => e.evidenceId)),
		commSig: new Map(data.communications.map(c => [c.communicationId, c.status])),
		nextUpdateAt: data.nextUpdateAt ?? '',
	}
}

export function useStaffCase(caseId: string) {
	const [snapshot, setSnapshot] = useState<OpsCase>()
	const [error, setError] = useState('')
	const [connection, setConnection] = useState<'connecting' | 'live' | 'reconnecting'>('connecting')
	const [segments, setSegments] = useState<TranscriptSegment[]>([])
	const [suggestions, setSuggestions] = useState<Suggestion[]>([])
	const [call, setCall] = useState<CallState>()
	const [signals, setSignals] = useState<TimelineEvent[]>([])
	const [activeSections, setActiveSections] = useState<Partial<Record<LiveSection, number>>>({})
	const [latestActivity, setLatestActivity] = useState<LiveActivity | null>(null)
	const [freshIds, setFreshIds] = useState<{
		messages: string[]
		work: string[]
		evidence: string[]
		communications: string[]
		segments: string[]
	}>({ messages: [], work: [], evidence: [], communications: [], segments: [] })

	const requestSequence = useRef({ value: 0 })
	const snapshotBaseline = useRef<SnapshotBaseline | null>(null)
	const lastCallSig = useRef<string>('')
	const lastSuggestionId = useRef<string>('')

	const markSection = useCallback((section: LiveSection, detail: string) => {
		const ts = Date.now()
		const meta = sectionMeta[section]
		setActiveSections(prev => ({ ...prev, [section]: ts }))
		setLatestActivity({ section, sectionId: meta.id, label: meta.label, detail, at: ts })
	}, [])

	const refresh = useCallback(async () => {
		const sequence = ++requestSequence.current.value
		try {
			const data = await opsApi.get(caseId)
			if (sequence === requestSequence.current.value) {
				const prev = snapshotBaseline.current
				const next = buildBaseline(data)
				if (prev && prev.caseId === data.caseId) {
					const ts = Date.now()
					const bumped: Partial<Record<LiveSection, number>> = {}
					let activity: LiveActivity | null = null
					const push = (section: LiveSection, detail: string) => {
						bumped[section] = ts
						activity = { section, sectionId: sectionMeta[section].id, label: sectionMeta[section].label, detail, at: ts }
					}
					const newMsgs = [...next.msgIds].filter(id => !prev.msgIds.has(id))
					if (newMsgs.length > 0) push('messages', `${newMsgs.length} new message${newMsgs.length > 1 ? 's' : ''}`)
					const changedWork = [...next.workSig.entries()].filter(([id, sig]) => prev.workSig.get(id) !== sig).map(([id]) => id)
					if (changedWork.length > 0) push('work', 'Work item added or updated')
					const newEv = [...next.evIds].filter(id => !prev.evIds.has(id))
					if (newEv.length > 0) push('evidence', `${newEv.length} new record${newEv.length > 1 ? 's' : ''} logged`)
					const changedComms = [...next.commSig.entries()].filter(([id, sig]) => prev.commSig.get(id) !== sig).map(([id]) => id)
					if (changedComms.length > 0) push('communications', 'Outreach or status updated')
					if (next.nextUpdateAt && next.nextUpdateAt !== prev.nextUpdateAt) push('followup', 'Follow-up timer updated')
					if (Object.keys(bumped).length > 0) {
						setActiveSections(cur => ({ ...cur, ...bumped }))
						if (activity) setLatestActivity(activity)
						setFreshIds(cur => ({
							messages: newMsgs.length ? [...new Set([...cur.messages, ...newMsgs])] : cur.messages,
							work: changedWork.length ? [...new Set([...cur.work, ...changedWork])] : cur.work,
							evidence: newEv.length ? [...new Set([...cur.evidence, ...newEv])] : cur.evidence,
							communications: changedComms.length ? [...new Set([...cur.communications, ...changedComms])] : cur.communications,
							segments: cur.segments,
						}))
					}
				} else if (data.activeCall) {
					lastCallSig.current = `${data.activeCall.callId}:${data.activeCall.mode}:${data.activeCall.state ?? ''}:${data.activeCall.version}`
				}
				snapshotBaseline.current = next
				setSnapshot(current => current && current.version > data.version ? current : data)
				setError('')
			}
			return data
		} catch (cause) {
			if (sequence === requestSequence.current.value) setError(errorText(cause))
			throw cause
		}
	}, [caseId])

	const syncCall = useCallback((incoming: CallState) => {
		const sig = `${incoming.callId}:${incoming.mode}:${incoming.state ?? ''}:${incoming.version}`
		if (lastCallSig.current && lastCallSig.current !== sig) {
			markSection('call', incoming.state ? `Call ${incoming.state}` : `Call mode: ${incoming.mode.replaceAll('_', ' ')}`)
		}
		lastCallSig.current = sig
		setCall(previous => {
			if (previous?.callId !== incoming.callId) return incoming
			if (previous.version > incoming.version) return previous
			if (previous.version === incoming.version && previous.state && incoming.state === 'ringing') return previous
			return previous.version === incoming.version && !incoming.state ? { ...previous, ...incoming } : incoming
		})
		if (incoming.mode === 'staff_only' || incoming.mode === 'ended' || incoming.state === 'failed' || incoming.state === 'callback') {
			setSegments(previous => previous.filter(segment => segment.callId !== incoming.callId || segment.isFinal))
		}
	}, [markSection])

	useEffect(() => {
		const entries = Object.entries(activeSections) as [LiveSection, number][]
		if (entries.length === 0) return
		const timer = setInterval(() => {
			const cutoff = Date.now() - HIGHLIGHT_MS
			setActiveSections(current => {
				const next: Partial<Record<LiveSection, number>> = {}
				let changed = false
				for (const [key, val] of Object.entries(current) as [LiveSection, number][]) {
					if (val > cutoff) next[key] = val
					else changed = true
				}
				if (changed && Object.keys(next).length === 0) {
					setFreshIds({ messages: [], work: [], evidence: [], communications: [], segments: [] })
				}
				return changed ? next : current
			})
		}, 1200)
		return () => clearInterval(timer)
	}, [activeSections])

	useEffect(() => {
		const sequence = requestSequence.current
		let stream: EventSource | undefined
		let retry: ReturnType<typeof setTimeout>
		const reload = () => { void refresh().catch(() => undefined) }
		const handle = (event: StaffEvent) => {
			switch (event.type) {
				case 'case.updated': reload(); break
				case 'handoff.requested':
				case 'call.state': {
					const state = event.data
					const id = event.eventId
					const title = event.type === 'handoff.requested' ? 'Handoff requested'
						: state.state ? 'Call ' + state.state
						: state.mode === 'staff_only' ? 'Staff-only call' : 'Call state updated'
					if (id) setSignals(current => current.some(signal => signal.id === id) ? current : [
						...current, { id, kind: 'call', timestamp: event.occurredAt, title, detail: state.summary ?? '' },
					])
					syncCall(state)
					reload()
					break
				}
				case 'transcript.segment': {
					const seg = event.data
					setSegments(current => mergeSegment(current, seg))
					markSection('transcript', `${seg.speaker}: "${seg.text.slice(0, 64)}"`)
					setFreshIds(cur => ({ ...cur, segments: [...new Set([...cur.segments, seg.segmentId])] }))
					break
				}
				case 'suggestion.updated': {
					const incoming = event.data
					if (lastSuggestionId.current !== incoming.suggestionId) {
						lastSuggestionId.current = incoming.suggestionId
						markSection('suggestion', 'New cited RAG guidance ready')
					}
					setSuggestions(current => current.some(entry => entry.suggestionId === incoming.suggestionId)
						? current.map(entry => entry.suggestionId === incoming.suggestionId ? incoming : entry)
						: [...current, incoming])
					break
				}
			}
		}
		const onMessage = (message: MessageEvent<string>) => {
			try {
				const payload: unknown = JSON.parse(message.data)
				const result = staffEvent.safeParse(payload)
				if (result.success && result.data.caseId === caseId) handle(result.data)
			} catch { setError('A live update could not be read. Refreshing case.'); reload() }
		}
		function connect() {
			const source = new EventSource(opsCasePath(caseId) + '/events')
			stream = source
			source.onopen = () => { setConnection('live'); reload() }
			source.onmessage = onMessage
			for (const type of eventTypes) source.addEventListener(type, onMessage)
			source.addEventListener('reset', () => {
				setConnection('reconnecting')
				source.close()
				setSegments(current => current.filter(segment => segment.isFinal))
				reload()
				retry = setTimeout(connect, 1500)
			})
			source.onerror = () => {
				setConnection('reconnecting')
				setSegments(current => current.filter(segment => segment.isFinal))
				reload()
				if (source.readyState === EventSource.CLOSED) retry = setTimeout(connect, 3000)
			}
		}
		reload()
		connect()
		return () => {
			sequence.value++
			stream?.close()
			clearTimeout(retry)
		}
	}, [caseId, refresh, syncCall, markSection])

	async function refreshCall() {
		const current = await refresh()
		if (current.activeCall) syncCall(current.activeCall)
		else setCall(undefined)
	}

	const isHighlighted = useCallback((section: LiveSection) => Boolean(activeSections[section]), [activeSections])
	const active = snapshot?.activeCall
	const shownCall = active && (!call || active.callId !== call.callId || active.version > call.version) ? active : call ?? active
	const savedSuggestion = snapshot?.latestSuggestion
	const guidance = savedSuggestion && !suggestions.some(entry => entry.suggestionId === savedSuggestion.suggestionId)
		? [...suggestions, savedSuggestion] : suggestions
	const latestSuggestion = guidance.reduce<Suggestion | undefined>(
		(latest, entry) => !latest || entry.createdAt >= latest.createdAt ? entry : latest, undefined,
	)
	return {
		snapshot,
		error,
		refresh,
		connection,
		segments,
		signals,
		latestSuggestion,
		suggestions: guidance,
		call: shownCall,
		syncCall,
		refreshCall,
		highlights: { isHighlighted, latestActivity, freshIds, markSection },
	}
}
