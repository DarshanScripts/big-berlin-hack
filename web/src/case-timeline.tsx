import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'

const kinds = {
	case: 'Case', message: 'Message', call: 'Call', transcript: 'Transcript',
	repair: 'Work', update: 'Update', suggestion: 'Suggestion', reservation: 'Reservation',
} as const

export type TimelineEvent = {
	id: string
	kind: keyof typeof kinds
	timestamp: string
	title: string
	detail: string
}

const dayMs = 24 * 60 * 60 * 1000
const localDate = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Berlin', year: 'numeric', month: '2-digit', day: '2-digit' })
const localTime = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Berlin', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const tickDate = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short' })
const displayDate = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Berlin', dateStyle: 'medium', timeStyle: 'short' })
const hours = [24, 18, 12, 6, 0]
const plotY = (minutes: number) => 5 + 90 * (1 - minutes / 1440)

type Point = { id: string; x: number; y: number; events: TimelineEvent[] }
const datePosition = (value: Date) => Date.parse(localDate.format(value) + 'T00:00:00Z')

function plotEvents(events: TimelineEvent[], period: string, kind: string) {
	const sorted = events.map(event => ({ event, date: new Date(event.timestamp) }))
		.filter(({ date }) => Number.isFinite(date.getTime()))
		.sort((a, b) => a.date.getTime() - b.date.getTime())
	const end = sorted.length ? datePosition(sorted[sorted.length - 1].date) : 0
	const oldest = sorted.length ? datePosition(sorted[0].date) : 0
	const start = period === 'all' ? oldest : Math.max(oldest, end - (Number(period) - 1) * dayMs)
	const span = (end - start) / dayMs
	const x = (day: number) => span ? 7 + 86 * (day - start) / (end - start) : 50
	const points: Point[] = []
	const latestByDay = new Map<number, { minute: number; point: Point }>()
	for (const { event, date } of sorted) {
		const day = datePosition(date)
		if (day < start || (kind !== 'all' && event.kind !== kind)) continue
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
	const tickInterval = Math.max(1, Math.ceil(span / 6))
	for (let offset = 0; offset <= span; offset += tickInterval) {
		const day = start + offset * dayMs
		ticks.push({ day, x: x(day) })
	}
	if (ticks.length && ticks[ticks.length - 1].day !== end && span) ticks.push({ day: end, x: x(end) })
	return { points, ticks, width: Math.max(500, span * 36) }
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
			context.lineWidth = 2
			context.strokeStyle = '#cbd2df'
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

export function CaseTimeline({ events, context }: { events: TimelineEvent[]; context: ReactNode }) {
	const [period, setPeriod] = useState('7')
	const [kind, setKind] = useState('all')
	const [selected, setSelected] = useState<string>()
	const { points, ticks, width } = useMemo(() => plotEvents(events, period, kind), [events, period, kind])
	const active = points.find(point => point.id === selected) ?? points.at(-1)
	const activeKinds = [...new Set(events.map(event => event.kind))]
	return <div className="case-timeline-layout">
		<section className="card timeline-card" aria-labelledby="timeline-title">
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
								const first = point.events[0]
								return <button key={point.id} type="button" className="timeline-point" data-kind={first.kind}
									aria-pressed={active?.id === point.id}
									aria-label={displayDate.format(new Date(first.timestamp)) + ' · ' +
										(point.events.length > 1 ? point.events.length + ' events' : first.title)}
									title={first.title} style={{ left: point.x + '%', top: point.y + '%' }}
									onClick={() => setSelected(point.id)}>
									{point.events.length > 1 ? point.events.length : <span aria-hidden="true">●</span>}
								</button>
							})}
						</div>
						<span className="date-axis-label">Date</span>
					</div>
				</div>
				<div className="timeline-legend">
					{activeKinds.map(value => <span key={value} data-kind={value}>{kinds[value]}</span>)}
					<span className="timeline-timezone">Europe/Berlin</span>
				</div>
			</> : <p role="status">{events.length ? 'No events match these filters.' : 'No timestamped events recorded.'}</p>}
		</section>
		<aside className="timeline-rail" aria-label="Case details">
			<section className="card timeline-selection" aria-labelledby="selection-title">
				<h2 id="selection-title">Event details</h2>
				<div aria-live="polite">
					{active ? <ol className="records timeline-event-list">
						{active.events.map(event => <li key={event.id}>
							<time className="muted" dateTime={event.timestamp}>{displayDate.format(new Date(event.timestamp))}</time>
							<h3>{event.title}</h3>
							{event.detail && <p>{event.detail}</p>}
						</li>)}
					</ol> : <p>Select an event to see its details.</p>}
				</div>
			</section>
			{context}
		</aside>
	</div>
}
