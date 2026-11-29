import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { AnimatePresence, MotionConfig, motion } from 'motion/react'
import { request } from './api'
import { BuildingMap } from './building-map'
import { ClusterKnnPlot } from './cluster-knn-plot'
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
	focusedUnitId,
	onClose,
	onOpenSituation,
}: {
	building: PortfolioBuilding
	units: PortfolioUnit[]
	focusedUnitId: string | null
	onClose: () => void
	onOpenSituation: (id: string) => void
}) {
	const region = classifyUnitRegion(building)
	const meta = regionMeta(region)

	const sortedUnits = useMemo(() => {
		return [...units].sort((a, b) => {
			if (focusedUnitId && a.unitId === focusedUnitId) return -1
			if (focusedUnitId && b.unitId === focusedUnitId) return 1
			return (b.urgencyScore - a.urgencyScore) || (b.urgentCount - a.urgentCount)
		})
	}, [units, focusedUnitId])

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
			aria-label={`${building.propertyName} apartments`}
			initial={{ opacity: 0 }}
			animate={{ opacity: 1 }}
			exit={{ opacity: 0 }}
			transition={{ duration: 0.26, ease: SOOTHING_EASE }}
			onClick={onClose}
		>
			<motion.div
				className="sit-popup-card map-dossier-card"
				initial={{ opacity: 0, scale: 0.95, y: 14 }}
				animate={{ opacity: 1, scale: 1, y: 0 }}
				exit={{ opacity: 0, scale: 0.96, y: 10 }}
				transition={{ duration: 0.32, ease: SOOTHING_EASE }}
				onClick={e => e.stopPropagation()}
			>
				<div className="map-modal-head">
					<div className="map-modal-head-info">
						<div className="map-modal-title-row">
							<h2 className="map-modal-title">{building.propertyName}</h2>
							<span className="sit-status-pill" data-tone={meta.tone}>{meta.label}</span>
						</div>
						<p className="map-modal-sub">
							{building.address} · {building.unitCount} {building.unitCount === 1 ? 'apartment' : 'apartments'}
						</p>
					</div>
					<button
						type="button"
						className="sit-subway-close"
						onClick={onClose}
						aria-label="Close property overview"
					>
						×
					</button>
				</div>

				{sharedEmails.length > 0 ? (
					<div className="map-modal-alerts">
						{sharedEmails.map(em => (
							<div key={em.id} className="map-modal-alert-chip">
								<span className="sit-status-pill" data-tone="assigned">Unread</span>
								<span className="map-modal-alert-text">{em.subject}</span>
							</div>
						))}
					</div>
				) : null}

				<div className="map-modal-body">
					<div className="map-unit-grid">
						{sortedUnits.map(unit => {
							const uReg = classifyUnitRegion(unit)
							const uMeta = regionMeta(uReg)
							const primarySit = unit.situations[0]
							const isFocused = focusedUnitId === unit.unitId
							return (
								<div key={unit.unitId} className={`map-unit-card${isFocused ? ' is-focused' : ''}`}>
									<div className="map-unit-head">
										<div className="map-unit-id-group">
											<span className="map-unit-badge" data-region={uReg}>{unit.aptCode}</span>
											<div className="map-unit-heading">
												<div className="map-unit-title-row">
													<span className="map-unit-name">{unit.unitName}</span>
													<span className="sit-status-pill" data-tone={uMeta.tone}>{uMeta.label}</span>
												</div>
												{unit.floorLocation ? (
													<p className="map-unit-floor">{unit.floorLocation}</p>
												) : null}
											</div>
										</div>
										{primarySit ? (
											<button
												type="button"
												className="map-open-unit-btn"
												onClick={() => onOpenSituation(primarySit.id)}
											>
												Open →
											</button>
										) : null}
									</div>

									{(unit.lock?.critical || unit.conflicts.length > 0) ? (
										<div className="map-unit-flags">
											{unit.lock?.critical && unit.lock.batteryLevel != null ? (
												<span className="clu-signal-dot is-critical">Lock {unit.lock.batteryLevel}%</span>
											) : null}
											{unit.conflicts.length > 0 ? (
												<span className="clu-signal-dot is-critical">Double booking</span>
											) : null}
										</div>
									) : null}

									{unit.situations.length > 0 ? (
										<ul className="map-unit-issues">
											{unit.situations.map(sit => (
												<li key={sit.id}>
													<button
														type="button"
														className="map-issue-link"
														onClick={() => onOpenSituation(sit.id)}
													>
														<span className="map-issue-dot" data-region={classifyUnitRegion(sit)} aria-hidden="true" />
														<span className="map-issue-title">{sit.title}</span>
													</button>
												</li>
											))}
										</ul>
									) : null}
								</div>
							)
						})}
					</div>
				</div>
			</motion.div>
		</motion.div>
	)
}

export function MapCanvasPage() {
	const gridRef = useRef<HTMLDivElement>(null)
	const [splitPct, setSplitPct] = useState<number>(DEFAULT_SPLIT)
	const [dragging, setDragging] = useState(false)
	const [viewMode, setViewMode] = useState<'split' | 'priority' | 'map'>('split')
	const [selectedBuildingId, setSelectedBuildingId] = useState<string | null>(null)
	const [focusedUnitId, setFocusedUnitId] = useState<string | null>(null)
	const rawId = useId()
	const dividerFilterId = `map-div-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`

	const { data, error, refresh } = usePoll(loadPortfolio, 10000)
	useOpsLive(() => void refresh())

	const buildings = useMemo(() => data?.buildings ?? [], [data])
	const units = useMemo(() => data?.units ?? [], [data])

	const unitsByBuilding = useMemo(() => {
		const byId = new Map<string, PortfolioUnit>(units.map(u => [u.unitId, u]))
		const out = new Map<string, PortfolioUnit[]>()
		for (const b of buildings) {
			out.set(
				b.buildingId,
				b.unitIds.map(id => byId.get(id)).filter((u): u is PortfolioUnit => Boolean(u)),
			)
		}
		return out
	}, [units, buildings])

	const buildingByUnitId = useMemo(() => {
		const map = new Map<string, string>()
		for (const b of buildings) {
			for (const uid of b.unitIds) map.set(uid, b.buildingId)
		}
		return map
	}, [buildings])

	const selectedBuilding = useMemo(
		() => buildings.find(b => b.buildingId === selectedBuildingId) ?? null,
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

	const handleSelectUnitFromPlot = useCallback((unit: PortfolioUnit) => {
		const bId = buildingByUnitId.get(unit.unitId)
		if (bId) {
			setFocusedUnitId(unit.unitId)
			setSelectedBuildingId(bId)
		} else if (unit.situations[0]) {
			openSituation(unit.situations[0].id)
		}
	}, [buildingByUnitId, openSituation])

	return (
		<MotionConfig reducedMotion="user">
			<div className={`sit-canvas clu-canvas map-canvas${dragging ? ' is-resizing' : ''}`}>
				<div
					ref={gridRef}
					className="sit-split"
					style={{ gridTemplateColumns: `minmax(0, ${splitPct}fr) 28px minmax(0, ${(100 - splitPct).toFixed(1)}fr)` }}
				>
					<section className="sit-col sit-col-timeline" aria-label="Portfolio priority plot and building map">
						<div className="map-header">
							<h1 className="sit-plot-title">Portfolio Map</h1>
							<div className="map-view-switch" role="tablist" aria-label="Portfolio view">
								<button
									type="button"
									role="tab"
									aria-selected={viewMode === 'split'}
									className={`map-view-tab${viewMode === 'split' ? ' is-active' : ''}`}
									onClick={() => setViewMode('split')}
								>
									Split
								</button>
								<button
									type="button"
									role="tab"
									aria-selected={viewMode === 'priority'}
									className={`map-view-tab${viewMode === 'priority' ? ' is-active' : ''}`}
									onClick={() => setViewMode('priority')}
								>
									Priority
								</button>
								<button
									type="button"
									role="tab"
									aria-selected={viewMode === 'map'}
									className={`map-view-tab${viewMode === 'map' ? ' is-active' : ''}`}
									onClick={() => setViewMode('map')}
								>
									Map
								</button>
							</div>
						</div>

						{error && !data ? (
							<p className="sit-plot-notice" role="status">{error}</p>
						) : null}

						<div className={`map-stack is-${viewMode}`}>
							{viewMode !== 'map' ? (
								<div className="map-priority-panel" aria-label="Priority cluster plot">
									<ClusterKnnPlot
										units={units}
										sharedLinks={data?.sharedLinks ?? []}
										highlightRegion={null}
										showSharedLabels={false}
										compact={viewMode === 'split'}
										onSelectUnit={handleSelectUnitFromPlot}
									/>
								</div>
							) : null}

							{viewMode !== 'priority' ? (
								<div className="map-geo-panel">
									<BuildingMap
										buildings={buildings}
										unitsByBuilding={unitsByBuilding}
										highlightRegion={null}
										selectedBuildingId={selectedBuildingId}
										onSelectBuilding={b => {
											setFocusedUnitId(null)
											setSelectedBuildingId(b.buildingId)
										}}
									/>
								</div>
							) : null}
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
					{selectedBuilding ? (
						<BuildingDossierPopup
							building={selectedBuilding}
							units={unitsByBuilding.get(selectedBuilding.buildingId) ?? []}
							focusedUnitId={focusedUnitId}
							onClose={() => {
								setSelectedBuildingId(null)
								setFocusedUnitId(null)
							}}
							onOpenSituation={openSituation}
						/>
					) : null}
				</AnimatePresence>
			</div>
		</MotionConfig>
	)
}
