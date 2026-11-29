import { useEffect, useMemo, useRef, useState } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { classifyUnitRegion } from './ops-data'
import type { PortfolioBuilding, PortfolioUnit, UrgencyRegion } from './ops-data'

export type MapCityView = 'Berlin' | 'Vienna' | 'all'

const ALL_CENTER: [number, number] = [50.45, 14.9]

function escapeHtml(text: string): string {
	return text
		.replace(/&/g, '&amp;')
		.replace(/</g, '&lt;')
		.replace(/>/g, '&gt;')
		.replace(/"/g, '&quot;')
}

function buildMarkerHtml(
	building: PortfolioBuilding,
	units: PortfolioUnit[],
	region: UrgencyRegion,
	dimmed: boolean,
	selected: boolean,
	fanSide: 'none' | 'left' | 'right',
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
	const fanClass = fanSide === 'left' ? ' is-fan-left' : fanSide === 'right' ? ' is-fan-right' : ''

	return `
		<div class="map-bldg-pin${dimmed ? ' is-dimmed' : ''}${selected ? ' is-selected' : ''}${fanClass}" data-region="${region}">
			<div class="map-pin-orb-wrap">
				${pulseHtml}
				<div class="map-pin-orb" data-region="${region}">
					<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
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
				<div class="map-pin-addr">${escapeHtml(building.city)} · ${escapeHtml(building.shortAddress)}</div>
				${alertsHtml}
			</div>
		</div>
	`
}

export function BuildingMap({
	buildings,
	unitsByBuilding,
	highlightRegion,
	selectedBuildingId,
	onSelectBuilding,
}: {
	buildings: PortfolioBuilding[]
	unitsByBuilding: Map<string, PortfolioUnit[]>
	highlightRegion: UrgencyRegion | null
	selectedBuildingId: string | null
	onSelectBuilding: (building: PortfolioBuilding) => void
}) {
	const containerRef = useRef<HTMLDivElement>(null)
	const mapRef = useRef<L.Map | null>(null)
	const layerRef = useRef<L.LayerGroup | null>(null)
	const onSelectRef = useRef(onSelectBuilding)
	const fittedRef = useRef(false)
	const [zoom, setZoom] = useState(5.5)

	useEffect(() => {
		onSelectRef.current = onSelectBuilding
	}, [onSelectBuilding])

	useEffect(() => {
		const el = containerRef.current
		if (!el || mapRef.current) return

		const map = L.map(el, {
			center: ALL_CENTER,
			zoom: 5.5,
			zoomControl: false,
			attributionControl: true,
			minZoom: 4.5,
			maxZoom: 16,
			zoomSnap: 0.5,
		})

		L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}', {
			attribution: '&copy; Esri, HERE, Garmin, OpenStreetMap',
			maxZoom: 16,
		}).addTo(map)

		L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}', {
			maxZoom: 16,
			pane: 'overlayPane',
		}).addTo(map)

		const group = L.layerGroup().addTo(map)
		mapRef.current = map
		layerRef.current = group

		const onZoom = () => setZoom(map.getZoom())
		map.on('zoomend', onZoom)

		const observer = new ResizeObserver(() => {
			map.invalidateSize({ animate: false })
		})
		observer.observe(el)

		return () => {
			map.off('zoomend', onZoom)
			observer.disconnect()
			map.remove()
			mapRef.current = null
			layerRef.current = null
			fittedRef.current = false
		}
	}, [])

	useEffect(() => {
		const map = mapRef.current
		if (!map || !buildings.length || fittedRef.current) return
		fittedRef.current = true
		if (buildings.length >= 2) {
			const bounds = L.latLngBounds(buildings.map(b => [b.lat, b.lng] as [number, number]))
			map.fitBounds(bounds, {
				paddingTopLeft: [90, 95],
				paddingBottomRight: [90, 85],
				maxZoom: 12,
				animate: false,
			})
			setZoom(map.getZoom())
		} else {
			map.setView([buildings[0].lat, buildings[0].lng], 13, { animate: false })
			setZoom(13)
		}
	}, [buildings])

	const fanSides = useMemo(() => {
		const map = new Map<string, 'none' | 'left' | 'right'>()
		if (zoom >= 10) {
			for (const b of buildings) map.set(b.buildingId, 'none')
			return map
		}
		const byCity = new Map<string, PortfolioBuilding[]>()
		for (const b of buildings) {
			const list = byCity.get(b.city) ?? []
			list.push(b)
			byCity.set(b.city, list)
		}
		for (const list of byCity.values()) {
			if (list.length <= 1) {
				if (list[0]) map.set(list[0].buildingId, 'none')
				continue
			}
			const sorted = [...list].sort((a, b) => b.lat - a.lat)
			sorted.forEach((b, idx) => {
				map.set(b.buildingId, idx % 2 === 0 ? 'left' : 'right')
			})
		}
		return map
	}, [buildings, zoom])

	useEffect(() => {
		const group = layerRef.current
		if (!group) return
		group.clearLayers()

		for (const building of buildings) {
			const units = unitsByBuilding.get(building.buildingId) ?? []
			const region = classifyUnitRegion(building)
			const dimmed = highlightRegion !== null && highlightRegion !== region
			const selected = selectedBuildingId === building.buildingId
			const fanSide = fanSides.get(building.buildingId) ?? 'none'

			const icon = L.divIcon({
				className: 'map-bldg-icon-host',
				html: buildMarkerHtml(building, units, region, dimmed, selected, fanSide),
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
	}, [buildings, unitsByBuilding, highlightRegion, selectedBuildingId, fanSides])

	const handleZoomIn = () => mapRef.current?.zoomIn()
	const handleZoomOut = () => mapRef.current?.zoomOut()
	const handleFit = () => {
		const map = mapRef.current
		if (!map) return
		if (buildings.length >= 2) {
			const bounds = L.latLngBounds(buildings.map(b => [b.lat, b.lng] as [number, number]))
			map.flyToBounds(bounds, {
				paddingTopLeft: [90, 95],
				paddingBottomRight: [90, 85],
				maxZoom: 12,
				duration: 0.7,
			})
		} else if (buildings.length === 1) {
			map.flyTo([buildings[0].lat, buildings[0].lng], 13, { duration: 0.7 })
		} else {
			map.flyTo(ALL_CENTER, 5.5, { duration: 0.7 })
		}
	}

	return (
		<div className="map-stage-frame">
			<div
				ref={containerRef}
				className="map-leaflet-canvas"
				role="region"
				aria-label="Interactive building map showing all properties"
			/>
			<div className="map-zoom-dock" aria-label="Map zoom controls">
				<button type="button" className="map-zoom-btn" onClick={handleZoomIn} aria-label="Zoom in">+</button>
				<button type="button" className="map-zoom-btn" onClick={handleZoomOut} aria-label="Zoom out">−</button>
				<button type="button" className="map-zoom-btn map-zoom-fit" onClick={handleFit} aria-label="Show all properties">◎</button>
			</div>
		</div>
	)
}
