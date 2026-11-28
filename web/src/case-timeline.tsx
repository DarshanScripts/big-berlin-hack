import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ChannelIcon } from './icons'
import type { SourceChannel } from './icons'
import { channelLabel, timelineIntelSchema } from './ops-data'
import type { TimelineIntel } from './ops-data'

const kinds = {
	case: 'Case', message: 'Chat', call: 'Call', transcript: 'Transcript',
	repair: 'Ticket', update: 'Update', suggestion: 'Copilot', reservation: 'Stay',
} as const

export type EventTone = 'critical' | 'assigned' | 'completed-latest' | 'completed-older'

export type TimelineEvent = {
	id: string
	kind: keyof typeof kinds
	timestamp: string
	title: string
	detail: string
	channel?: SourceChannel
	sourceLabel?: string
	state?: 'critical' | 'assigned' | 'completed'
	snap?: string
}

const dayMs = 24 * 60 * 60 * 1000
const localDate = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Berlin', year: 'numeric', month: '2-digit', day: '2-digit' })
const localTime = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Berlin', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const tickDate = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short' })
const displayDate = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Berlin', dateStyle: 'medium', timeStyle: 'short' })
const shortStamp = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Berlin', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const hours = [24, 18, 12, 6, 0]
const plotY = (minutes: number) => 8 + 84 * (1 - minutes / 1440)

const stopWords = new Set([
	'the', 'and', 'for', 'with', 'that', 'this', 'from', 'have', 'your', 'been',
	'were', 'will', 'about', 'into', 'their', 'there', 'here', 'just', 'very',
	'also', 'still', 'more', 'some', 'what', 'when', 'where', 'please', 'thank',
	'thanks', 'hello', 'dear', 'guest', 'support', 'message', 'reply', 'recorded',
	'activity', 'finished', 'maintenance', 'update', 'status', 'case', 'arbio',
])

type AnnotatedEvent = TimelineEvent & {
	resolvedChannel: SourceChannel
	resolvedSourceLabel: string
	tone: EventTone
	snap: string
}

type Point = { id: string; x: number; y: number; events: AnnotatedEvent[] }
const datePosition = (value: Date) => Date.parse(localDate.format(value) + 'T00:00:00Z')

function fallbackChannel(event: TimelineEvent): SourceChannel {
	if (event.channel) return event.channel
	switch (event.kind) {
		case 'call': return 'call'
		case 'transcript': return 'transcript'
		case 'message': return 'chat'
		case 'repair': return 'repair'
		case 'suggestion': return 'suggestion'
		case 'reservation': return 'reservation'
		default: return 'update'
	}
}

function deriveSnap(event: TimelineEvent): string {
	if (event.snap) return event.snap
	const source = (event.kind === 'message' || event.kind === 'transcript' || event.kind === 'update') && event.detail.trim().length >= 8
		? event.detail
		: event.title + ' ' + event.detail
	const words = source.replace(/[^A-Za-z0-9\s.-]/g, ' ').trim().split(/\s+/)
	const picked: string[] = []
	for (const raw of words) {
		const clean = raw.replace(/^[.-]+|[.-]+$/g, '')
		if (clean.length < 2 || stopWords.has(clean.toLowerCase())) continue
		if (/^\d{5,}$/.test(clean)) continue
		if (!picked.some(w => w.toLowerCase() === clean.toLowerCase())) picked.push(clean.slice(0, 10))
		if (picked.length === 2) break
	}
	if (picked.length) {
		const joined = picked.join(' ')
		return joined.charAt(0).toUpperCase() + joined.slice(1)
	}
	return kinds[event.kind]
}

function fallbackState(event: TimelineEvent): 'critical' | 'assigned' | 'completed' {
	if (event.state) return event.state
	const text = (event.title + ' ' + event.detail).toLowerCase()
	if (/(urgent|critical|emergency|outage|broken|failed|bounced|fault|error|leak|not working|down|blocked)/.test(text)) {
		return 'critical'
	}
	if (event.kind === 'call' || event.kind === 'transcript' || event.kind === 'suggestion' || /(waiting|assigned|handoff|queued|ringing|connected|pending|scheduled)/.test(text)) {
		return 'assigned'
	}
	return 'completed'
}

function annotateEvents(events: TimelineEvent[], intel?: TimelineIntel): AnnotatedEvent[] {
	const sorted = [...events]
		.filter(event => Number.isFinite(Date.parse(event.timestamp)))
		.sort((a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp))
	let latestCompletedIndex = -1
	const baseStates = sorted.map((event, index) => {
		const state = intel?.events[event.id]?.state ?? fallbackState(event)
		if (state === 'completed') latestCompletedIndex = index
		return state
	})
	return sorted.map((event, index) => {
		const state = baseStates[index]
		const tone: EventTone = state === 'critical'
			? 'critical'
			: state === 'assigned'
				? 'assigned'
				: index === latestCompletedIndex
					? 'completed-latest'
					: 'completed-older'
		const resolvedChannel = intel?.events[event.id]?.channel ?? fallbackChannel(event)
		return {
			...event,
			resolvedChannel,
			resolvedSourceLabel: event.sourceLabel ?? channelLabel(resolvedChannel),
			tone,
			snap: intel?.events[event.id]?.snap || deriveSnap(event),
		}
	})
}

function dominantTone(group: AnnotatedEvent[]): EventTone {
	if (group.some(item => item.tone === 'critical')) return 'critical'
	if (group.some(item => item.tone === 'assigned')) return 'assigned'
	if (group.some(item => item.tone === 'completed-latest')) return 'completed-latest'
	return 'completed-older'
}

function plotEvents(events: AnnotatedEvent[], period: string, kind: string) {
	const end = events.length ? datePosition(new Date(events[events.length - 1].timestamp)) : 0
	const oldest = events.length ? datePosition(new Date(events[0].timestamp)) : 0
	const start = period === 'all' ? oldest : Math.max(oldest, end - (Number(period) - 1) * dayMs)
	const span = (end - start) / dayMs
	const x = (day: number) => span ? 11 + 78 * (day - start) / (end - start) : 50
	const points: Point[] = []
	const latestByDay = new Map<number, { minute: number; point: Point }>()
	const filtered: AnnotatedEvent[] = []
	for (const event of events) {
		const date = new Date(event.timestamp)
		const day = datePosition(date)
		if (day < start || (kind !== 'all' && event.kind !== kind)) continue
		filtered.push(event)
		const [hour, minute] = localTime.format(date).split(':').map(Number)
		const time = hour * 60 + minute
		const previous = latestByDay.get(day)
		if (previous && time - previous.minute < 150) {
			previous.point.events.push(event)
			continue
		}
		const point = { id: day + ':' + time, x: x(day), y: plotY(time), events: [event] }
		points.push(point)
		latestByDay.set(day, { minute: time, point })
	}
	const ticks = []
	const tickInterval = Math.max(1, Math.ceil(span / 8))
	if (events.length) {
		for (let day = start; day <= end; day += tickInterval * dayMs) ticks.push({ day, x: x(day) })
		if (ticks.at(-1)?.day !== end) ticks.push({ day: end, x: x(end) })
	}
	return { points, ticks, filtered, width: Math.max(540, Math.min(1140, (span + 1) * 112)) }
}

function TimelineLines({ points }: { points: Point[] }) {
	const canvas = useRef<HTMLCanvasElement>(null)
	useEffect(() => {
		const element = canvas.current
		if (!element) return
		function paint() {
			if (!element) return
			const bounds = element.getBoundingClientRect()
			const scale = window.devicePixelRatio || 1
			element.width = Math.round(bounds.width * scale)
			element.height = Math.round(bounds.height * scale)
			const context = element.getContext('2d')
			if (!context || points.length < 2) return
			context.scale(scale, scale)
			context.lineWidth = 2.2
			context.strokeStyle = 'rgba(18, 18, 18, 0.14)'
			context.lineCap = 'round'
			context.beginPath()
			points.forEach((point, index) => {
				const x = bounds.width * point.x / 100
				const y = bounds.height * point.y / 100
				if (index === 0) {
					context.moveTo(x, y)
				} else {
					const prev = points[index - 1]
					const px = bounds.width * prev.x / 100
					const py = bounds.height * prev.y / 100
					const cx = px + (x - px) * 0.5
					context.bezierCurveTo(cx, py, cx, y, x, y)
				}
			})
			context.stroke()
		}
		const observer = new ResizeObserver(paint)
		observer.observe(element)
		paint()
		return () => observer.disconnect()
	}, [points])
	return <canvas className="timeline-lines" ref={canvas} aria-hidden="true" />
}

function useTimelineIntel(
	events: TimelineEvent[],
	scopeId?: string,
	title?: string,
	caseId?: string,
	onIntel?: (intel: TimelineIntel) => void,
) {
	const [intel, setIntel] = useState<TimelineIntel>()
	const alreadyEnriched = events.length > 0 && events.every(e => Boolean(e.snap && e.state)) && !onIntel
	const payloadJson = useMemo(() => {
		if (!events.length) return ''
		return JSON.stringify({
			scopeId: scopeId ?? 'timeline',
			title: title ?? 'Support timeline',
			...(caseId && { caseId }),
			events: events.slice(-35).map(e => ({
				id: e.id,
				kind: e.kind,
				title: e.title,
				detail: e.detail,
				timestamp: e.timestamp,
				...(e.channel && { channel: e.channel }),
				...(e.state && { state: e.state }),
			})),
		})
	}, [events, scopeId, title, caseId])
	const callbackRef = useRef(onIntel)
	useEffect(() => {
		callbackRef.current = onIntel
	}, [onIntel])

	useEffect(() => {
		if (!payloadJson || import.meta.env.MODE === 'fixtures' || alreadyEnriched) return
		const controller = new AbortController()
		void fetch('/api/ops/timeline-intel', {
			method: 'POST',
			credentials: 'same-origin',
			headers: { 'Content-Type': 'application/json' },
			signal: controller.signal,
			body: payloadJson,
		}).then(res => res.ok ? res.json() : null).then((raw: unknown) => {
			const parsed = timelineIntelSchema.safeParse(raw)
			if (parsed.success) {
				setIntel(parsed.data)
				callbackRef.current?.(parsed.data)
			}
		}).catch(() => undefined)
		return () => controller.abort()
	}, [payloadJson, alreadyEnriched])
	return intel
}

export function CaseTimeline({
	events,
	context,
	scopeId,
	title,
	caseId,
	onIntel,
}: {
	events: TimelineEvent[]
	context: ReactNode
	scopeId?: string
	title?: string
	caseId?: string
	onIntel?: (intel: TimelineIntel) => void
}) {
	const [period, setPeriod] = useState('7')
	const [kind, setKind] = useState('all')
	const [selectedEventId, setSelectedEventId] = useState<string>()
	const intel = useTimelineIntel(events, scopeId, title, caseId, onIntel)
	const annotated = useMemo(() => annotateEvents(events, intel), [events, intel])
	const { points, ticks, filtered, width } = useMemo(() => plotEvents(annotated, period, kind), [annotated, period, kind])
	const activeEvent = filtered.find(item => item.id === selectedEventId) ?? filtered.at(-1)
	const activePoint = points.find(point => point.events.some(e => e.id === activeEvent?.id)) ?? points.at(-1)
	const activeKinds = [...new Set(events.map(event => event.kind))]
	const subwayRef = useRef<HTMLOListElement>(null)
	const activeEventId = activeEvent?.id

	useEffect(() => {
		if (!activeEventId || !subwayRef.current) return
		const target = subwayRef.current.querySelector<HTMLElement>(`[data-event-id="${CSS.escape(activeEventId)}"]`)
		target?.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' })
	}, [activeEventId])

	return <div className="case-timeline-layout">
		<div className="timeline-main">
			<section className="lucid-canvas timeline-card" aria-labelledby="timeline-title">
				<div className="section-heading">
					<h2 id="timeline-title">Case timeline</h2>
					<div className="timeline-filters">
						<label className="chart-control">Event type
							<select value={kind} onChange={event => setKind(event.target.value)}>
								<option value="all">All events</option>
								{activeKinds.map(value => <option key={value} value={value}>{kinds[value]}</option>)}
							</select>
						</label>
						<label className="chart-control">Date range
							<select value={period} onChange={event => setPeriod(event.target.value)}>
								<option value="7">Latest 7 days</option>
								<option value="30">Latest 30 days</option>
								<option value="all">All dates</option>
							</select>
						</label>
					</div>
				</div>
				{points.length ? <>
					<div className="case-plot-scroll">
						<div className="case-plot" style={{ minWidth: width }} role="group" aria-label="Case events by date and time">
							<span className="time-axis-label">Time</span>
							<div className="case-plot-field">
								{hours.map(hour => <div key={hour} className="hour-line" style={{ top: plotY(hour * 60) + '%' }}>
									<span>{String(hour).padStart(2, '0')}:00</span>
								</div>)}
								{ticks.map(tick => <div key={tick.day} className="date-line" style={{ left: tick.x + '%' }}>
									<span>{tickDate.format(tick.day)}</span>
								</div>)}
								<TimelineLines points={points} />
								{points.map(point => {
									const topEvent = point.events[point.events.length - 1]
									const tone = dominantTone(point.events)
									const layers = Math.min(3, point.events.length)
									const isActive = activePoint?.id === point.id
									return <button key={point.id} type="button"
										className="cnn-stack"
										data-tone={tone}
										data-layers={layers}
										aria-pressed={isActive}
										aria-label={displayDate.format(new Date(topEvent.timestamp)) + ' · ' + topEvent.snap}
										title={point.events.map(e => e.snap + ': ' + e.title).join('\n')}
										style={{ left: point.x + '%', top: point.y + '%' }}
										onClick={() => setSelectedEventId(topEvent.id)}>
										{layers >= 3 && <span className="cnn-layer cnn-layer-back" data-tone={point.events[0].tone} aria-hidden="true" />}
										{layers >= 2 && <span className="cnn-layer cnn-layer-mid" data-tone={point.events[point.events.length - 2].tone} aria-hidden="true" />}
										<span className="cnn-layer cnn-layer-front" data-tone={tone}>
											<ChannelIcon channel={topEvent.resolvedChannel} size={13} />
											<span className="cnn-label">{topEvent.snap}</span>
										</span>
									</button>
								})}
							</div>
							<span className="date-axis-label">Date</span>
						</div>
					</div>
					<div className="timeline-legend">
						<span className="tone-pill" data-tone="critical">Urgent</span>
						<span className="tone-pill" data-tone="assigned">Assigned</span>
						<span className="tone-pill" data-tone="completed-latest">Latest done</span>
						<span className="tone-pill" data-tone="completed-older">Earlier done</span>
						<span className="timeline-timezone">Europe/Berlin</span>
					</div>
				</> : <p role="status">{events.length ? 'No events match these filters.' : 'No timestamped events recorded.'}</p>}
			</section>

			<section className="lucid-canvas subway-section" aria-labelledby="subway-title">
				<div className="section-heading">
					<h2 id="subway-title">Event flow</h2>
					<span className="muted">Chronological subway track · click any station</span>
				</div>
				{filtered.length ? <>
					<div className="subway-scroll">
						<ol className="subway-track" ref={subwayRef}>
							{filtered.map(event => {
								const selected = activeEvent?.id === event.id
								return <li key={event.id} className="subway-stop">
									<button type="button"
										className="subway-node"
										data-event-id={event.id}
										data-tone={event.tone}
										aria-pressed={selected}
										onClick={() => setSelectedEventId(event.id)}>
										<span className="subway-emblem" data-channel={event.resolvedChannel}>
											<ChannelIcon channel={event.resolvedChannel} size={16} />
										</span>
										<span className="subway-snap">{event.snap}</span>
										<time className="subway-time" dateTime={event.timestamp}>{shortStamp.format(new Date(event.timestamp))}</time>
									</button>
								</li>
							})}
						</ol>
					</div>
					<section className="subway-detail" aria-labelledby="selection-title">
						<div className="subway-detail-head">
							<h2 id="selection-title">Event details</h2>
							{activeEvent && <span className="channel-chip" data-tone={activeEvent.tone}>
								<ChannelIcon channel={activeEvent.resolvedChannel} size={14} />
								{activeEvent.resolvedSourceLabel}
							</span>}
						</div>
						<div aria-live="polite">
							{activeEvent ? <div className="subway-detail-body">
								<time className="muted" dateTime={activeEvent.timestamp}>{displayDate.format(new Date(activeEvent.timestamp))}</time>
								<h3>{activeEvent.title}</h3>
								{activeEvent.detail && <p>{activeEvent.detail}</p>}
							</div> : <p>Select a station to see its details.</p>}
						</div>
					</section>
				</> : <p className="muted">No events on the line yet.</p>}
			</section>
		</div>

		<aside className="voice-studio-rail" aria-label="Voice agent and human in the loop">
			{context}
		</aside>
	</div>
}
