import { useEffect, useMemo, useRef } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { classifyUnitRegion } from './ops-data'
import type { PortfolioBuilding, PortfolioUnit, UrgencyRegion } from './ops-data'

export type MapCityView = 'Berlin' | 'Vienna' | 'all'

const CITY_CAMERA: Record<MapCityView, { center: [number, number]; zoom: number }> = {
	Berlin: { center: [52.5175, 13.424], zoom: 12 },
	Vienna: { center: [48.2108, 16.351], zoom: 13 },
	all: { center: [50.38, 14.95], zoom: 6 },
}

const CITY_COORDS: Record<'Berlin' | 'Vienna', [number, number]> = {
	Berlin: [52.5162, 13.4281],
	Vienna: [48.2107, 16.3498],
}

function escapeHtml(text: string): string {
	return text
		.replace(/&/g, '&amp;')
		.replace(/</g, '&lt;')
		.replace(/>/g, '&gt;')
		.replace(/"/g, '&quot;')
		.replace(/'/g, '&#39;')
}

function buildCityHubHtml(
	city: 'Berlin' | 'Vienna',
	cityBuildings: PortfolioBuilding[],
	dimmed: boolean,
): string {
	const maxUrg = Math.max(...cityBuildings.map(b => b.urgencyScore), 40)
	const region = classifyUnitRegion({ urgencyScore: maxUrg })
	const totalUrg = cityBuildings.reduce((sum, b) => sum + b.urgentCount, 0)
	const totalOng = cityBuildings.reduce((sum, b) => sum + b.ongoingCount, 0)
	const totalUnits = cityBuildings.reduce((sum, b) => sum + b.unitCount, 0)
	const bldgDots = cityBuildings
		.map(b => `<span class="map-unit-dot" data-region="${classifyUnitRegion(b)}"></span>`)
		.join('')
	const pulseHtml = region === 'critical' ? '<span class="map-pin-pulse"></span>' : ''

	return `
		<div class="map-bldg-pin map-city-hub${dimmed ? ' is-dimmed' : ''}" data-region="${region}">
			<div class="map-pin-counts">
				<span class="clu-count-pill is-urgent">${totalUrg}</span>
				<span class="clu-count-pill is-ongoing">${totalOng}</span>
			</div>
			<div class="map-pin-orb-wrap">
				${pulseHtml}
				<div class="map-pin-orb" data-region="${region}">
					<span class="map-hub-count">${cityBuildings.length}</span>
				</div>
				<span class="map-pin-tip" data-region="${region}"></span>
			</div>
			<div class="map-pin-card">
				<div class="map-pin-name-row">
					<span class="map-pin-name">${escapeHtml(city)}</span>
					<span class="map-unit-dots">${bldgDots}</span>
				</div>
				<div class="map-pin-addr">${cityBuildings.length} buildings · ${totalUnits} apartments</div>
			</div>
		</div>
	`
}

function buildMarkerHtml(
	building: PortfolioBuilding,
	units: PortfolioUnit[],
	region: UrgencyRegion,
	dimmed: boolean,
	selected: boolean,
): string {
	const dotsHtml = units
		.map(u => `<span class="map-unit-dot" data-region="${classifyUnitRegion(u)}"></span>`)
		.join('')

	const alerts: string[] = []
	if (building.criticalLockCount > 0) alerts.push('9% lock')
	if (building.conflictCount > 0) alerts.push('Overlap')
	if (building.unreadEmailCount > 0) {
		alerts.push(building.unreadEmailCount > 1 ? `${building.unreadEmailCount} unread` : 'Unread mail')
	}

	const alertsHtml = alerts.length
		? `<div class="map-pin-alerts">${alerts
				.slice(0, 2)
				.map(a => `<span class="map-pin-alert${a === '9% lock' || a === 'Overlap' ? ' is-critical' : ' is-warning'}">${escapeHtml(a)}</span>`)
				.join('')}</div>`
		: ''

	const pulseHtml = region === 'critical' ? '<span class="map-pin-pulse"></span>' : ''

	return `
		<div class="map-bldg-pin${dimmed ? ' is-dimmed' : ''}${selected ? ' is-selected' : ''}" data-region="${region}">
			<div class="map-pin-counts">
				<span class="clu-count-pill is-urgent">${building.urgentCount}</span>
				<span class="clu-count-pill is-ongoing">${building.ongoingCount}</span>
			</div>
			<div class="map-pin-orb-wrap">
				${pulseHtml}
				<div class="map-pin-orb" data-region="${region}">
					<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
						<path d="M4 21V7a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2v14" />
						<path d="M14 11h4a2 2 0 0 1 2 2v8" />
						<path d="M2 21h20" />
						<path d="M8 9h.01M11 9h.01M8 13h.01M11 13h.01M8 17h.01M11 17h.01M17 15h.01M17 18h.01" />
					</svg>
				</div>
				<span class="map-pin-tip" data-region="${region}"></span>
			</div>
			<div class="map-pin-card">
				<div class="map-pin-name-row">
					<span class="map-pin-name">${escapeHtml(building.propertyName)}</span>
					<span class="map-unit-dots">${dotsHtml}</span>
				</div>
				<div class="map-pin-addr">${escapeHtml(building.shortAddress)}</div>
				${alertsHtml}
			</div>
		</div>
	`
}

export function BuildingMap({
	buildings,
	unitsByBuilding,
	cityView,
	highlightRegion,
	selectedBuildingId,
	onSelectBuilding,
	onSelectCity,
}: {
	buildings: PortfolioBuilding[]
	unitsByBuilding: Map<string, PortfolioUnit[]>
	cityView: MapCityView
	highlightRegion: UrgencyRegion | null
	selectedBuildingId: string | null
	onSelectBuilding: (building: PortfolioBuilding) => void
	onSelectCity: (city: 'Berlin' | 'Vienna') => void
}) {
	const containerRef = useRef<HTMLDivElement>(null)
	const mapRef = useRef<L.Map | null>(null)
	const layerRef = useRef<L.LayerGroup | null>(null)
	const onSelectRef = useRef(onSelectBuilding)
	const onSelectCityRef = useRef(onSelectCity)
	const prevCityRef = useRef<MapCityView | null>(null)

	useEffect(() => {
		onSelectRef.current = onSelectBuilding
	}, [onSelectBuilding])

	useEffect(() => {
		onSelectCityRef.current = onSelectCity
	}, [onSelectCity])

	useEffect(() => {
		const el = containerRef.current
		if (!el || mapRef.current) return

		const initial = CITY_CAMERA.Berlin
		const map = L.map(el, {
			center: initial.center,
			zoom: initial.zoom,
			zoomControl: false,
			attributionControl: true,
			minZoom: 5,
			maxZoom: 16,
			zoomSnap: 0.5,
		})

		L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}', {
			attribution: '&copy; Esri, HERE, Garmin, OpenStreetMap',
			maxZoom: 16,
		}).addTo(map)

		L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}', {
			maxZoom: 16,
			pane: 'overlayPane',
		}).addTo(map)

		const group = L.layerGroup().addTo(map)
		mapRef.current = map
		layerRef.current = group
		prevCityRef.current = 'Berlin'

		const observer = new ResizeObserver(() => {
			map.invalidateSize({ animate: false })
		})
		observer.observe(el)

		return () => {
			observer.disconnect()
			map.remove()
			mapRef.current = null
			layerRef.current = null
		}
	}, [])

	const visibleBuildings = useMemo(() => {
		if (cityView === 'all') return buildings
		return buildings.filter(b => b.city === cityView)
	}, [buildings, cityView])

	useEffect(() => {
		const map = mapRef.current
		if (!map) return
		if (prevCityRef.current === cityView && visibleBuildings.length > 0) return
		prevCityRef.current = cityView

		if (visibleBuildings.length >= 2) {
			const bounds = L.latLngBounds(visibleBuildings.map(b => [b.lat, b.lng] as [number, number]))
			map.flyToBounds(bounds, {
				paddingTopLeft: [110, 120],
				paddingBottomRight: [110, 140],
				maxZoom: cityView === 'all' ? 6.5 : 13,
				duration: 0.9,
			})
		} else if (visibleBuildings.length === 1) {
			const b = visibleBuildings[0]
			map.flyTo([b.lat, b.lng], 13.5, { duration: 0.85 })
		} else {
			const cam = CITY_CAMERA[cityView]
			map.flyTo(cam.center, cam.zoom, { duration: 0.85 })
		}
	}, [cityView, visibleBuildings])

	useEffect(() => {
		const group = layerRef.current
		if (!group) return
		group.clearLayers()

		if (cityView === 'all') {
			for (const city of ['Berlin', 'Vienna'] as const) {
				const cityBldgs = buildings.filter(b => b.city === city)
				if (!cityBldgs.length) continue
				const maxUrg = Math.max(...cityBldgs.map(b => b.urgencyScore), 40)
				const region = classifyUnitRegion({ urgencyScore: maxUrg })
				const dimmed = highlightRegion !== null && highlightRegion !== region
				const icon = L.divIcon({
					className: 'map-bldg-icon-host',
					html: buildCityHubHtml(city, cityBldgs, dimmed),
					iconSize: [0, 0],
					iconAnchor: [0, 0],
				})
				const marker = L.marker(CITY_COORDS[city], {
					icon,
					zIndexOffset: region === 'critical' ? 500 : 300,
					title: `${city} (${cityBldgs.length} buildings)`,
				})
				marker.on('click', () => {
					onSelectCityRef.current(city)
				})
				marker.addTo(group)
			}
			return
		}

		for (const building of visibleBuildings) {
			const units = unitsByBuilding.get(building.buildingId) ?? []
			const region = classifyUnitRegion(building)
			const dimmed = highlightRegion !== null && highlightRegion !== region
			const selected = selectedBuildingId === building.buildingId

			const icon = L.divIcon({
				className: 'map-bldg-icon-host',
				html: buildMarkerHtml(building, units, region, dimmed, selected),
				iconSize: [0, 0],
				iconAnchor: [0, 0],
			})

			const marker = L.marker([building.lat, building.lng], {
				icon,
				zIndexOffset: selected ? 900 : region === 'critical' ? 500 : region === 'elevated' ? 300 : 100,
				title: `${building.propertyName} — ${building.address}`,
			})

			marker.on('click', () => {
				onSelectRef.current(building)
			})
			marker.addTo(group)
		}
	}, [buildings, cityView, visibleBuildings, unitsByBuilding, highlightRegion, selectedBuildingId])

	const handleZoomIn = () => mapRef.current?.zoomIn()
	const handleZoomOut = () => mapRef.current?.zoomOut()
	const handleFit = () => {
		const map = mapRef.current
		if (!map) return
		if (visibleBuildings.length >= 2) {
			const bounds = L.latLngBounds(visibleBuildings.map(b => [b.lat, b.lng] as [number, number]))
			map.flyToBounds(bounds, {
				paddingTopLeft: [110, 120],
				paddingBottomRight: [110, 140],
				maxZoom: cityView === 'all' ? 6.5 : 13,
				duration: 0.7,
			})
		} else {
			const cam = CITY_CAMERA[cityView]
			map.flyTo(cam.center, cam.zoom, { duration: 0.7 })
		}
	}

	return (
		<div className="map-stage-frame">
			<div
				ref={containerRef}
				className="map-leaflet-canvas"
				role="region"
				aria-label={`Interactive building priority map for ${cityView === 'all' ? 'Berlin and Vienna' : cityView}`}
			/>
			<div className="map-zoom-dock" aria-label="Map zoom controls">
				<button type="button" className="map-zoom-btn" onClick={handleZoomIn} aria-label="Zoom in">+</button>
				<button type="button" className="map-zoom-btn" onClick={handleZoomOut} aria-label="Zoom out">−</button>
				<button type="button" className="map-zoom-btn map-zoom-fit" onClick={handleFit} aria-label="Recenter map">◎</button>
			</div>
		</div>
	)
}
