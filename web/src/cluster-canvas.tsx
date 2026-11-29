import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { AnimatePresence, MotionConfig, motion } from 'motion/react'
import { request } from './api'
import { ClusterKnnPlot } from './cluster-knn-plot'
import { usePoll } from './hooks'
import { classifyUnitRegion, portfolioResponseSchema } from './ops-data'
import type { PortfolioUnit, UrgencyRegion } from './ops-data'
import { useOpsLive } from './ops-live'
import { VoicePanel } from './voice-panel'
import './situation-canvas.css'
import './cluster-canvas.css'

const DEFAULT_SPLIT = 68
const MIN_SPLIT = 36
const MAX_SPLIT = 84
const STEP_SPLIT = 3

const SOOTHING_EASE = [0.16, 1, 0.3, 1] as const
const loadPortfolio = () => request('/api/ops/portfolio', portfolioResponseSchema)

function clampSplit(value: number): number {
	return Math.min(MAX_SPLIT, Math.max(MIN_SPLIT, Math.round(value * 10) / 10))
}

function UnitDossierPopup({
	unit,
	onClose,
	onOpenSituation,
}: {
	unit: PortfolioUnit
	onClose: () => void
	onOpenSituation: (id: string) => void
}) {
	const region = classifyUnitRegion(unit)
	const regionTone = region === 'critical' ? 'critical' : region === 'elevated' ? 'assigned' : 'completed-latest'
	const regionText = region === 'critical' ? 'Critical' : region === 'elevated' ? 'Elevated' : 'Routine'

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
			aria-label={`${unit.unitName} operations dossier`}
			initial={{ opacity: 0 }}
			animate={{ opacity: 1 }}
			exit={{ opacity: 0 }}
			transition={{ duration: 0.28, ease: SOOTHING_EASE }}
			onClick={onClose}
		>
			<motion.div
				className="sit-popup-card clu-dossier-card"
				initial={{ opacity: 0, scale: 0.94, y: 18 }}
				animate={{ opacity: 1, scale: 1, y: 0 }}
				exit={{ opacity: 0, scale: 0.95, y: 12 }}
				transition={{ duration: 0.36, ease: SOOTHING_EASE }}
				onClick={e => e.stopPropagation()}
			>
				<div className="sit-popup-head">
					<div className="clu-dossier-head">
						<div className="clu-dossier-title-row">
							<h2 className="clu-dossier-name">{unit.unitName}</h2>
							<span className="sit-status-pill" data-tone={regionTone}>{regionText}</span>
						</div>
						<div className="clu-dossier-sub">
							<span>{unit.city}</span>
							<span>·</span>
							<span>{unit.propertyName}</span>
							<span>·</span>
							<span>{unit.buildingWing}</span>
							{unit.maxOccupancy != null ? (
								<>
									<span>·</span>
									<span>Max {unit.maxOccupancy} guests</span>
								</>
							) : null}
							{unit.maxPetsAllowed != null ? (
								<>
									<span>·</span>
									<span>{unit.maxPetsAllowed > 0 ? 'Pets allowed' : 'No pets'}</span>
								</>
							) : null}
						</div>
					</div>
					<button
						type="button"
						className="sit-subway-close"
						onClick={onClose}
						aria-label="Close apartment dossier"
					>
						×
					</button>
				</div>

				<div className="sit-popup-body clu-dossier-body">
					{(unit.lock || unit.unreadEmails.length > 0 || unit.conflicts.length > 0) ? (
						<div className="clu-dossier-section">
							<h3 className="clu-dossier-heading">Live Alerts & Hardware</h3>
							<div className="clu-dossier-alerts">
								{unit.lock ? (
									<div className={`clu-alert-row${unit.lock.critical ? ' is-critical' : ''}`}>
										<span className="clu-alert-kind">Smart Lock</span>
										<span className="clu-alert-text">
											{unit.lock.name}
											{unit.lock.batteryLevel != null ? ` · ${unit.lock.batteryLevel}% battery` : ''}
											{unit.lock.lockState ? ` · ${unit.lock.lockState}` : ''}
										</span>
									</div>
								) : null}
								{unit.conflicts.map(conflict => (
									<div key={conflict} className="clu-alert-row is-critical">
										<span className="clu-alert-kind">Double Booking</span>
										<span className="clu-alert-text">{conflict}</span>
									</div>
								))}
								{unit.unreadEmails.map(email => (
									<div key={email.id} className="clu-alert-row is-warning">
										<span className="clu-alert-kind">
											{email.shared ? 'Shared Building Email' : 'Unread Email'}
										</span>
										<span className="clu-alert-text">
											{email.subject} — {email.fromName}
										</span>
									</div>
								))}
							</div>
						</div>
					) : null}

					<div className="clu-dossier-section">
						<h3 className="clu-dossier-heading">
							Active Situations ({unit.situations.length})
						</h3>
						<div className="clu-dossier-sits">
							{unit.situations.map(sit => (
								<div key={sit.id} className="clu-sit-item">
									<div className="clu-sit-top">
										<div className="clu-sit-id-title">
											<span className="clu-sit-code">{sit.id}</span>
											<span className="clu-sit-title">{sit.title}</span>
										</div>
										<div className="clu-sit-right">
											<span className="clu-counts">
												<span className="clu-count-pill is-urgent">{sit.urgentCount}</span>
												<span className="clu-count-pill is-ongoing">{sit.ongoingCount}</span>
											</span>
											<button
												type="button"
												className="clu-open-timeline-btn"
												onClick={() => onOpenSituation(sit.id)}
											>
												Open Timeline →
											</button>
										</div>
									</div>
									<p className="clu-sit-brief">{sit.brief}</p>
									<p className="clu-sit-next">
										<strong>Next:</strong> {sit.nextAction}
									</p>
								</div>
							))}
						</div>
					</div>

					{(unit.propertyNotes || unit.buildingNotes || unit.unitNotes) ? (
						<div className="clu-dossier-section">
							<h3 className="clu-dossier-heading">Owner, Building & Unit Playbook</h3>
							<div className="clu-notes-grid">
								{unit.propertyNotes ? (
									<div className="clu-note-block">
										<span className="clu-note-label">Owner & Property Rules</span>
										<p className="clu-note-text">{unit.propertyNotes}</p>
									</div>
								) : null}
								{unit.buildingNotes ? (
									<div className="clu-note-block">
										<span className="clu-note-label">Building Wing ({unit.buildingWing})</span>
										<p className="clu-note-text">{unit.buildingNotes}</p>
									</div>
								) : null}
								{unit.unitNotes ? (
									<div className="clu-note-block">
										<span className="clu-note-label">Apartment Operational Notes</span>
										<p className="clu-note-text">{unit.unitNotes}</p>
									</div>
								) : null}
							</div>
						</div>
					) : null}
				</div>
			</motion.div>
		</motion.div>
	)
}

export function ClusterCanvasPage() {
	const gridRef = useRef<HTMLDivElement>(null)
	const [splitPct, setSplitPct] = useState<number>(DEFAULT_SPLIT)
	const [dragging, setDragging] = useState(false)
	const [highlightRegion, setHighlightRegion] = useState<UrgencyRegion | null>(null)
	const [showSharedLinks, setShowSharedLinks] = useState(false)
	const [cityFilter, setCityFilter] = useState<'all' | 'Berlin' | 'Vienna'>('all')
	const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null)
	const rawId = useId()
	const dividerFilterId = `clu-div-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`

	const { data, error, refresh } = usePoll(loadPortfolio, 10000)
	useOpsLive(() => void refresh())

	const visibleUnits = useMemo(() => {
		const all = data?.units ?? []
		if (cityFilter === 'all') return all
		return all.filter(u => u.city === cityFilter)
	}, [data, cityFilter])

	const selectedUnit = useMemo(
		() => (selectedUnitId ? (data?.units.find(u => u.unitId === selectedUnitId) ?? null) : null),
		[data, selectedUnitId],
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
			<div className={`sit-canvas clu-canvas${dragging ? ' is-resizing' : ''}`}>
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
					<section className="sit-col sit-col-timeline" aria-label="Priority cluster map">
						<div className="clu-header">
							<h1 className="sit-plot-title">Portfolio Operations Map</h1>
							<div className="sit-legend-box clu-legend-box" role="region" aria-label="Portfolio controls and legend">
								<div className="sit-legend">
									<span className="sit-legend-label">City</span>
									{(['all', 'Berlin', 'Vienna'] as const).map(city => (
										<button
											key={city}
											type="button"
											className={`clu-city-chip${cityFilter === city ? ' is-active' : ''}`}
											onClick={() => setCityFilter(city)}
										>
											{city === 'all' ? 'All' : city}
										</button>
									))}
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
										<span className="clu-count-pill is-ongoing">•</span> Ongoing
									</span>
									<span className="clu-legend-sep" aria-hidden="true" />
									<button
										type="button"
										className={`clu-city-chip clu-shared-chip${showSharedLinks ? ' is-active' : ''}`}
										onClick={() => setShowSharedLinks(prev => !prev)}
										aria-pressed={showSharedLinks}
									>
										<span className="clu-shared-swatch" aria-hidden="true" />
										Shared
									</button>
								</div>
							</div>
						</div>

						{error && !data ? (
							<p className="sit-plot-notice" role="status">{error}</p>
						) : null}

						<div className="sit-plot-body">
							<ClusterKnnPlot
								units={visibleUnits}
								sharedLinks={data?.sharedLinks ?? []}
								highlightRegion={highlightRegion}
								showSharedLabels={showSharedLinks}
								onSelectUnit={unit => setSelectedUnitId(unit.unitId)}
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
									d="M 14.0 8 C 11.8 180, 15.8 460, 13.0 740 C 12.2 860, 14.2 952, 13.9 992 C 15.3 952, 16.0 860, 15.9 740 C 17.5 460, 14.9 180, 14.0 8 Z"
								/>
								<path
									className="sit-divider-grip"
									d="M 8.5 480 L 8.5 520 M 19.5 485 L 19.5 515"
								/>
							</g>
						</svg>
					</div>

					<VoicePanel />
				</div>

				<AnimatePresence>
					{selectedUnit ? (
						<UnitDossierPopup
							unit={selectedUnit}
							onClose={() => setSelectedUnitId(null)}
							onOpenSituation={openSituation}
						/>
					) : null}
				</AnimatePresence>
			</div>
		</MotionConfig>
	)
}
