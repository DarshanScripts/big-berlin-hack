import { useCallback, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { AnimatePresence, MotionConfig, motion } from 'motion/react'
import { request } from './api'
import { usePoll } from './hooks'
import { situationSchema } from './ops-data'
import { buildTimelinePlot, toneLabel } from './situation-timeline-data'
import type { AnnotatedPlotEvent, ThreadTopic } from './situation-timeline-data'
import { SubwayTracePanel } from './subway-trace'
import { TimelineAxes } from './timeline-axes'
import { useOpsLive } from './ops-live'
import { VoicePanel } from './voice-panel'
import { TicketDashboard } from './ticket-dashboard'
import './situation-canvas.css'

const DEFAULT_SPLIT = 68
const MIN_SPLIT = 36
const MAX_SPLIT = 84
const STEP_SPLIT = 3

function clampSplit(value: number): number {
	return Math.min(MAX_SPLIT, Math.max(MIN_SPLIT, Math.round(value * 10) / 10))
}

export function SituationCanvasPage({ situationId }: { situationId: string }) {
	const gridRef = useRef<HTMLDivElement>(null)
	const [dashboardOpen, setDashboardOpen] = useState(false)
	const [splitPct, setSplitPct] = useState<number>(DEFAULT_SPLIT)
	const [dragging, setDragging] = useState(false)
	const [hoveredThread, setHoveredThread] = useState<ThreadTopic | null>(null)
	const [selectedTrace, setSelectedTrace] = useState<{ threadId: ThreadTopic; eventId: string } | null>(null)
	const rawId = useId()
	const dividerFilterId = `divider-brush-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`

	const load = useCallback(
		() => request(`/api/ops/situations/${encodeURIComponent(situationId)}?scope=unit`, situationSchema),
		[situationId],
	)
	const { data, error, refresh } = usePoll(load, 5000)
	useOpsLive(() => void refresh())

	const { points, threadLines, threadLegend, dateTicks, timeTicks } = useMemo(
		() => buildTimelinePlot(data?.events ?? [], data?.units ?? []),
		[data?.events, data?.units],
	)

	const dataKey = useMemo(
		() => `${situationId}:${points.map(p => `${p.id}-${p.dominantTone}`).join('|')}`,
		[situationId, points],
	)

	const activeTrace = useMemo(() => {
		if (!selectedTrace) return null
		const threadEvents = points
			.filter(point => point.threadId === selectedTrace.threadId)
			.flatMap(point => point.events)
		if (!threadEvents.length) return null
		const legendEntry = threadLegend.find(item => item.threadId === selectedTrace.threadId)
		const lineEntry = threadLines.find(item => item.threadId === selectedTrace.threadId)
		const selectedEv = threadEvents.find(ev => ev.id === selectedTrace.eventId) ?? threadEvents[threadEvents.length - 1]
		return {
			threadId: selectedTrace.threadId,
			events: threadEvents,
			selectedEventId: selectedEv.id,
			tone: lineEntry?.tone ?? legendEntry?.tone ?? selectedEv.tone,
			problemTitle: lineEntry?.problemTitle ?? legendEntry?.problemTitle ?? selectedEv.snap,
			color: lineEntry?.color ?? legendEntry?.color ?? '#4a88b5',
			locator: lineEntry?.locator ?? legendEntry?.locator ?? threadEvents[0].locator,
		}
	}, [selectedTrace, points, threadLegend, threadLines])

	const apartmentTitle = data?.units[0] ?? data?.title ?? situationId
	const activeTitle = activeTrace ? activeTrace.problemTitle : apartmentTitle
	const issueCount = data?.relatedSituations?.length ?? 0

	const handleSelectEvent = useCallback((ev: AnnotatedPlotEvent) => {
		setSelectedTrace({ threadId: ev.threadId, eventId: ev.id })
	}, [])

	const handleSelectLegendThread = useCallback((threadId: ThreadTopic) => {
		if (selectedTrace?.threadId === threadId) {
			setSelectedTrace(null)
			return
		}
		const threadEvents = points
			.filter(point => point.threadId === threadId)
			.flatMap(point => point.events)
		const latest = threadEvents.at(-1)
		if (latest) setSelectedTrace({ threadId, eventId: latest.id })
	}, [points, selectedTrace?.threadId])

	const updateSplitFromClientX = useCallback((clientX: number) => {
		const grid = gridRef.current
		if (!grid) return
		const rect = grid.getBoundingClientRect()
		if (rect.width <= 0) return
		const pct = ((clientX - rect.left) / rect.width) * 100
		setSplitPct(clampSplit(pct))
	}, [])

	const handlePointerDown = (event: PointerEvent<HTMLDivElement>) => {
		event.currentTarget.setPointerCapture(event.pointerId)
		setDragging(true)
		updateSplitFromClientX(event.clientX)
	}

	const handlePointerMove = (event: PointerEvent<HTMLDivElement>) => {
		if (!dragging) return
		updateSplitFromClientX(event.clientX)
	}

	const handlePointerUp = (event: PointerEvent<HTMLDivElement>) => {
		if (!dragging) return
		if (event.currentTarget.hasPointerCapture(event.pointerId)) {
			event.currentTarget.releasePointerCapture(event.pointerId)
		}
		setDragging(false)
	}

	const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
		if (event.key === 'ArrowLeft') {
			event.preventDefault()
			setSplitPct(prev => clampSplit(prev - STEP_SPLIT))
		} else if (event.key === 'ArrowRight') {
			event.preventDefault()
			setSplitPct(prev => clampSplit(prev + STEP_SPLIT))
		} else if (event.key === 'Home') {
			event.preventDefault()
			setSplitPct(MIN_SPLIT)
		} else if (event.key === 'End') {
			event.preventDefault()
			setSplitPct(MAX_SPLIT)
		} else if (event.key === 'Enter' || event.key === ' ') {
			event.preventDefault()
			setSplitPct(DEFAULT_SPLIT)
		}
	}

	const effectiveHoverThread = hoveredThread ?? selectedTrace?.threadId ?? null

	return (
		<MotionConfig reducedMotion="user">
			<div className={`sit-canvas${dragging ? ' is-resizing' : ''}`} data-situation-id={situationId}>
				<div
					ref={gridRef}
					className="sit-split"
					style={{ gridTemplateColumns: `minmax(0, ${splitPct}fr) 28px minmax(0, ${(100 - splitPct).toFixed(1)}fr)` }}
				>
					<section className="sit-col sit-col-timeline" aria-label="Timeline plot">
						<div className="sit-plot-header">
							<div className="sit-plot-heading">
								<AnimatePresence mode="wait">
									<motion.h1
										key={activeTitle}
										className="sit-plot-title"
										initial={{ opacity: 0, y: 4 }}
										animate={{ opacity: 1, y: 0 }}
										exit={{ opacity: 0, y: -4 }}
										transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
									>
										{activeTitle}
									</motion.h1>
								</AnimatePresence>
								{activeTrace ? (
									<>
										<span className="sit-status-pill" data-tone={activeTrace.tone}>
											{toneLabel(activeTrace.tone)}
										</span>
										<button
											type="button"
											className="sit-heading-back"
											onClick={() => setSelectedTrace(null)}
										>
											← {apartmentTitle}
										</button>
									</>
								) : (
									<span className="sit-plot-code">
										{issueCount > 1
											? `${issueCount} active issues · All activity`
											: data
												? `${data.id} · All activity`
												: situationId}
									</span>
								)}
							</div>

							<button className="ticket-dashboard-trigger" type="button" onClick={() => setDashboardOpen(true)}>Dashboard</button>
							<div className="sit-header-bar" role="region" aria-label="Timeline key">
								<div className="sit-legend" aria-label="Status key">
									<span className="sit-legend-item" data-tone="completed-older">Completed</span>
									<span className="sit-legend-item" data-tone="completed-latest">Accomplished</span>
									<span className="sit-legend-item" data-tone="assigned">Pending</span>
									<span className="sit-legend-item" data-tone="critical">Critical</span>
								</div>

								{threadLegend.length > 0 ? (
									<div className="sit-thread-legend" aria-label="Timeline problems and tracks">
										{threadLegend.map(entry => (
											<button
												key={entry.threadId}
												type="button"
												className={`sit-thread-legend-item${effectiveHoverThread === entry.threadId ? ' is-active' : ''}${selectedTrace?.threadId === entry.threadId ? ' is-selected' : ''}`}
												data-connected={entry.connected ? 'true' : 'false'}
												aria-pressed={selectedTrace?.threadId === entry.threadId}
												onMouseEnter={() => setHoveredThread(entry.threadId)}
												onMouseLeave={() => setHoveredThread(null)}
												onFocus={() => setHoveredThread(entry.threadId)}
												onBlur={() => setHoveredThread(null)}
												onClick={() => handleSelectLegendThread(entry.threadId)}
											>
												{entry.connected ? (
													<span
														className={`sit-thread-swatch${entry.dashed ? ' is-dashed' : ''}`}
														style={{ borderTopColor: entry.color }}
														aria-hidden="true"
													/>
												) : (
													<span className="sit-thread-solo" aria-hidden="true" />
												)}
												<span className="sit-thread-locator">{entry.problemTitle}</span>
											</button>
										))}
									</div>
								) : null}
							</div>
						</div>

						{error && !data ? (
							<p className="sit-plot-notice" role="status">{error}</p>
						) : null}

						<div className={`sit-plot-body${activeTrace ? ' has-trace' : ''}`}>
							<TimelineAxes
								points={points}
								threadLines={threadLines}
								dateTicks={dateTicks}
								timeTicks={timeTicks}
								dataKey={dataKey}
								hoveredThread={effectiveHoverThread}
								selectedEventId={activeTrace?.selectedEventId ?? null}
								onHoverThread={setHoveredThread}
								onSelectThread={handleSelectLegendThread}
								onSelectEvent={handleSelectEvent}
							/>
						</div>

						<AnimatePresence>
							{activeTrace ? (
								<SubwayTracePanel
									events={activeTrace.events}
									selectedEventId={activeTrace.selectedEventId}
									threadColor={activeTrace.color}
									threadLocator={activeTrace.locator}
									onSelectEvent={eventId => setSelectedTrace(prev => (prev ? { ...prev, eventId } : null))}
									onClose={() => setSelectedTrace(null)}
								/>
							) : null}
						</AnimatePresence>
					</section>

					<div
						className="sit-divider"
						role="separator"
						tabIndex={0}
						aria-orientation="vertical"
						aria-label="Resize timeline and voice agent columns"
						aria-valuemin={MIN_SPLIT}
						aria-valuemax={MAX_SPLIT}
						aria-valuenow={Math.round(splitPct)}
						onPointerDown={handlePointerDown}
						onPointerMove={handlePointerMove}
						onPointerUp={handlePointerUp}
						onPointerCancel={handlePointerUp}
						onDoubleClick={() => setSplitPct(DEFAULT_SPLIT)}
						onKeyDown={handleKeyDown}
					>
						<svg
							className="sit-divider-svg"
							viewBox="0 0 28 1000"
							preserveAspectRatio="none"
							aria-hidden="true"
						>
							<defs>
								<filter id={dividerFilterId} x="-40%" y="-2%" width="180%" height="104%">
									<feTurbulence
										type="fractalNoise"
										baseFrequency="0.16 0.025"
										numOctaves={2}
										seed={13}
										result="noise"
									/>
									<feDisplacementMap
										in="SourceGraphic"
										in2="noise"
										scale={1.8}
										xChannelSelector="R"
										yChannelSelector="G"
									/>
								</filter>
							</defs>
							<g filter={`url(#${dividerFilterId})`}>
								<path
									className="sit-divider-stroke"
									d="M 14.0 8 C 11.8 180, 15.8 460, 13.0 740 C 12.2 860, 14.2 952, 13.9 992 C 15.3 952, 16.0 860, 15.9 740 C 17.5 460, 14.9 180, 14.0 8 Z"
								/>
								<path
									className="sit-divider-grip"
									d="M 8.5 480 L 8.5 520 M 19.5 485 L 19.5 515"
								/>
							</g>
						</svg>
					</div>

					<VoicePanel scope={{ type: 'situation', id: situationId, caseIds: data?.liveCaseIds ?? [] }} />
					{dashboardOpen && <TicketDashboard caseIds={data?.liveCaseIds ?? []} unitIds={data?.unitIds ?? []} onClose={() => setDashboardOpen(false)} />}
				</div>
			</div>
		</MotionConfig>
	)
}
