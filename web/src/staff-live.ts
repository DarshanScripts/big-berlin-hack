import { useCallback, useEffect, useRef, useState } from 'react'
import { opsApi, opsCasePath } from './api'
import { staffEvent } from './contracts'
import type { CallState, OpsCase, StaffEvent, Suggestion, TranscriptSegment } from './contracts'
import { errorText } from './hooks'

import { mergeSegment } from './transcript'
import type { TimelineEvent } from './case-timeline'

const eventTypes = ['case.updated', 'handoff.requested', 'call.state', 'transcript.segment', 'suggestion.updated']

export function useStaffCase(caseId: string) {
	const [snapshot, setSnapshot] = useState<OpsCase>()
	const [error, setError] = useState('')
	const [connection, setConnection] = useState<'connecting' | 'live' | 'reconnecting'>('connecting')
	const [segments, setSegments] = useState<TranscriptSegment[]>([])
	const [suggestion, setSuggestion] = useState<Suggestion>()
	const [call, setCall] = useState<CallState>()
	const [signals, setSignals] = useState<TimelineEvent[]>([])
	const requestSequence = useRef({ value: 0 })

	const refresh = useCallback(async () => {
		const sequence = ++requestSequence.current.value
		try {
			const data = await opsApi.get(caseId)
			if (sequence === requestSequence.current.value) {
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
		setCall(previous => {
			if (previous?.callId !== incoming.callId) return incoming
			if (previous.version > incoming.version) return previous
			if (previous.version === incoming.version && previous.state && incoming.state === 'ringing') return previous
			return previous.version === incoming.version && !incoming.state ? { ...previous, ...incoming } : incoming
		})
		if (incoming.mode === 'staff_only' || incoming.mode === 'ended' || incoming.state === 'failed' || incoming.state === 'callback') {
			setSegments(previous => previous.filter(segment => segment.callId !== incoming.callId || segment.isFinal))
		}
	}, [])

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
				case 'transcript.segment': setSegments(current => mergeSegment(current, event.data)); break
				case 'suggestion.updated': setSuggestion(current => !current || event.data.createdAt >= current.createdAt ? event.data : current); break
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
	}, [caseId, refresh, syncCall])

	async function refreshCall() {
		const current = await refresh()
		if (current.activeCall) syncCall(current.activeCall)
		else setCall(undefined)
	}

	const active = snapshot?.activeCall
	const shownCall = active && (!call || active.callId !== call.callId || active.version > call.version) ? active : call ?? active
	const savedSuggestion = snapshot?.latestSuggestion
	const latestSuggestion = savedSuggestion && (!suggestion || savedSuggestion.createdAt > suggestion.createdAt) ? savedSuggestion : suggestion
	return { snapshot, error, refresh, connection, segments, signals, latestSuggestion, call: shownCall, syncCall, refreshCall }
}
