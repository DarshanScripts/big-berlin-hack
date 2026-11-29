import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { classifyUnitRegion } from './ops-data'
import type { PortfolioSharedLink, PortfolioUnit, UrgencyRegion } from './ops-data'

type Size = { width: number; height: number }

type PlacedUnit = {
	unit: PortfolioUnit
	region: UrgencyRegion
	shortCaption: string
	signals: Array<{ label: string; kind: 'critical' | 'warning' | 'info' }>
	xRatio: number
	yRatio: number
}

const REGION_LABEL: Record<UrgencyRegion, string> = {
	critical: 'Critical',
	elevated: 'Elevated',
	routine: 'Routine',
}

const SOOTHING_EASE = [0.16, 1, 0.3, 1] as const
const SOFT_SPRING = { type: 'spring' as const, stiffness: 175, damping: 22, mass: 0.96 }

function buildUnitSignals(unit: PortfolioUnit): Array<{ label: string; kind: 'critical' | 'warning' | 'info' }> {
	const out: Array<{ label: string; kind: 'critical' | 'warning' | 'info' }> = []
	if (unit.lock?.critical && unit.lock.batteryLevel != null) {
		out.push({ label: `${unit.lock.batteryLevel}% lock`, kind: 'critical' })
	}
	if (unit.conflicts.length > 0) {
		out.push({ label: 'Overlap', kind: 'critical' })
	}
	if (unit.unreadEmails.length > 0) {
		out.push({
			label: unit.unreadEmails.length > 1 ? `${unit.unreadEmails.length} unread` : 'Unread mail',
			kind: 'warning',
		})
	}
	if (unit.situations.length > 1) {
		out.push({ label: `${unit.situations.length} issues`, kind: 'info' })
	}
	return out
}

function buildAxisBounds(units: PortfolioUnit[]) {
	if (!units.length) {
		return { minP: 40, maxP: 88, minU: 35, maxU: 95 }
	}
	const ps = units.map(u => u.priorityScore)
	const us = units.map(u => u.urgencyScore)
	const minP = Math.max(0, Math.floor((Math.min(...ps) - 4) / 4) * 4)
	const maxP = Math.min(100, Math.ceil((Math.max(...ps) + 4) / 4) * 4)
	const minU = Math.max(0, Math.floor((Math.min(...us) - 5) / 5) * 5)
	const maxU = Math.min(100, Math.ceil((Math.max(...us) + 5) / 5) * 5)
	return {
		minP,
		maxP: Math.max(minP + 20, maxP),
		minU,
		maxU: Math.max(minU + 20, maxU),
	}
}

function layoutUnits(
	units: PortfolioUnit[],
	bounds: { minP: number; maxP: number; minU: number; maxU: number },
): PlacedUnit[] {
	if (!units.length) return []
	const spanP = bounds.maxP - bounds.minP
	const spanU = bounds.maxU - bounds.minU

	const nodes: PlacedUnit[] = units.map(unit => {
		const propWord = unit.propertyName.split(/\s+/)[0] || unit.propertyName
		const shortCaption = `${propWord} ${unit.aptCode}`
		return {
			unit,
			region: classifyUnitRegion(unit),
			shortCaption,
			signals: buildUnitSignals(unit),
			xRatio: Math.max(0.06, Math.min(0.94, (unit.priorityScore - bounds.minP) / spanP)),
			yRatio: Math.max(0.07, Math.min(0.93, 1 - (unit.urgencyScore - bounds.minU) / spanU)),
		}
	})

	for (let iter = 0; iter < 20; iter += 1) {
		for (let i = 0; i < nodes.length; i += 1) {
			for (let j = i + 1; j < nodes.length; j += 1) {
				const dx = nodes[j].xRatio - nodes[i].xRatio
				const dy = nodes[j].yRatio - nodes[i].yRatio
				if (Math.abs(dx) < 0.115 && Math.abs(dy) < 0.15) {
					const pushX = dx === 0
						? (i % 2 === 0 ? 0.032 : -0.032)
						: Math.sign(dx) * (0.115 - Math.abs(dx)) * 0.48
					nodes[i].xRatio = Math.max(0.06, Math.min(0.94, nodes[i].xRatio - pushX))
					nodes[j].xRatio = Math.max(0.06, Math.min(0.94, nodes[j].xRatio + pushX))
				}
			}
		}
	}

	return nodes
}

function buildHorizontalBrushPath(x0: number, x1: number, y: number): string {
	const len = Math.max(40, x1 - x0)
	const xTip = x1 + Math.min(26, len * 0.032)
	return [
		`M ${(x0 - 8).toFixed(1)} ${(y + 1.4).toFixed(1)}`,
		`C ${(x0 + len * 0.09).toFixed(1)} ${(y - 3.6).toFixed(1)}, ${(x0 + len * 0.34).toFixed(1)} ${(y - 3.9).toFixed(1)}, ${(x0 + len * 0.62).toFixed(1)} ${(y - 2.3).toFixed(1)}`,
		`C ${(x0 + len * 0.82).toFixed(1)} ${(y - 1.2).toFixed(1)}, ${(x1 - len * 0.04).toFixed(1)} ${(y - 1.5).toFixed(1)}, ${xTip.toFixed(1)} ${(y - 0.3).toFixed(1)}`,
		`C ${(x1 - len * 0.05).toFixed(1)} ${(y + 1.1).toFixed(1)}, ${(x0 + len * 0.78).toFixed(1)} ${(y + 2.4).toFixed(1)}, ${(x0 + len * 0.54).toFixed(1)} ${(y + 2.6).toFixed(1)}`,
		`C ${(x0 + len * 0.28).toFixed(1)} ${(y + 2.8).toFixed(1)}, ${(x0 + len * 0.08).toFixed(1)} ${(y + 3.5).toFixed(1)}, ${(x0 - 8).toFixed(1)} ${(y + 1.4).toFixed(1)}`,
		'Z',
	].join(' ')
}

function buildVerticalBrushPath(x: number, yBottom: number, yTop: number): string {
	const len = Math.max(40, yBottom - yTop)
	const yTip = yTop - Math.min(24, len * 0.035)
	return [
		`M ${(x - 1.5).toFixed(1)} ${(yBottom + 8).toFixed(1)}`,
		`C ${(x - 3.8).toFixed(1)} ${(yBottom - len * 0.1).toFixed(1)}, ${(x - 3.2).toFixed(1)} ${(yBottom - len * 0.36).toFixed(1)}, ${(x - 2.1).toFixed(1)} ${(yBottom - len * 0.64).toFixed(1)}`,
		`C ${(x - 1.2).toFixed(1)} ${(yBottom - len * 0.83).toFixed(1)}, ${(x - 1.4).toFixed(1)} ${(yTop + len * 0.05).toFixed(1)}, ${(x + 0.2).toFixed(1)} ${yTip.toFixed(1)}`,
		`C ${(x + 1.2).toFixed(1)} ${(yTop + len * 0.06).toFixed(1)}, ${(x + 2.4).toFixed(1)} ${(yBottom - len * 0.8).toFixed(1)}, ${(x + 2.5).toFixed(1)} ${(yBottom - len * 0.56).toFixed(1)}`,
		`C ${(x + 2.7).toFixed(1)} ${(yBottom - len * 0.3).toFixed(1)}, ${(x + 3.4).toFixed(1)} ${(yBottom - len * 0.09).toFixed(1)}, ${(x - 1.5).toFixed(1)} ${(yBottom + 8).toFixed(1)}`,
		'Z',
	].join(' ')
}

function buildOriginDabPath(x: number, y: number): string {
	return [
		`M ${(x - 5.5).toFixed(1)} ${(y + 1.5).toFixed(1)}`,
		`C ${(x - 2.5).toFixed(1)} ${(y - 4.2).toFixed(1)}, ${(x + 4.8).toFixed(1)} ${(y - 4.5).toFixed(1)}, ${(x + 6.4).toFixed(1)} ${(y - 0.6).toFixed(1)}`,
		`C ${(x + 4.2).toFixed(1)} ${(y + 4.4).toFixed(1)}, ${(x - 2.2).toFixed(1)} ${(y + 5.1).toFixed(1)}, ${(x - 5.5).toFixed(1)} ${(y + 1.5).toFixed(1)}`,
		'Z',
	].join(' ')
}

export function ClusterKnnPlot({
	units,
	sharedLinks,
	highlightRegion,
	showSharedLabels,
	onSelectUnit,
}: {
	units: PortfolioUnit[]
	sharedLinks: PortfolioSharedLink[]
	highlightRegion: UrgencyRegion | null
	showSharedLabels: boolean
	onSelectUnit: (unit: PortfolioUnit) => void
}) {
	const stageRef = useRef<HTMLDivElement>(null)
	const [size, setSize] = useState<Size>({ width: 0, height: 0 })
	const [hoveredId, setHoveredId] = useState<string | null>(null)
	const rawId = useId()
	const filterId = `clu-brush-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`

	useEffect(() => {
		const el = stageRef.current
		if (!el) return
		const update = () => {
			const rect = el.getBoundingClientRect()
			const nextW = Math.round(rect.width)
			const nextH = Math.round(rect.height)
			setSize(prev => (prev.width === nextW && prev.height === nextH ? prev : { width: nextW, height: nextH }))
		}
		update()
		const observer = new ResizeObserver(update)
		observer.observe(el)
		return () => observer.disconnect()
	}, [])

	const bounds = useMemo(() => buildAxisBounds(units), [units])
	const layout = useMemo(() => layoutUnits(units, bounds), [units, bounds])

	const width = size.width
	const height = size.height
	const ready = width >= 140 && height >= 140

	const padLeft = Math.max(62, Math.min(80, Math.round(width * 0.085)))
	const padRight = Math.max(24, Math.min(42, Math.round(width * 0.042)))
	const padTop = Math.max(30, Math.min(44, Math.round(height * 0.06)))
	const padBottom = Math.max(54, Math.min(68, Math.round(height * 0.095)))

	const originX = padLeft
	const originY = Math.max(padTop + 40, height - padBottom)
	const endX = Math.max(originX + 40, width - padRight)
	const topY = padTop
	const plotW = endX - originX
	const plotH = originY - topY

	const yForUrgency = (u: number) => {
		const ratio = Math.max(0, Math.min(1, 1 - (u - bounds.minU) / (bounds.maxU - bounds.minU)))
		return ratio * plotH
	}

	const criticalBottom = yForUrgency(64)
	const elevatedBottom = yForUrgency(50)

	const bands = [
		{ region: 'critical' as const, label: 'Critical', top: 0, height: Math.max(0, criticalBottom) },
		{ region: 'elevated' as const, label: 'Elevated', top: criticalBottom, height: Math.max(0, elevatedBottom - criticalBottom) },
		{ region: 'routine' as const, label: 'Routine', top: elevatedBottom, height: Math.max(0, plotH - elevatedBottom) },
	]

	const xTicks = useMemo(() => {
		const count = 5
		return Array.from({ length: count }, (_, idx) => {
			const ratio = idx / (count - 1)
			return {
				value: Math.round(bounds.minP + ratio * (bounds.maxP - bounds.minP)),
				x: originX + ratio * plotW,
			}
		})
	}, [bounds.minP, bounds.maxP, originX, plotW])

	const yTicks = useMemo(() => {
		const count = 5
		return Array.from({ length: count }, (_, idx) => {
			const ratio = idx / (count - 1)
			return {
				value: Math.round(bounds.maxU - ratio * (bounds.maxU - bounds.minU)),
				y: topY + ratio * plotH,
			}
		})
	}, [bounds.minU, bounds.maxU, topY, plotH])

	const placed = useMemo(() => {
		return layout.map(node => ({
			...node,
			px: node.xRatio * plotW,
			py: node.yRatio * plotH,
		}))
	}, [layout, plotW, plotH])

	const placedLinks = useMemo(() => {
		const byUnit = new Map(placed.map(p => [p.unit.unitId, p]))
		return sharedLinks
			.map(link => {
				const a = byUnit.get(link.fromUnitId)
				const b = byUnit.get(link.toUnitId)
				if (!a || !b) return null
				const ax = originX + a.px
				const ay = topY + a.py
				const bx = originX + b.px
				const by = topY + b.py
				const mx = (ax + bx) / 2
				const my = (ay + by) / 2
				const dx = bx - ax
				const dy = by - ay
				const len = Math.hypot(dx, dy) || 1
				const offset = Math.min(92, Math.max(54, len * 0.34))
				const others = placed.filter(p => p.unit.unitId !== a.unit.unitId && p.unit.unitId !== b.unit.unitId)
				const minDistToOthers = (px: number, py: number) => {
					if (!others.length) return 999
					return Math.min(...others.map(o => Math.hypot((originX + o.px) - px, (topY + o.py) - py)))
				}
				const c1x = mx - (dy / len) * offset
				const c1y = my + (dx / len) * offset
				const c2x = mx + (dy / len) * offset
				const c2y = my - (dx / len) * offset
				const m1x = (ax + 2 * c1x + bx) / 4
				const m1y = (ay + 2 * c1y + by) / 4
				const m2x = (ax + 2 * c2x + bx) / 4
				const m2y = (ay + 2 * c2y + by) / 4
				const useSecond = minDistToOthers(m2x, m2y) > minDistToOthers(m1x, m1y)
				const cx = useSecond ? c2x : c1x
				const cy = useSecond ? c2y : c1y
				const midX = useSecond ? m2x : m1x
				const midY = useSecond ? m2y : m1y
				const bendsRight = cx > mx + 12
				const bendsLeft = cx < mx - 12
				const labelAnchor: 'start' | 'end' | 'middle' = bendsRight ? 'start' : bendsLeft ? 'end' : 'middle'
				const lx = bendsRight ? midX + 10 : bendsLeft ? midX - 10 : midX
				const ly = midY - 8
				return {
					...link,
					path: `M ${ax.toFixed(1)} ${ay.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)}, ${bx.toFixed(1)} ${by.toFixed(1)}`,
					lx,
					ly,
					labelAnchor,
					aRegion: a.region,
					bRegion: b.region,
				}
			})
			.filter((item): item is NonNullable<typeof item> => item !== null)
	}, [placed, sharedLinks, originX, topY])

	const linkedPartnerIds = useMemo(() => {
		const set = new Set<string>()
		if (!hoveredId) return set
		for (const link of placedLinks) {
			if (link.fromUnitId === hoveredId) set.add(link.toUnitId)
			if (link.toUnitId === hoveredId) set.add(link.fromUnitId)
		}
		return set
	}, [hoveredId, placedLinks])

	return (
		<div ref={stageRef} className="clu-plot-stage">
			{ready ? (
				<>
					<motion.div
						className="clu-bands-field"
						style={{ left: `${originX}px`, top: `${topY}px`, width: `${plotW}px`, height: `${plotH}px` }}
						initial={{ opacity: 0 }}
						animate={{ opacity: 1 }}
						transition={{ duration: 0.65, ease: SOOTHING_EASE }}
					>
						{bands.map(band => {
							const active = highlightRegion === band.region
							const dimmed = highlightRegion !== null && highlightRegion !== band.region
							return (
								<div
									key={band.region}
									className={`clu-band${active ? ' is-active' : ''}${dimmed ? ' is-dimmed' : ''}`}
									data-region={band.region}
									style={{ top: `${band.top.toFixed(1)}px`, height: `${band.height.toFixed(1)}px` }}
								>
									{band.height >= 42 ? (
										<span className="clu-band-label">{band.label}</span>
									) : null}
								</div>
							)
						})}
					</motion.div>

					<svg
						className="clu-axes-svg"
						width={width}
						height={height}
						viewBox={`0 0 ${width} ${height}`}
						role="img"
						aria-label="Portfolio cluster map: Urgency on vertical axis, Priority on horizontal axis"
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
									scale={1.8}
									xChannelSelector="R"
									yChannelSelector="G"
								/>
							</filter>
						</defs>

						{placedLinks.length > 0 ? (
							<g className="clu-shared-links" aria-hidden="true">
								{placedLinks.map((link, idx) => {
									const relatedHover = hoveredId === link.fromUnitId || hoveredId === link.toUnitId
									const showLabel = relatedHover || showSharedLabels
									return (
										<g key={link.id}>
											<motion.path
												className={`clu-shared-arc${relatedHover || showSharedLabels ? ' is-active' : ''}`}
												d={link.path}
												initial={{ pathLength: 0, opacity: 0 }}
												animate={{ pathLength: 1, opacity: relatedHover || showSharedLabels ? 0.96 : 0.42 }}
												transition={{
													pathLength: { duration: 0.85, delay: 0.3 + idx * 0.12, ease: SOOTHING_EASE },
													opacity: { duration: 0.24 },
												}}
											/>
											{showLabel ? (
												<motion.text
													className="clu-shared-label"
													x={link.lx}
													y={link.ly}
													textAnchor={link.labelAnchor}
													initial={{ opacity: 0, y: 4 }}
													animate={{ opacity: 1, y: 0 }}
													transition={{ duration: 0.24, ease: SOOTHING_EASE }}
												>
													{link.label}
												</motion.text>
											) : null}
										</g>
									)
								})}
							</g>
						) : null}

						<g filter={`url(#${filterId})`}>
							<path
								className="sit-plot-brush-axis sit-plot-brush-y"
								d={buildVerticalBrushPath(originX, originY, topY)}
							/>
							<path
								className="sit-plot-brush-axis sit-plot-brush-x"
								d={buildHorizontalBrushPath(originX, endX, originY)}
							/>
							{yTicks.map(tick => (
								<path
									key={`yt-${tick.value}`}
									className="sit-plot-tick-stroke"
									d={`M ${(originX - 10).toFixed(1)} ${tick.y.toFixed(1)} L ${(originX - 1).toFixed(1)} ${tick.y.toFixed(1)}`}
								/>
							))}
							{xTicks.map(tick => (
								<path
									key={`xt-${tick.value}`}
									className="sit-plot-tick-stroke"
									d={`M ${tick.x.toFixed(1)} ${(originY + 2).toFixed(1)} L ${tick.x.toFixed(1)} ${(originY + 10).toFixed(1)}`}
								/>
							))}
							<motion.path
								className="sit-plot-origin-dab"
								d={buildOriginDabPath(originX, originY)}
								initial={{ scale: 0, opacity: 0 }}
								animate={{ scale: 1, opacity: 0.96 }}
								transition={{ duration: 0.45, delay: 0.08, ease: SOOTHING_EASE }}
								style={{ transformOrigin: `${originX}px ${originY}px` }}
							/>
						</g>

						<g className="sit-plot-labels">
							<text className="sit-plot-axis-title" x={originX - 14} y={topY - 12} textAnchor="end">
								Urgency
							</text>
							{yTicks.map(tick => (
								<text
									key={`yl-${tick.value}`}
									className="sit-plot-tick-label"
									x={originX - 16}
									y={tick.y + 4}
									textAnchor="end"
								>
									{tick.value}
								</text>
							))}
							{xTicks.map(tick => (
								<text
									key={`xl-${tick.value}`}
									className="sit-plot-tick-label"
									x={tick.x}
									y={originY + 26}
									textAnchor="middle"
								>
									{tick.value}
								</text>
							))}
							<text className="sit-plot-axis-title" x={endX} y={originY + 44} textAnchor="end">
								Priority
							</text>
						</g>
					</svg>

					<div
						className="clu-nodes-layer"
						style={{ left: `${originX}px`, top: `${topY}px`, width: `${plotW}px`, height: `${plotH}px` }}
					>
						{placed.map((node, index) => {
							const isHovered = hoveredId === node.unit.unitId
							const isLinkedPartner = linkedPartnerIds.has(node.unit.unitId)
							const isDimmed = highlightRegion !== null && highlightRegion !== node.region
							const flipBelow = node.yRatio < 0.28
							const topSit = node.unit.situations[0]
							const criticalSignals = node.signals.filter(s => s.kind === 'critical')
							return (
								<div
									key={node.unit.unitId}
									className={`clu-node-anchor${isDimmed ? ' is-dimmed' : ''}${isHovered ? ' is-hovered' : ''}${isLinkedPartner ? ' is-linked-partner' : ''}`}
									style={{ left: `${node.px.toFixed(1)}px`, top: `${node.py.toFixed(1)}px` }}
									onMouseEnter={() => setHoveredId(node.unit.unitId)}
									onMouseLeave={() => setHoveredId(null)}
								>
									<motion.button
										type="button"
										className="clu-node-btn"
										data-region={node.region}
										aria-label={`${node.unit.unitName}, ${node.unit.city}: ${node.unit.urgentCount} urgent, ${node.unit.ongoingCount} ongoing`}
										initial={{ opacity: 0, scale: 0.56, y: 12 }}
										animate={{ opacity: 1, scale: 1, y: 0 }}
										transition={{ ...SOFT_SPRING, delay: 0.16 + index * 0.045 }}
										whileHover={{ y: -4, scale: 1.07 }}
										whileTap={{ scale: 0.95 }}
										onFocus={() => setHoveredId(node.unit.unitId)}
										onBlur={() => setHoveredId(null)}
										onClick={() => onSelectUnit(node.unit)}
									>
										<span className="clu-counts" aria-hidden="true">
											<span className="clu-count-pill is-urgent">{node.unit.urgentCount}</span>
											<span className="clu-count-pill is-ongoing">{node.unit.ongoingCount}</span>
										</span>
										<span className="clu-apt-circle" data-region={node.region}>
											{node.unit.aptCode}
										</span>
										<span className="clu-apt-caption">{node.shortCaption}</span>
										{criticalSignals.length > 0 ? (
											<span className="clu-signal-row" aria-hidden="true">
												{criticalSignals.map(sig => (
													<span key={sig.label} className={`clu-signal-dot is-${sig.kind}`}>
														{sig.label}
													</span>
												))}
											</span>
										) : null}
									</motion.button>

									<AnimatePresence>
										{isHovered ? (
											<motion.div
												className={`clu-tip${flipBelow ? ' is-below' : ''}`}
												role="tooltip"
												initial={{ opacity: 0, x: '-50%', y: flipBelow ? -6 : 6, scale: 0.94 }}
												animate={{ opacity: 1, x: '-50%', y: 0, scale: 1 }}
												exit={{ opacity: 0, x: '-50%', y: flipBelow ? -4 : 4, scale: 0.95 }}
												transition={{ duration: 0.22, ease: SOOTHING_EASE }}
											>
												<div className="clu-tip-top">
													<span className="clu-tip-unit">
														{node.unit.city} · {node.unit.buildingWing}
													</span>
													<span
														className="sit-status-pill"
														data-tone={node.region === 'critical' ? 'critical' : node.region === 'elevated' ? 'assigned' : 'completed-latest'}
													>
														{REGION_LABEL[node.region]}
													</span>
												</div>
												<p className="clu-tip-title">
													{node.unit.unitName}
												</p>
												{topSit ? (
													<p className="clu-tip-issue">{topSit.title}</p>
												) : null}
												{node.signals.length > 0 ? (
													<div className="clu-tip-signals">
														{node.signals.map(sig => (
															<span key={sig.label} className={`clu-signal-dot is-${sig.kind}`}>
																{sig.label}
															</span>
														))}
													</div>
												) : null}
												<div className="clu-tip-scores">
													<span>Urgency {node.unit.urgencyScore}</span>
													<span>·</span>
													<span>Priority {node.unit.priorityScore}</span>
													{node.unit.lock?.batteryLevel != null ? (
														<>
															<span>·</span>
															<span>Lock {node.unit.lock.batteryLevel}%</span>
														</>
													) : null}
												</div>
											</motion.div>
										) : null}
									</AnimatePresence>
								</div>
							)
						})}
					</div>
				</>
			) : null}
		</div>
	)
}
