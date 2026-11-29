import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { motion } from 'motion/react'
import { FolderNode } from './folder-node'
import type {
	AnnotatedPlotEvent,
	DateTick,
	ThreadTopic,
	TimeTick,
	TimelinePlotPoint,
	TimelineThreadLine,
} from './situation-timeline-data'

type Size = { width: number; height: number }

const PLACEHOLDER_X_TICKS = 6

function buildHorizontalBrushPath(x0: number, x1: number, y: number): string {
	const len = Math.max(40, x1 - x0)
	const xTip = x1 + Math.min(24, len * 0.03)
	return [
		`M ${(x0 - 6).toFixed(1)} ${(y + 1.1).toFixed(1)}`,
		`C ${(x0 + len * 0.09).toFixed(1)} ${(y - 2.6).toFixed(1)}, ${(x0 + len * 0.34).toFixed(1)} ${(y - 2.8).toFixed(1)}, ${(x0 + len * 0.62).toFixed(1)} ${(y - 1.6).toFixed(1)}`,
		`C ${(x0 + len * 0.82).toFixed(1)} ${(y - 0.9).toFixed(1)}, ${(x1 - len * 0.04).toFixed(1)} ${(y - 1.1).toFixed(1)}, ${xTip.toFixed(1)} ${(y - 0.2).toFixed(1)}`,
		`C ${(x1 - len * 0.05).toFixed(1)} ${(y + 0.9).toFixed(1)}, ${(x0 + len * 0.78).toFixed(1)} ${(y + 1.8).toFixed(1)}, ${(x0 + len * 0.54).toFixed(1)} ${(y + 2.0).toFixed(1)}`,
		`C ${(x0 + len * 0.28).toFixed(1)} ${(y + 2.1).toFixed(1)}, ${(x0 + len * 0.08).toFixed(1)} ${(y + 2.6).toFixed(1)}, ${(x0 - 6).toFixed(1)} ${(y + 1.1).toFixed(1)}`,
		'Z',
	].join(' ')
}

function buildVerticalBrushPath(x: number, yBottom: number, yTop: number): string {
	const len = Math.max(40, yBottom - yTop)
	const yTip = yTop - Math.min(22, len * 0.032)
	return [
		`M ${(x - 1.2).toFixed(1)} ${(yBottom + 6).toFixed(1)}`,
		`C ${(x - 2.8).toFixed(1)} ${(yBottom - len * 0.1).toFixed(1)}, ${(x - 2.4).toFixed(1)} ${(yBottom - len * 0.36).toFixed(1)}, ${(x - 1.6).toFixed(1)} ${(yBottom - len * 0.64).toFixed(1)}`,
		`C ${(x - 0.9).toFixed(1)} ${(yBottom - len * 0.83).toFixed(1)}, ${(x - 1.1).toFixed(1)} ${(yTop + len * 0.05).toFixed(1)}, ${(x + 0.2).toFixed(1)} ${yTip.toFixed(1)}`,
		`C ${(x + 0.9).toFixed(1)} ${(yTop + len * 0.06).toFixed(1)}, ${(x + 1.8).toFixed(1)} ${(yBottom - len * 0.8).toFixed(1)}, ${(x + 1.9).toFixed(1)} ${(yBottom - len * 0.56).toFixed(1)}`,
		`C ${(x + 2.1).toFixed(1)} ${(yBottom - len * 0.3).toFixed(1)}, ${(x + 2.5).toFixed(1)} ${(yBottom - len * 0.09).toFixed(1)}, ${(x - 1.2).toFixed(1)} ${(yBottom + 6).toFixed(1)}`,
		'Z',
	].join(' ')
}

function buildOriginDabPath(x: number, y: number): string {
	return [
		`M ${(x - 4.8).toFixed(1)} ${(y + 1.2).toFixed(1)}`,
		`C ${(x - 2.2).toFixed(1)} ${(y - 3.6).toFixed(1)}, ${(x + 4.1).toFixed(1)} ${(y - 3.9).toFixed(1)}, ${(x + 5.4).toFixed(1)} ${(y - 0.5).toFixed(1)}`,
		`C ${(x + 3.6).toFixed(1)} ${(y + 3.8).toFixed(1)}, ${(x - 1.9).toFixed(1)} ${(y + 4.3).toFixed(1)}, ${(x - 4.8).toFixed(1)} ${(y + 1.2).toFixed(1)}`,
		'Z',
	].join(' ')
}

interface MidpointArrow {
	readonly x: number
	readonly y: number
	readonly angleDeg: number
}

function buildCurveAndAnchors(coords: Array<{ x: number; y: number }>): {
	path: string
	labelX: number
	labelY: number
	arrows: MidpointArrow[]
} {
	if (coords.length < 2) return { path: '', labelX: 0, labelY: 0, arrows: [] }
	const parts: string[] = [`M ${coords[0].x.toFixed(1)} ${coords[0].y.toFixed(1)}`]
	const arrows: MidpointArrow[] = []
	let bestDist = -1
	let labelX = (coords[0].x + coords[1].x) / 2
	let labelY = (coords[0].y + coords[1].y) / 2

	for (let i = 1; i < coords.length; i += 1) {
		const prev = coords[i - 1]
		const curr = coords[i]
		const dx = curr.x - prev.x
		const dy = curr.y - prev.y
		const dist = Math.hypot(dx, dy)
		const cx = prev.x + dx * 0.5
		parts.push(`C ${cx.toFixed(1)} ${prev.y.toFixed(1)}, ${cx.toFixed(1)} ${curr.y.toFixed(1)}, ${curr.x.toFixed(1)} ${curr.y.toFixed(1)}`)

		const mx = 0.5 * (prev.x + curr.x)
		const my = 0.5 * (prev.y + curr.y)
		const tx = 0.75 * dx
		const ty = 1.5 * dy
		if (dist > 140) {
			arrows.push({
				x: mx,
				y: my,
				angleDeg: (Math.atan2(ty, tx) * 180) / Math.PI,
			})
		}

		if (dist > bestDist) {
			bestDist = dist
			labelX = mx
			labelY = Math.abs(dy) > 40 ? my + 12 : my - 18
		}
	}
	return { path: parts.join(' '), labelX, labelY, arrows }
}

export function TimelineAxes({
	points,
	threadLines,
	dateTicks,
	timeTicks,
	dataKey,
	hoveredThread,
	selectedEventId,
	onHoverThread,
	onSelectThread,
	onSelectEvent,
}: {
	points: TimelinePlotPoint[]
	threadLines: TimelineThreadLine[]
	dateTicks: DateTick[]
	timeTicks: TimeTick[]
	dataKey: string
	hoveredThread: ThreadTopic | null
	selectedEventId: string | null
	onHoverThread: (threadId: ThreadTopic | null) => void
	onSelectThread: (threadId: ThreadTopic) => void
	onSelectEvent: (ev: AnnotatedPlotEvent) => void
}) {
	const stageRef = useRef<HTMLDivElement>(null)
	const [size, setSize] = useState<Size>({ width: 0, height: 0 })
	const [activeStackId, setActiveStackId] = useState<string | null>(null)
	const rawId = useId()
	const filterId = `brush-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`

	const handleHoverNode = (payload: { pointId: string; threadId: ThreadTopic; isStack: boolean } | null) => {
		if (!payload) {
			setActiveStackId(null)
			onHoverThread(null)
			return
		}
		setActiveStackId(payload.isStack ? payload.pointId : null)
		onHoverThread(payload.threadId)
	}

	useEffect(() => {
		const el = stageRef.current
		if (!el) return
		const update = () => {
			const rect = el.getBoundingClientRect()
			const nextWidth = Math.round(rect.width)
			const nextHeight = Math.round(rect.height)
			setSize(prev => (prev.width === nextWidth && prev.height === nextHeight ? prev : { width: nextWidth, height: nextHeight }))
		}
		update()
		const observer = new ResizeObserver(update)
		observer.observe(el)
		return () => observer.disconnect()
	}, [])

	const width = size.width
	const height = size.height
	const ready = width >= 120 && height >= 120

	const padLeft = Math.max(66, Math.min(86, Math.round(width * 0.095)))
	const padRight = Math.max(28, Math.min(48, Math.round(width * 0.05)))
	const padTop = Math.max(44, Math.min(58, Math.round(height * 0.075)))
	const padBottom = Math.max(58, Math.min(72, Math.round(height * 0.095)))

	const originX = padLeft
	const originY = Math.max(padTop + 40, height - padBottom)
	const endX = Math.max(originX + 40, width - padRight)
	const topY = padTop
	const plotW = endX - originX
	const plotH = originY - topY

	const insetX = Math.min(76, Math.max(48, plotW * 0.1))
	const insetY = Math.min(58, Math.max(40, plotH * 0.1))
	const usableW = Math.max(20, plotW - insetX * 2)
	const usableH = Math.max(20, plotH - insetY * 2)

	const placedPoints = useMemo(() => {
		return points.map(point => ({
			point,
			x: originX + insetX + point.xRatio * usableW,
			y: topY + insetY + point.yRatio * usableH,
		}))
	}, [points, originX, insetX, usableW, topY, insetY, usableH])

	const placedTicks = useMemo(() => {
		const raw = dateTicks.map(tick => ({
			...tick,
			x: originX + insetX + tick.xRatio * usableW,
		}))
		if (raw.length <= 2) return raw
		const minGap = 68
		const last = raw[raw.length - 1]
		const kept = [raw[0]]
		for (let i = 1; i < raw.length - 1; i += 1) {
			const candidate = raw[i]
			const prev = kept[kept.length - 1]
			if (candidate.x - prev.x >= minGap && last.x - candidate.x >= minGap) {
				kept.push(candidate)
			}
		}
		if (last.x - kept[kept.length - 1].x >= 44) {
			kept.push(last)
		} else {
			kept[kept.length - 1] = last
		}
		return kept
	}, [dateTicks, originX, insetX, usableW])

	const placedTimeTicks = useMemo(() => {
		return timeTicks.map(tick => ({
			...tick,
			y: topY + insetY + tick.yRatio * usableH,
		}))
	}, [timeTicks, topY, insetY, usableH])

	const placedThreads = useMemo(() => {
		const byId = new Map(placedPoints.map(item => [item.point.id, item]))
		return threadLines
			.map(line => {
				const coords = line.pointIds
					.map(id => byId.get(id))
					.filter((item): item is NonNullable<typeof item> => item !== undefined)
				const geom = buildCurveAndAnchors(coords)
				return {
					...line,
					...geom,
				}
			})
			.filter(line => line.path.length > 0)
	}, [placedPoints, threadLines])

	return (
		<div ref={stageRef} className="sit-plot-stage">
			{ready ? (
				<>
					<svg
						className="sit-plot-svg"
						width={width}
						height={height}
						viewBox={`0 0 ${width} ${height}`}
						role="img"
						aria-label="Timeline plot: Time on vertical axis, Date on horizontal axis"
					>
						<defs>
							<filter id={filterId} x="-6%" y="-6%" width="112%" height="112%">
								<feTurbulence
									type="fractalNoise"
									baseFrequency="0.028 0.085"
									numOctaves={3}
									seed={7}
									result="noise"
								/>
								<feDisplacementMap
									in="SourceGraphic"
									in2="noise"
									scale={1.4}
									xChannelSelector="R"
									yChannelSelector="G"
								/>
							</filter>
						</defs>

						<g className="sit-plot-guides" aria-hidden="true">
							{placedTimeTicks.map((tick, idx) => (
								<motion.line
									key={`guide-${tick.minutes}`}
									className="sit-plot-guide-line"
									x1={originX + 8}
									y1={tick.y}
									x2={endX}
									y2={tick.y}
									initial={{ pathLength: 0, opacity: 0 }}
									animate={{ pathLength: 1, opacity: 1 }}
									transition={{ duration: 0.65, delay: 0.12 + idx * 0.05, ease: [0.16, 1, 0.3, 1] }}
								/>
							))}
							{placedTicks.map((tick, idx) => (
								<motion.line
									key={`vguide-${tick.ts}`}
									className="sit-plot-vguide-line"
									x1={tick.x}
									y1={topY + 14}
									x2={tick.x}
									y2={originY - 6}
									initial={{ opacity: 0 }}
									animate={{ opacity: 1 }}
									transition={{ duration: 0.5, delay: 0.18 + idx * 0.04 }}
								/>
							))}
						</g>

						{placedThreads.length > 0 ? (
							<g className="sit-plot-trajectory">
								{placedThreads.map((line, idx) => {
									const isHighlighted = hoveredThread === line.threadId
									const isDimmed = hoveredThread !== null && hoveredThread !== line.threadId
									const edgeLabel = line.problemTitle.length > 34
										? `${line.problemTitle.slice(0, 32).trimEnd()}…`
										: line.problemTitle
									const pillW = Math.max(82, Math.min(228, edgeLabel.length * 6.4 + 24))
									const pillX = Math.max(originX + pillW / 2 + 8, Math.min(endX - pillW / 2 - 4, line.labelX))
									const pillY = Math.max(topY + 14, Math.min(originY - 14, line.labelY))
									return (
										<g key={`thread-${dataKey}-${line.threadId}`}>
											<motion.path
												className="sit-plot-curve-halo"
												d={line.path}
												stroke={line.color}
												initial={{ pathLength: 0, opacity: 0 }}
												animate={{
													pathLength: 1,
													opacity: isDimmed ? 0.03 : isHighlighted ? 0.22 : 0.1,
												}}
												transition={{
													pathLength: { duration: 0.85, delay: 0.22 + idx * 0.1, ease: [0.16, 1, 0.3, 1] },
													opacity: { duration: 0.24 },
												}}
											/>
											<motion.path
												className={`sit-plot-curve${isHighlighted ? ' is-active' : ''}`}
												data-thread={line.threadId}
												d={line.path}
												stroke={line.color}
												strokeDasharray={line.dashed ? '6 5' : undefined}
												initial={{ pathLength: 0, opacity: 0 }}
												animate={{
													pathLength: 1,
													opacity: isDimmed ? 0.16 : isHighlighted ? 1 : 0.78,
												}}
												transition={{
													pathLength: { duration: 0.85, delay: 0.22 + idx * 0.1, ease: [0.16, 1, 0.3, 1] },
													opacity: { duration: 0.24 },
												}}
											/>
											<path
												className="sit-plot-curve-hit"
												d={line.path}
												fill="none"
												stroke="transparent"
												strokeWidth={22}
												onMouseEnter={() => onHoverThread(line.threadId)}
												onMouseLeave={() => onHoverThread(null)}
												onClick={() => onSelectThread(line.threadId)}
											/>
											{line.arrows.map((arrow, aIdx) => (
												<g key={aIdx} transform={`translate(${arrow.x.toFixed(1)} ${arrow.y.toFixed(1)}) rotate(${arrow.angleDeg.toFixed(1)})`} style={{ pointerEvents: 'none' }}>
													<motion.g
														initial={{ opacity: 0, scale: 0.5 }}
														animate={{ opacity: isDimmed ? 0.12 : isHighlighted ? 1 : 0.86, scale: 1 }}
														transition={{ duration: 0.36, delay: 0.56 + idx * 0.1 }}
													>
														<circle cx="0" cy="0" r="7" fill="#f3f5f9" stroke={line.color} strokeWidth="1.2" opacity="0.96" />
														<path
															d="M -2.2 -2.6 L 2.4 0 L -2.2 2.6"
															fill="none"
															stroke={line.color}
															strokeWidth="1.5"
															strokeLinecap="round"
															strokeLinejoin="round"
														/>
													</motion.g>
												</g>
											))}
											<g
												className="sit-edge-pill-btn"
												role="button"
												tabIndex={0}
												aria-label={`Inspect ${line.problemTitle}`}
												transform={`translate(${pillX.toFixed(1)} ${pillY.toFixed(1)})`}
												onMouseEnter={() => onHoverThread(line.threadId)}
												onMouseLeave={() => onHoverThread(null)}
												onFocus={() => onHoverThread(line.threadId)}
												onBlur={() => onHoverThread(null)}
												onClick={() => onSelectThread(line.threadId)}
												onKeyDown={e => {
													if (e.key === 'Enter' || e.key === ' ') {
														e.preventDefault()
														onSelectThread(line.threadId)
													}
												}}
											>
												<motion.g
													initial={{ opacity: 0, y: 4 }}
													animate={{ opacity: isDimmed ? 0.14 : isHighlighted ? 1 : 0.96, y: 0 }}
													transition={{ duration: 0.35, delay: 0.55 + idx * 0.1 }}
												>
													<rect
														x={-pillW / 2}
														y="-11"
														width={pillW}
														height="22"
														rx="11"
														fill={isHighlighted ? '#ffffff' : '#f3f5f9'}
														stroke={line.color}
														strokeOpacity={isHighlighted ? 0.85 : 0.42}
														strokeWidth={isHighlighted ? 1.4 : 1}
													/>
													<text
														className="sit-edge-locator"
														x="0"
														y="3.8"
														textAnchor="middle"
														fill={line.color}
													>
														{edgeLabel}
													</text>
												</motion.g>
											</g>
										</g>
									)
								})}
							</g>
						) : null}

						<g className="sit-plot-brush-group" filter={`url(#${filterId})`}>
							<path
								className="sit-plot-brush-axis sit-plot-brush-y"
								d={buildVerticalBrushPath(originX, originY, topY)}
							/>
							<path
								className="sit-plot-brush-axis sit-plot-brush-x"
								d={buildHorizontalBrushPath(originX, endX, originY)}
							/>

							{placedTimeTicks.map(tick => (
								<path
									key={`ytick-${tick.minutes}`}
									className="sit-plot-tick-stroke"
									d={`M ${(originX - 9).toFixed(1)} ${tick.y.toFixed(1)} L ${(originX - 1).toFixed(1)} ${tick.y.toFixed(1)}`}
								/>
							))}

							{placedTicks.length > 0
								? placedTicks.map(tick => (
									<path
										key={`xtick-date-${tick.ts}`}
										className="sit-plot-tick-stroke"
										d={`M ${tick.x.toFixed(1)} ${(originY + 2).toFixed(1)} L ${tick.x.toFixed(1)} ${(originY + 10).toFixed(1)}`}
									/>
								))
								: Array.from({ length: PLACEHOLDER_X_TICKS }, (_, idx) => {
									const ratio = (idx + 1) / (PLACEHOLDER_X_TICKS + 1)
									const x = originX + plotW * ratio
									return (
										<path
											key={`xtick-${idx}`}
											className="sit-plot-tick-stroke"
											d={`M ${x.toFixed(1)} ${(originY + 2).toFixed(1)} L ${x.toFixed(1)} ${(originY + 10).toFixed(1)}`}
										/>
									)
								})}

							<motion.path
								className="sit-plot-origin-dab"
								d={buildOriginDabPath(originX, originY)}
								initial={{ scale: 0, opacity: 0 }}
								animate={{ scale: 1, opacity: 0.94 }}
								transition={{ duration: 0.4, delay: 0.08, ease: [0.16, 1, 0.3, 1] }}
								style={{ transformOrigin: `${originX}px ${originY}px` }}
							/>
						</g>

						<g className="sit-plot-labels">
							<text
								className="sit-plot-axis-title"
								x={originX - 14}
								y={topY - 14}
								textAnchor="end"
							>
								Time
							</text>

							{placedTimeTicks.map((tick, idx) => (
								<motion.text
									key={`ylabel-${tick.minutes}`}
									className="sit-plot-tick-label"
									x={originX - 16}
									y={tick.y + 4}
									textAnchor="end"
									initial={{ opacity: 0, x: -4 }}
									animate={{ opacity: 1, x: 0 }}
									transition={{ duration: 0.32, delay: 0.14 + idx * 0.04 }}
								>
									{tick.label}
								</motion.text>
							))}

							{placedTicks.map((tick, idx) => (
								<motion.text
									key={`xlabel-${tick.ts}`}
									className="sit-plot-tick-label"
									x={tick.x}
									y={originY + 26}
									textAnchor="middle"
									initial={{ opacity: 0, y: 6 }}
									animate={{ opacity: 1, y: 0 }}
									transition={{ duration: 0.36, delay: 0.22 + idx * 0.05 }}
								>
									{tick.label}
								</motion.text>
							))}

							<text
								className="sit-plot-axis-title"
								x={endX}
								y={originY + 46}
								textAnchor="end"
							>
								Date
							</text>
						</g>
					</svg>

					<div className="sit-plot-nodes" key={dataKey}>
						{placedPoints.map(({ point, x, y }, index) => (
							<FolderNode
								key={point.id}
								point={point}
								x={x}
								y={y}
								index={index}
								dimmed={hoveredThread !== null && hoveredThread !== point.threadId}
								selected={selectedEventId !== null && point.events.some(ev => ev.id === selectedEventId)}
								neighborTranslucent={activeStackId !== null && activeStackId !== point.id}
								onHoverNode={handleHoverNode}
								onSelectEvent={onSelectEvent}
							/>
						))}
					</div>
				</>
			) : null}
		</div>
	)
}
