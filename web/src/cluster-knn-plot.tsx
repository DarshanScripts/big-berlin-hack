import { useEffect, useMemo, useRef, useState } from 'react'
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

const REGION_INDEX: Record<UrgencyRegion, number> = {
	critical: 0,
	elevated: 1,
	routine: 2,
}

const REGION_RGBA: Record<number, [number, number, number, number]> = {
	0: [184, 83, 76, 18],
	1: [164, 115, 35, 16],
	2: [55, 126, 100, 15],
}

const REGION_RGBA_ACTIVE: Record<number, [number, number, number, number]> = {
	0: [184, 83, 76, 34],
	1: [164, 115, 35, 30],
	2: [55, 126, 100, 28],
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
	const minP = Math.max(0, Math.floor((Math.min(...ps) - 5) / 5) * 5)
	const maxP = Math.min(100, Math.ceil((Math.max(...ps) + 5) / 5) * 5)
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
	compact: boolean,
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
			xRatio: Math.max(0.08, Math.min(0.92, (unit.priorityScore - bounds.minP) / spanP)),
			yRatio: Math.max(0.14, Math.min(0.86, 1 - (unit.urgencyScore - bounds.minU) / spanU)),
		}
	})

	const minDx = compact ? 0.115 : 0.11
	const minDy = compact ? 0.22 : 0.155
	for (let iter = 0; iter < 24; iter += 1) {
		for (let i = 0; i < nodes.length; i += 1) {
			for (let j = i + 1; j < nodes.length; j += 1) {
				const dx = nodes[j].xRatio - nodes[i].xRatio
				const dy = nodes[j].yRatio - nodes[i].yRatio
				if (Math.abs(dx) < minDx && Math.abs(dy) < minDy) {
					const pushX = dx === 0
						? (i % 2 === 0 ? 0.036 : -0.036)
						: Math.sign(dx) * (minDx - Math.abs(dx)) * 0.5
					const pushY = dy === 0
						? (i % 2 === 0 ? 0.025 : -0.025)
						: Math.sign(dy) * (minDy - Math.abs(dy)) * 0.28
					nodes[i].xRatio = Math.max(0.08, Math.min(0.92, nodes[i].xRatio - pushX))
					nodes[j].xRatio = Math.max(0.08, Math.min(0.92, nodes[j].xRatio + pushX))
					nodes[i].yRatio = Math.max(0.14, Math.min(0.86, nodes[i].yRatio - pushY))
					nodes[j].yRatio = Math.max(0.14, Math.min(0.86, nodes[j].yRatio + pushY))
				}
			}
		}
	}

	return nodes
}

function drawKnnField(
	canvas: HTMLCanvasElement,
	plotW: number,
	plotH: number,
	points: Array<{ px: number; py: number; region: UrgencyRegion }>,
	highlightRegion: UrgencyRegion | null,
) {
	const gw = Math.max(120, Math.min(280, Math.round(plotW / 2)))
	const gh = Math.max(72, Math.min(180, Math.round(plotH / 2)))
	if (canvas.width !== gw || canvas.height !== gh) {
		canvas.width = gw
		canvas.height = gh
	}
	const ctx = canvas.getContext('2d')
	if (!ctx) return
	ctx.clearRect(0, 0, gw, gh)
	if (!points.length) return

	const sx = gw / Math.max(1, plotW)
	const sy = gh / Math.max(1, plotH)
	const pts = points.map(p => ({
		x: p.px * sx,
		y: p.py * sy,
		cls: REGION_INDEX[p.region],
	}))
	const k = Math.min(3, pts.length)
	const classes = new Uint8Array(gw * gh)
	const highlightIdx = highlightRegion ? REGION_INDEX[highlightRegion] : -1

	const d0 = new Float32Array(k)
	const c0 = new Uint8Array(k)

	for (let y = 0; y < gh; y += 1) {
		const py = y + 0.5
		for (let x = 0; x < gw; x += 1) {
			const px = x + 0.5
			for (let m = 0; m < k; m += 1) {
				d0[m] = 1e12
				c0[m] = 0
			}
			for (let i = 0; i < pts.length; i += 1) {
				const dx = px - pts[i].x
				const dy = py - pts[i].y
				const distSq = dx * dx + dy * dy
				if (distSq < d0[k - 1]) {
					let pos = k - 1
					while (pos > 0 && distSq < d0[pos - 1]) {
						d0[pos] = d0[pos - 1]
						c0[pos] = c0[pos - 1]
						pos -= 1
					}
					d0[pos] = distSq
					c0[pos] = pts[i].cls
				}
			}
			let w0 = 0
			let w1 = 0
			let w2 = 0
			for (let m = 0; m < k; m += 1) {
				const w = 1 / (d0[m] + 18)
				if (c0[m] === 0) w0 += w
				else if (c0[m] === 1) w1 += w
				else w2 += w
			}
			classes[y * gw + x] = w0 >= w1 && w0 >= w2 ? 0 : w1 >= w2 ? 1 : 2
		}
	}

	const img = ctx.createImageData(gw, gh)
	const data = img.data
	for (let y = 0; y < gh; y += 1) {
		for (let x = 0; x < gw; x += 1) {
			const idx = y * gw + x
			const cls = classes[idx]
			const isBoundary =
				(x + 1 < gw && classes[idx + 1] !== cls)
				|| (y + 1 < gh && classes[idx + gw] !== cls)
			const off = idx * 4
			if (isBoundary) {
				data[off] = 17
				data[off + 1] = 28
				data[off + 2] = 46
				data[off + 3] = 22
			} else {
				const rgba = highlightIdx === cls ? REGION_RGBA_ACTIVE[cls] : REGION_RGBA[cls]
				const dimFactor = highlightIdx !== -1 && highlightIdx !== cls ? 0.35 : 1
				data[off] = rgba[0]
				data[off + 1] = rgba[1]
				data[off + 2] = rgba[2]
				data[off + 3] = Math.round(rgba[3] * dimFactor)
			}
		}
	}
	ctx.putImageData(img, 0, 0)
}

export function ClusterKnnPlot({
	units,
	sharedLinks,
	highlightRegion,
	showSharedLabels,
	compact = false,
	onSelectUnit,
}: {
	units: PortfolioUnit[]
	sharedLinks: PortfolioSharedLink[]
	highlightRegion: UrgencyRegion | null
	showSharedLabels: boolean
	compact?: boolean
	onSelectUnit: (unit: PortfolioUnit) => void
}) {
	const stageRef = useRef<HTMLDivElement>(null)
	const canvasRef = useRef<HTMLCanvasElement>(null)
	const [size, setSize] = useState<Size>({ width: 0, height: 0 })
	const [hoveredId, setHoveredId] = useState<string | null>(null)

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
	const layout = useMemo(() => layoutUnits(units, bounds, compact), [units, bounds, compact])

	const width = size.width
	const height = size.height
	const ready = width >= 140 && height >= 120

	const padLeft = compact ? 18 : 28
	const padRight = compact ? 18 : 28
	const padTop = compact ? 24 : 30
	const padBottom = compact ? 24 : 30

	const originX = padLeft
	const endX = Math.max(originX + 40, width - padRight)
	const topY = padTop
	const bottomY = Math.max(topY + 40, height - padBottom)
	const plotW = endX - originX
	const plotH = bottomY - topY
	const midX = originX + plotW / 2
	const midY = topY + plotH / 2

	const placed = useMemo(() => {
		return layout.map(node => ({
			...node,
			px: node.xRatio * plotW,
			py: node.yRatio * plotH,
		}))
	}, [layout, plotW, plotH])

	useEffect(() => {
		const canvas = canvasRef.current
		if (!canvas || !ready) return
		drawKnnField(canvas, plotW, plotH, placed, highlightRegion)
	}, [ready, plotW, plotH, placed, highlightRegion])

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
				const offset = Math.min(64, Math.max(36, len * 0.28))
				const cx = mx - (dy / len) * offset
				const cy = my + (dx / len) * offset
				const midCurveX = (ax + 2 * cx + bx) / 4
				const midCurveY = (ay + 2 * cy + by) / 4
				return {
					...link,
					path: `M ${ax.toFixed(1)} ${ay.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)}, ${bx.toFixed(1)} ${by.toFixed(1)}`,
					lx: midCurveX,
					ly: midCurveY - 8,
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

	const xTickPositions = [0.25, 0.75].map(r => originX + r * plotW)
	const yTickPositions = [0.25, 0.75].map(r => topY + r * plotH)

	return (
		<div ref={stageRef} className={`clu-plot-stage${compact ? ' is-compact' : ''}`}>
			{ready ? (
				<>
					<motion.div
						className="clu-bands-field"
						style={{ left: `${originX}px`, top: `${topY}px`, width: `${plotW}px`, height: `${plotH}px` }}
						initial={{ opacity: 0 }}
						animate={{ opacity: 1 }}
						transition={{ duration: 0.55, ease: SOOTHING_EASE }}
					>
						<canvas ref={canvasRef} className="clu-knn-canvas" aria-hidden="true" />
					</motion.div>

					<svg
						className="clu-axes-svg"
						width={width}
						height={height}
						viewBox={`0 0 ${width} ${height}`}
						role="img"
						aria-label="Priority and urgency KNN cluster plot"
					>
						{!compact ? (
							<g className="clu-crosshair-grid" aria-hidden="true">
								{xTickPositions.map((tx, idx) => (
									<line key={`vx-${idx}`} className="clu-cross-guide" x1={tx} y1={topY + 6} x2={tx} y2={bottomY - 6} />
								))}
								{yTickPositions.map((ty, idx) => (
									<line key={`hy-${idx}`} className="clu-cross-guide" x1={originX + 6} y1={ty} x2={endX - 6} y2={ty} />
								))}
							</g>
						) : null}

						{placedLinks.length > 0 ? (
							<g className="clu-shared-links" aria-hidden="true">
								{placedLinks.map((link, idx) => {
									const relatedHover = hoveredId === link.fromUnitId || hoveredId === link.toUnitId
									const showLabel = relatedHover || showSharedLabels
									const baseOpacity = compact ? 0 : 0.34
									return (
										<g key={link.id}>
											<motion.path
												className={`clu-shared-arc${relatedHover || showSharedLabels ? ' is-active' : ''}`}
												d={link.path}
												initial={{ pathLength: 0, opacity: 0 }}
												animate={{ pathLength: 1, opacity: relatedHover || showSharedLabels ? 0.88 : baseOpacity }}
												transition={{
													pathLength: { duration: 0.75, delay: 0.25 + idx * 0.1, ease: SOOTHING_EASE },
													opacity: { duration: 0.22 },
												}}
											/>
											{showLabel ? (
												<motion.text
													className="clu-shared-label"
													x={link.lx}
													y={link.ly}
													textAnchor="middle"
													initial={{ opacity: 0, y: 4 }}
													animate={{ opacity: 1, y: 0 }}
													transition={{ duration: 0.22, ease: SOOTHING_EASE }}
												>
													{link.label}
												</motion.text>
											) : null}
										</g>
									)
								})}
							</g>
						) : null}

						<g className="clu-crosshair-axes" aria-hidden="true">
							<line className="clu-cross-axis" x1={midX} y1={topY + 2} x2={midX} y2={bottomY - 2} />
							<line className="clu-cross-axis" x1={originX + 2} y1={midY} x2={endX - 2} y2={midY} />
							<path className="clu-cross-arrow" d={`M ${midX - 4} ${topY + 8} L ${midX} ${topY + 2} L ${midX + 4} ${topY + 8}`} />
							<path className="clu-cross-arrow" d={`M ${midX - 4} ${bottomY - 8} L ${midX} ${bottomY - 2} L ${midX + 4} ${bottomY - 8}`} />
							<path className="clu-cross-arrow" d={`M ${originX + 8} ${midY - 4} L ${originX + 2} ${midY} L ${originX + 8} ${midY + 4}`} />
							<path className="clu-cross-arrow" d={`M ${endX - 8} ${midY - 4} L ${endX - 2} ${midY} L ${endX - 8} ${midY + 4}`} />
							<circle className="clu-cross-origin" cx={midX} cy={midY} r="3.6" />
						</g>

						<g className="clu-cross-labels" aria-hidden="true">
							<text className="clu-cross-axis-label" x={midX} y={topY - 8} textAnchor="middle">
								Urgent ↑
							</text>
							<text className="clu-cross-axis-label" x={midX} y={bottomY + 15} textAnchor="middle">
								Routine ↓
							</text>
							<text className="clu-cross-axis-label" x={originX + 12} y={midY + 15} textAnchor="start">
								← Lower priority
							</text>
							<text className="clu-cross-axis-label" x={endX - 12} y={midY + 15} textAnchor="end">
								High priority →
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
							const flipBelow = node.yRatio < 0.36
							const alignTipX = node.xRatio < 0.22 ? '-16%' : node.xRatio > 0.78 ? '-84%' : '-50%'
							const topSit = node.unit.situations[0]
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
										initial={{ opacity: 0, scale: 0.56, y: 10 }}
										animate={{ opacity: 1, scale: 1, y: 0 }}
										transition={{ ...SOFT_SPRING, delay: 0.1 + index * 0.035 }}
										whileHover={{ y: -3, scale: 1.07 }}
										whileTap={{ scale: 0.95 }}
										onFocus={() => setHoveredId(node.unit.unitId)}
										onBlur={() => setHoveredId(null)}
										onClick={() => onSelectUnit(node.unit)}
									>
										<span className={`clu-apt-circle${compact ? ' is-compact' : ''}`} data-region={node.region}>
											{node.unit.aptCode}
										</span>
										<span className="clu-apt-caption">{node.shortCaption}</span>
									</motion.button>

									<AnimatePresence>
										{isHovered ? (
											<motion.div
												className={`clu-tip${flipBelow ? ' is-below' : ''}`}
												role="tooltip"
												initial={{ opacity: 0, x: alignTipX, y: flipBelow ? -6 : 6, scale: 0.94 }}
												animate={{ opacity: 1, x: alignTipX, y: 0, scale: 1 }}
												exit={{ opacity: 0, x: alignTipX, y: flipBelow ? -4 : 4, scale: 0.95 }}
												transition={{ duration: 0.22, ease: SOOTHING_EASE }}
											>
												<div className="clu-tip-top">
													<span className="clu-tip-unit">
														{node.unit.city} · {node.unit.propertyName}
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
