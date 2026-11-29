import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { AnimatePresence, MotionConfig, motion } from 'motion/react'
import { request } from './api'
import { BuildingMap } from './building-map'
import type { MapCityView } from './building-map'
import { usePoll } from './hooks'
import { classifyUnitRegion, portfolioResponseSchema } from './ops-data'
import type { PortfolioBuilding, PortfolioUnit, UrgencyRegion } from './ops-data'
import { useOpsLive } from './ops-live'
import { VoicePanel } from './voice-panel'
import './situation-canvas.css'
import './cluster-canvas.css'
import './map-canvas.css'

const DEFAULT_SPLIT = 68
const MIN_SPLIT = 36
const MAX_SPLIT = 84
const STEP_SPLIT = 3

const SOOTHING_EASE = [0.16, 1, 0.3, 1] as const
const loadPortfolio = () => request('/api/ops/portfolio', portfolioResponseSchema)

function clampSplit(value: number): number {
	return Math.min(MAX_SPLIT, Math.max(MIN_SPLIT, Math.round(value * 10) / 10))
}

function regionMeta(region: UrgencyRegion): { tone: string; label: string } {
	if (region === 'critical') return { tone: 'critical', label: 'Critical' }
	if (region === 'elevated') return { tone: 'assigned', label: 'Elevated' }
	return { tone: 'completed-latest', label: 'Routine' }
}

function BuildingDossierPopup({
	building,
	units,
	onClose,
	onOpenSituation,
}: {
	building: PortfolioBuilding
	units: PortfolioUnit[]
	onClose: () => void
	onOpenSituation: (id: string) => void
}) {
	const region = classifyUnitRegion(building)
	const meta = regionMeta(region)

	const wings = useMemo(() => {
		const map = new Map<string, PortfolioUnit[]>()
		const sorted = [...units].sort((a, b) => (b.urgencyScore - a.urgencyScore) || (b.urgentCount - a.urgentCount))
		for (const u of sorted) {
			const list = map.get(u.buildingWing) ?? []
			list.push(u)
			map.set(u.buildingWing, list)
		}
		return Array.from(map.entries())
	}, [units])

	const sharedEmails = useMemo(() => {
		const seen = new Map<string, PortfolioUnit['unreadEmails'][number]>()
		for (const u of units) {
			for (const em of u.unreadEmails) {
				if (!seen.has(em.id)) seen.set(em.id, em)
			}
		}
		return Array.from(seen.values())
	}, [units])

	useEffect(() => {
		const onKey = (e: globalThis.KeyboardEvent) => {
			if (e.key === 'Escape') {
				e.preventDefault()
				onClose()
			}
		}
		window.addEventListener('keydown', onKey)
		return () => window.removeEventListener('keydown', onKey)
	}, [onClose])

	return (
		<motion.div
			className="sit-popup-backdrop"
			role="dialog"
			aria-modal="true"
			aria-label={`${building.propertyName} building dossier`}
			initial={{ opacity: 0 }}
			animate={{ opacity: 1 }}
			exit={{ opacity: 0 }}
			transition={{ duration: 0.28, ease: SOOTHING_EASE }}
			onClick={onClose}
		>
			<motion.div
				className="sit-popup-card clu-dossier-card map-dossier-card"
				initial={{ opacity: 0, scale: 0.94, y: 18 }}
				animate={{ opacity: 1, scale: 1, y: 0 }}
				exit={{ opacity: 0, scale: 0.95, y: 12 }}
				transition={{ duration: 0.36, ease: SOOTHING_EASE }}
				onClick={e => e.stopPropagation()}
			>
				<div className="sit-popup-head">
					<div className="clu-dossier-head">
						<div className="clu-dossier-title-row">
							<h2 className="clu-dossier-name">{building.propertyName}</h2>
							<span className="sit-status-pill" data-tone={meta.tone}>{meta.label}</span>
							<span className="clu-counts">
								<span className="clu-count-pill is-urgent">{building.urgentCount}</span>
								<span className="clu-count-pill is-ongoing">{building.ongoingCount}</span>
							</span>
						</div>
						<div className="clu-dossier-sub">
							<span>{building.address}</span>
							<span>·</span>
							<span>{building.district}</span>
							<span>·</span>
							<span>{building.unitCount} {building.unitCount === 1 ? 'apartment' : 'apartments'}</span>
						</div>
					</div>
					<button
						type="button"
						className="sit-subway-close"
						onClick={onClose}
						aria-label="Close building dossier"
					>
						×
					</button>
				</div>

				<div className="sit-popup-body clu-dossier-body">
					{(sharedEmails.length > 0 || building.ownerNotes) ? (
						<div className="clu-dossier-section">
							<h3 className="clu-dossier-heading">Building Alerts & Owner Rules</h3>
							<div className="clu-dossier-alerts">
								{sharedEmails.map(em => (
									<div key={em.id} className="clu-alert-row is-warning">
										<span className="clu-alert-kind">
											{em.shared ? 'Shared Building Email' : 'Unread Email'}
										</span>
										<span className="clu-alert-text">
											{em.subject} — {em.fromName}
										</span>
									</div>
								))}
								{building.ownerNotes ? (
									<div className="clu-note-block">
										<span className="clu-note-label">Owner & Hausverwaltung</span>
										<p className="clu-note-text">{building.ownerNotes}</p>
									</div>
								) : null}
							</div>
						</div>
					) : null}

					{wings.map(([wingName, wingUnits]) => (
						<div key={wingName} className="clu-dossier-section">
							<h3 className="clu-dossier-heading">
								{wings.length > 1 ? `${wingName} (${wingUnits.length})` : `Apartments (${wingUnits.length})`}
							</h3>
							{wingUnits[0]?.buildingNotes ? (
								<p className="map-wing-note">{wingUnits[0].buildingNotes}</p>
							) : null}
							<div className="map-unit-list">
								{wingUnits.map(unit => {
									const uReg = classifyUnitRegion(unit)
									const uMeta = regionMeta(uReg)
									return (
										<div key={unit.unitId} className="map-unit-card">
											<div className="map-unit-head">
												<div className="map-unit-id-group">
													<span className="map-unit-badge" data-region={uReg}>{unit.aptCode}</span>
													<div>
														<div className="map-unit-title-row">
															<span className="map-unit-name">{unit.unitName}</span>
															<span className="sit-status-pill" data-tone={uMeta.tone}>{uMeta.label}</span>
														</div>
														{unit.floorLocation ? (
															<p className="map-unit-floor">{unit.floorLocation}</p>
														) : null}
													</div>
												</div>
												<div className="map-unit-right">
													{unit.lock?.batteryLevel != null ? (
														<span className={`clu-signal-dot ${unit.lock.critical ? 'is-critical' : 'is-info'}`}>
															Lock {unit.lock.batteryLevel}%
														</span>
													) : null}
													{unit.conflicts.length > 0 ? (
														<span className="clu-signal-dot is-critical">Double booking</span>
													) : null}
													<span className="clu-counts">
														<span className="clu-count-pill is-urgent">{unit.urgentCount}</span>
														<span className="clu-count-pill is-ongoing">{unit.ongoingCount}</span>
													</span>
												</div>
											</div>

											<div className="map-unit-sits">
												{unit.situations.map(sit => (
													<div key={sit.id} className="map-sit-row">
														<div className="map-sit-meta">
															<span className="clu-sit-code">{sit.id}</span>
															<span className="map-sit-title">{sit.title}</span>
														</div>
														<button
															type="button"
															className="clu-open-timeline-btn"
															onClick={() => onOpenSituation(sit.id)}
														>
															Open Timeline →
														</button>
													</div>
												))}
											</div>
										</div>
									)
								})}
							</div>
						</div>
					))}
				</div>
			</motion.div>
		</motion.div>
	)
}

export function MapCanvasPage() {
	const gridRef = useRef<HTMLDivElement>(null)
	const [splitPct, setSplitPct] = useState<number>(DEFAULT_SPLIT)
	const [dragging, setDragging] = useState(false)
	const [cityView, setCityView] = useState<MapCityView>('Berlin')
	const [highlightRegion, setHighlightRegion] = useState<UrgencyRegion | null>(null)
	const [selectedBuildingId, setSelectedBuildingId] = useState<string | null>(null)
	const rawId = useId()
	const dividerFilterId = `map-div-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`

	const { data, error, refresh } = usePoll(loadPortfolio, 10000)
	useOpsLive(() => void refresh())

	const buildings = useMemo(() => data?.buildings ?? [], [data])

	const unitsByBuilding = useMemo(() => {
		const byId = new Map<string, PortfolioUnit>((data?.units ?? []).map(u => [u.unitId, u]))
		const out = new Map<string, PortfolioUnit[]>()
		for (const b of buildings) {
			out.set(
				b.buildingId,
				b.unitIds.map(id => byId.get(id)).filter((u): u is PortfolioUnit => Boolean(u)),
			)
		}
		return out
	}, [data, buildings])

	const cityTotals = useMemo(() => {
		const stats = {
			Berlin: { urgent: 0, ongoing: 0, count: 0 },
			Vienna: { urgent: 0, ongoing: 0, count: 0 },
		}
		for (const b of buildings) {
			if (b.city === 'Berlin' || b.city === 'Vienna') {
				stats[b.city].urgent += b.urgentCount
				stats[b.city].ongoing += b.ongoingCount
				stats[b.city].count += 1
			}
		}
		return stats
	}, [buildings])

	const selectedBuilding = useMemo(
		() => (selectedBuildingId ? (buildings.find(b => b.buildingId === selectedBuildingId) ?? null) : null),
		[buildings, selectedBuildingId],
	)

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

	const openSituation = useCallback((id: string) => {
		window.location.assign(`/situations/${encodeURIComponent(id)}`)
	}, [])

	return (
		<MotionConfig reducedMotion="user">
			<div className={`sit-canvas clu-canvas map-canvas${dragging ? ' is-resizing' : ''}`}>
				<img
					className="sit-canvas-sky"
					src="/sky-backdrop.jpg"
					alt=""
					aria-hidden="true"
					decoding="async"
					fetchPriority="high"
				/>

				<div
					ref={gridRef}
					className="sit-split"
					style={{ gridTemplateColumns: `minmax(0, ${splitPct}fr) 28px minmax(0, ${(100 - splitPct).toFixed(1)}fr)` }}
				>
					<section className="sit-col sit-col-timeline" aria-label="Portfolio building map">
						<div className="clu-header map-header">
							<h1 className="sit-plot-title">Portfolio Map</h1>
							<div className="sit-legend-box clu-legend-box map-controls-box" role="region" aria-label="Map city selector and priority legend">
								<div className="sit-legend">
									<button
										type="button"
										className={`clu-city-chip map-city-pill${cityView === 'Berlin' ? ' is-active' : ''}`}
										onClick={() => setCityView('Berlin')}
									>
										<span>Berlin</span>
										<span className="map-mini-count is-urgent">{cityTotals.Berlin.urgent}</span>
										<span className="map-mini-count is-ongoing">{cityTotals.Berlin.ongoing}</span>
									</button>
									<button
										type="button"
										className={`clu-city-chip map-city-pill${cityView === 'Vienna' ? ' is-active' : ''}`}
										onClick={() => setCityView('Vienna')}
									>
										<span>Vienna</span>
										<span className="map-mini-count is-urgent">{cityTotals.Vienna.urgent}</span>
										<span className="map-mini-count is-ongoing">{cityTotals.Vienna.ongoing}</span>
									</button>
									<button
										type="button"
										className={`clu-city-chip${cityView === 'all' ? ' is-active' : ''}`}
										onClick={() => setCityView('all')}
									>
										All
									</button>
									<span className="clu-legend-sep" aria-hidden="true" />
									{(['critical', 'elevated', 'routine'] as const).map(reg => (
										<button
											key={reg}
											type="button"
											className={`clu-region-chip${highlightRegion === reg ? ' is-active' : ''}`}
											data-region={reg}
											onMouseEnter={() => setHighlightRegion(reg)}
											onMouseLeave={() => setHighlightRegion(null)}
											onFocus={() => setHighlightRegion(reg)}
											onBlur={() => setHighlightRegion(null)}
										>
											<span className="clu-region-dot" data-region={reg} aria-hidden="true" />
											{reg === 'critical' ? 'Critical' : reg === 'elevated' ? 'Elevated' : 'Routine'}
										</button>
									))}
									<span className="clu-legend-sep" aria-hidden="true" />
									<span className="clu-legend-pill-note">
										<span className="clu-count-pill is-urgent">!</span> Urgent
									</span>
									<span className="clu-legend-pill-note">
										<span className="clu-count-pill is-ongoing">•</span> Pending
									</span>
								</div>
							</div>
						</div>

						{error && !data ? (
							<p className="sit-plot-notice" role="status">{error}</p>
						) : null}

						<div className="map-body">
							<BuildingMap
								buildings={buildings}
								unitsByBuilding={unitsByBuilding}
								cityView={cityView}
								highlightRegion={highlightRegion}
								selectedBuildingId={selectedBuildingId}
								onSelectBuilding={b => setSelectedBuildingId(b.buildingId)}
								onSelectCity={city => setCityView(city)}
							/>
						</div>
					</section>

					<div
						className="sit-divider"
						role="separator"
						tabIndex={0}
						aria-orientation="vertical"
						aria-label="Resize portfolio map and voice agent columns"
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
									d="M 14.4 0 C 12.6 130, 15.8 270, 14.1 420 C 12.8 570, 15.6 730, 13.9 870 C 13.4 930, 14.3 970, 14.0 1000 C 14.8 965, 15.2 925, 15.0 870 C 16.4 730, 14.2 570, 15.3 420 C 16.6 270, 14.0 130, 14.4 0 Z"
								/>
							</g>
							<g className="sit-divider-grip">
								<line x1="10.2" y1="482" x2="10.2" y2="518" />
								<line x1="17.8" y1="482" x2="17.8" y2="518" />
							</g>
						</svg>
					</div>

					<VoicePanel />
				</div>

				<AnimatePresence>
					{selectedBuilding ? (
						<BuildingDossierPopup
							building={selectedBuilding}
							units={unitsByBuilding.get(selectedBuilding.buildingId) ?? []}
							onClose={() => setSelectedBuildingId(null)}
							onOpenSituation={openSituation}
						/>
					) : null}
				</AnimatePresence>
			</div>
		</MotionConfig>
	)
}
