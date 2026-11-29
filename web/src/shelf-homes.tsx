import { isoBoxFaces, isoPoints, isoPolyline, projectIso } from './iso-math'
import { BAY_W, SHELF_T, TIER_LEVELS } from './shelf-catalog'
import type { HomeActivityState, ShelfHomeSpec } from './shelf-catalog'

const W0 = TIER_LEVELS[0] + SHELF_T

interface IsoBlockProps {
	u: number
	v: number
	w: number
	du: number
	dv: number
	dw: number
	topFill?: string
	rightFill?: string
	leftFill?: string
	stroke?: string
	strokeWidth?: number
	opacity?: number
}

function IsoBlock({
	u,
	v,
	w,
	du,
	dv,
	dw,
	topFill = '#ffffff',
	rightFill = '#f7f9fc',
	leftFill = '#edf1f7',
	stroke = '#3c4d66',
	strokeWidth = 0.95,
	opacity = 1,
}: IsoBlockProps) {
	const faces = isoBoxFaces(u, v, w, du, dv, dw)
	return (
		<g stroke={stroke} strokeWidth={strokeWidth} strokeLinejoin="round" opacity={opacity}>
			<polygon points={faces.frontLeft} fill={leftFill} />
			<polygon points={faces.frontRight} fill={rightFill} />
			<polygon points={faces.top} fill={topFill} />
		</g>
	)
}

function GlassPaneFront({
	u,
	v,
	w,
	du,
	dw,
	cols = 3,
	rows = 2,
	stroke = '#425573',
}: {
	u: number
	v: number
	w: number
	du: number
	dw: number
	cols?: number
	rows?: number
	stroke?: string
}) {
	const outline = isoPoints([
		{ u, v, w },
		{ u: u + du, v, w },
		{ u: u + du, v, w: w + dw },
		{ u, v, w: w + dw },
	])

	const verticals: string[] = []
	for (let i = 1; i < cols; i++) {
		const uu = u + (du * i) / cols
		verticals.push(isoPolyline([{ u: uu, v, w }, { u: uu, v, w: w + dw }]))
	}
	const horizontals: string[] = []
	for (let j = 1; j < rows; j++) {
		const ww = w + (dw * j) / rows
		horizontals.push(isoPolyline([{ u, v, w: ww }, { u: u + du, v, w: ww }]))
	}

	const glint1 = isoPolyline([
		{ u: u + du * 0.15, v, w: w + dw * 0.2 },
		{ u: u + du * 0.37, v, w: w + dw * 0.8 },
	])
	const glint2 = isoPolyline([
		{ u: u + du * 0.27, v, w: w + dw * 0.18 },
		{ u: u + du * 0.44, v, w: w + dw * 0.64 },
	])

	return (
		<g>
			<polygon points={outline} fill="url(#hv3GlassFront)" stroke={stroke} strokeWidth={0.85} strokeLinejoin="round" />
			{verticals.map((d, i) => (
				<path key={`v-${i}`} d={d} stroke={stroke} strokeWidth={0.55} opacity={0.55} fill="none" />
			))}
			{horizontals.map((d, i) => (
				<path key={`h-${i}`} d={d} stroke={stroke} strokeWidth={0.55} opacity={0.55} fill="none" />
			))}
			<path d={glint1} stroke="#ffffff" strokeWidth={1.2} opacity={0.85} fill="none" strokeLinecap="round" />
			<path d={glint2} stroke="#ffffff" strokeWidth={0.78} opacity={0.68} fill="none" strokeLinecap="round" />
		</g>
	)
}

function GlassPaneSide({
	u,
	v,
	w,
	dv,
	dw,
	cols = 2,
	rows = 2,
	stroke = '#425573',
}: {
	u: number
	v: number
	w: number
	dv: number
	dw: number
	cols?: number
	rows?: number
	stroke?: string
}) {
	const outline = isoPoints([
		{ u, v, w },
		{ u, v: v + dv, w },
		{ u, v: v + dv, w: w + dw },
		{ u, v, w: w + dw },
	])

	const verticals: string[] = []
	for (let i = 1; i < cols; i++) {
		const vv = v + (dv * i) / cols
		verticals.push(isoPolyline([{ u, v: vv, w }, { u, v: vv, w: w + dw }]))
	}
	const horizontals: string[] = []
	for (let j = 1; j < rows; j++) {
		const ww = w + (dw * j) / rows
		horizontals.push(isoPolyline([{ u, v, w: ww }, { u, v: v + dv, w: ww }]))
	}

	return (
		<g>
			<polygon points={outline} fill="url(#hv3GlassSide)" stroke={stroke} strokeWidth={0.85} strokeLinejoin="round" />
			{verticals.map((d, i) => (
				<path key={`v-${i}`} d={d} stroke={stroke} strokeWidth={0.5} opacity={0.5} fill="none" />
			))}
			{horizontals.map((d, i) => (
				<path key={`h-${i}`} d={d} stroke={stroke} strokeWidth={0.5} opacity={0.5} fill="none" />
			))}
		</g>
	)
}

function TinyTree({ u, v, w, h = 0.14 }: { u: number; v: number; w: number; h?: number }) {
	const base = projectIso(u, v, w)
	const crown = projectIso(u, v, w + h * 0.62)
	return (
		<g stroke="#556782" strokeWidth={0.82} strokeLinecap="round">
			<line x1={base.x} y1={base.y} x2={crown.x} y2={crown.y + 3.5} />
			<circle cx={crown.x} cy={crown.y} r={5} fill="#fafcfe" />
		</g>
	)
}

function Pillar({ u, v, w0, w1, stroke }: { u: number; v: number; w0: number; w1: number; stroke: string }) {
	const a = projectIso(u, v, w0)
	const b = projectIso(u, v, w1)
	return <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={stroke} strokeWidth={1.45} strokeLinecap="round" />
}

export function ShelfHomeModel({
	home,
	state,
	hovered,
}: {
	home: ShelfHomeSpec
	state: HomeActivityState
	hovered: boolean
}) {
	const { u, v, w } = home
	const stroke = hovered || state !== 'idle' ? '#132642' : '#4a5c78'

	switch (home.kind) {
		case 'glassTower': {
			const tu = u + 0.18
			const tv = v + 0.12
			const tdu = 0.86
			const tdv = 0.56
			const th = 0.54
			const floors = [0.135, 0.27, 0.405]
			return (
				<g>
					<IsoBlock u={u} v={v} w={w} du={1.58} dv={0.72} dw={0.045} topFill="#f8fafd" stroke={stroke} />
					<IsoBlock u={tu + tdu - 0.04} v={tv + 0.18} w={w + 0.045} du={0.46} dv={0.34} dw={0.22} stroke={stroke} />
					{floors.map(fw => (
						<polygon
							key={fw}
							points={isoPoints([
								{ u: tu + 0.02, v: tv + 0.02, w: w + 0.045 + fw },
								{ u: tu + tdu - 0.02, v: tv + 0.02, w: w + 0.045 + fw },
								{ u: tu + tdu - 0.02, v: tv + tdv - 0.02, w: w + 0.045 + fw },
								{ u: tu + 0.02, v: tv + tdv - 0.02, w: w + 0.045 + fw },
							])}
							fill="rgba(220, 232, 247, 0.42)"
							stroke="#8aa0bf"
							strokeWidth={0.55}
						/>
					))}
					<GlassPaneSide u={tu} v={tv} w={w + 0.045} dv={tdv} dw={th} cols={3} rows={4} stroke={stroke} />
					<GlassPaneFront u={tu} v={tv} w={w + 0.045} du={tdu} dw={th} cols={5} rows={4} stroke={stroke} />
					<polygon
						points={isoPoints([
							{ u: tu, v: tv, w: w + 0.045 + th },
							{ u: tu + tdu, v: tv, w: w + 0.045 + th },
							{ u: tu + tdu, v: tv + tdv, w: w + 0.045 + th },
							{ u: tu, v: tv + tdv, w: w + 0.045 + th },
						])}
						fill="#ffffff"
						stroke={stroke}
						strokeWidth={0.95}
						strokeLinejoin="round"
					/>
					<IsoBlock u={tu + 0.16} v={tv + 0.14} w={w + 0.045 + th} du={0.34} dv={0.26} dw={0.075} stroke={stroke} />
				</g>
			)
		}

		case 'microCabin': {
			const cu = u + 0.28
			const cv = v + 0.08
			const cdu = 0.4
			const cdv = 0.3
			const wallH = 0.14
			const ridgeH = 0.24
			return (
				<g>
					<IsoBlock u={u} v={v} w={w} du={0.98} dv={0.48} dw={0.032} topFill="#f9fbfe" stroke={stroke} />
					<IsoBlock u={cu} v={cv} w={w + 0.032} du={cdu} dv={cdv} dw={wallH} stroke={stroke} />
					<polygon
						points={isoPoints([
							{ u: cu, v: cv, w: w + 0.032 + wallH },
							{ u: cu, v: cv + cdv, w: w + 0.032 + wallH },
							{ u: cu, v: cv + cdv / 2, w: w + 0.032 + ridgeH },
						])}
						fill="#edf1f7"
						stroke={stroke}
						strokeWidth={0.9}
						strokeLinejoin="round"
					/>
					<polygon
						points={isoPoints([
							{ u: cu, v: cv, w: w + 0.032 + wallH },
							{ u: cu + cdu, v: cv, w: w + 0.032 + wallH },
							{ u: cu + cdu, v: cv + cdv / 2, w: w + 0.032 + ridgeH },
							{ u: cu, v: cv + cdv / 2, w: w + 0.032 + ridgeH },
						])}
						fill="#ffffff"
						stroke={stroke}
						strokeWidth={0.9}
						strokeLinejoin="round"
					/>
					<GlassPaneFront u={cu + 0.08} v={cv} w={w + 0.06} du={0.22} dw={0.085} cols={2} rows={1} stroke={stroke} />
					<TinyTree u={u + 0.14} v={v + 0.24} w={w + 0.032} h={0.15} />
					<TinyTree u={u + 0.84} v={v + 0.3} w={w + 0.032} h={0.12} />
				</g>
			)
		}

		case 'cantileverVilla':
			return (
				<g>
					<IsoBlock u={u} v={v} w={w} du={1.86} dv={0.72} dw={0.04} topFill="#f9fbfe" stroke={stroke} />
					<IsoBlock u={u + 0.1} v={v + 0.24} w={w + 0.04} du={0.78} dv={0.4} dw={0.16} stroke={stroke} />
					<GlassPaneFront u={u + 0.2} v={v + 0.24} w={w + 0.06} du={0.56} dw={0.12} cols={4} rows={1} stroke={stroke} />
					<Pillar u={u + 1.62} v={v + 0.18} w0={w + 0.04} w1={w + 0.2} stroke={stroke} />
					<Pillar u={u + 1.62} v={v + 0.54} w0={w + 0.04} w1={w + 0.2} stroke={stroke} />
					<Pillar u={u + 1.18} v={v + 0.18} w0={w + 0.04} w1={w + 0.2} stroke={stroke} />
					<IsoBlock u={u + 0.44} v={v + 0.12} w={w + 0.2} du={1.3} dv={0.48} dw={0.16} stroke={stroke} />
					<GlassPaneFront u={u + 0.56} v={v + 0.12} w={w + 0.23} du={1.04} dw={0.1} cols={6} rows={1} stroke={stroke} />
					<TinyTree u={u + 0.22} v={v + 0.14} w={w + 0.04} h={0.13} />
				</g>
			)

		case 'altbau': {
			const bu = u + 0.58
			const bv = v + 0.14
			const bdu = 0.92
			const bdv = 0.54
			const wallH = 0.34
			const ridgeH = 0.51
			const ridgeV = bv + bdv / 2
			return (
				<g>
					<IsoBlock u={u} v={v + 0.1} w={w} du={0.56} dv={0.4} dw={0.17} stroke={stroke} />
					<IsoBlock u={bu} v={bv} w={w} du={bdu} dv={bdv} dw={wallH} stroke={stroke} />
					<polygon
						points={isoPoints([
							{ u: bu, v: bv, w: w + wallH },
							{ u: bu, v: bv + bdv, w: w + wallH },
							{ u: bu, v: ridgeV, w: w + ridgeH },
						])}
						fill="#edf1f7"
						stroke={stroke}
						strokeWidth={0.95}
						strokeLinejoin="round"
					/>
					<polygon
						points={isoPoints([
							{ u: bu, v: bv, w: w + wallH },
							{ u: bu + bdu, v: bv, w: w + wallH },
							{ u: bu + bdu, v: ridgeV, w: w + ridgeH },
							{ u: bu, v: ridgeV, w: w + ridgeH },
						])}
						fill="#ffffff"
						stroke={stroke}
						strokeWidth={0.95}
						strokeLinejoin="round"
					/>
					<GlassPaneFront u={bu + 0.12} v={bv} w={w + 0.19} du={0.18} dw={0.1} cols={2} rows={2} stroke={stroke} />
					<GlassPaneFront u={bu + 0.37} v={bv} w={w + 0.19} du={0.18} dw={0.1} cols={2} rows={2} stroke={stroke} />
					<GlassPaneFront u={bu + 0.62} v={bv} w={w + 0.19} du={0.18} dw={0.1} cols={2} rows={2} stroke={stroke} />
					<GlassPaneFront u={bu + 0.12} v={bv} w={w + 0.05} du={0.18} dw={0.095} cols={2} rows={2} stroke={stroke} />
					<GlassPaneFront u={bu + 0.37} v={bv} w={w + 0.05} du={0.18} dw={0.095} cols={2} rows={2} stroke={stroke} />
					<GlassPaneFront u={bu + 0.62} v={bv} w={w + 0.05} du={0.18} dw={0.095} cols={2} rows={2} stroke={stroke} />
					<GlassPaneSide u={bu} v={bv + 0.18} w={w + 0.18} dv={0.16} dw={0.1} cols={2} rows={2} stroke={stroke} />
				</g>
			)
		}

		case 'glassArch': {
			const au = u + 0.62
			const av = v + 0.12
			const adu = 1.04
			const adv = 0.48
			const baseW = w + 0.045
			const archH = 0.34
			const steps = 10
			const frontArc: { u: number; v: number; w: number }[] = []
			const backArc: { u: number; v: number; w: number }[] = []
			for (let i = 0; i <= steps; i++) {
				const angle = (Math.PI * i) / steps
				const vOff = (adv / 2) * (1 - Math.cos(angle))
				const wOff = Math.sin(angle) * archH
				frontArc.push({ u: au, v: av + vOff, w: baseW + wOff })
				backArc.push({ u: au + adu, v: av + vOff, w: baseW + wOff })
			}
			const shellPoly = [...frontArc, ...[...backArc].reverse()]
			const ribIndices = [0.2, 0.4, 0.6, 0.8]
			return (
				<g>
					<IsoBlock u={u} v={v} w={w} du={1.82} dv={0.7} dw={0.045} topFill="#f8fafd" stroke={stroke} />
					<IsoBlock u={u + 0.1} v={v + 0.12} w={baseW} du={0.48} dv={0.46} dw={0.175} stroke={stroke} />
					<polygon points={isoPoints(shellPoly)} fill="url(#hv3GlassFront)" stroke={stroke} strokeWidth={0.95} strokeLinejoin="round" />
					<polygon points={isoPoints(frontArc)} fill="url(#hv3GlassSide)" stroke={stroke} strokeWidth={0.95} strokeLinejoin="round" />
					{ribIndices.map(ratio => {
						const ru = au + adu * ratio
						const rib = frontArc.map(pt => ({ u: ru, v: pt.v, w: pt.w }))
						return <path key={ratio} d={isoPolyline(rib)} fill="none" stroke={stroke} strokeWidth={0.62} opacity={0.58} />
					})}
					<path
						d={isoPolyline([
							{ u: au, v: av + adv * 0.5, w: baseW + archH },
							{ u: au + adu, v: av + adv * 0.5, w: baseW + archH },
						])}
						stroke={stroke}
						strokeWidth={0.78}
						fill="none"
					/>
					<GlassPaneFront u={u + 0.18} v={v + 0.12} w={baseW + 0.04} du={0.32} dw={0.095} cols={3} rows={1} stroke={stroke} />
				</g>
			)
		}

		case 'canalPavilion':
			return (
				<g>
					<IsoBlock u={u} v={v} w={w} du={2.08} dv={0.68} dw={0.05} topFill="#f8fafd" stroke={stroke} />
					<polygon
						points={isoPoints([
							{ u: u + 0.1, v: v + 0.08, w: w + 0.052 },
							{ u: u + 1.98, v: v + 0.08, w: w + 0.052 },
							{ u: u + 1.98, v: v + 0.25, w: w + 0.052 },
							{ u: u + 0.1, v: v + 0.25, w: w + 0.052 },
						])}
						fill="url(#hv3GlassFront)"
						stroke="#8397b5"
						strokeWidth={0.68}
					/>
					<IsoBlock u={u + 0.24} v={v + 0.3} w={w + 0.05} du={1.52} dv={0.28} dw={0.18} stroke={stroke} />
					<GlassPaneFront u={u + 0.32} v={v + 0.3} w={w + 0.08} du={1.34} dw={0.115} cols={8} rows={1} stroke={stroke} />
					<IsoBlock u={u + 0.16} v={v + 0.25} w={w + 0.23} du={1.68} dv={0.35} dw={0.03} topFill="#ffffff" stroke={stroke} />
					<TinyTree u={u + 0.13} v={v + 0.44} w={w + 0.05} h={0.14} />
					<TinyTree u={u + 1.92} v={v + 0.44} w={w + 0.05} h={0.14} />
				</g>
			)

		case 'steppedPenthouse':
			return (
				<g>
					<IsoBlock u={u} v={v} w={w} du={1.86} dv={0.7} dw={0.12} stroke={stroke} />
					<GlassPaneFront u={u + 0.16} v={v} w={w + 0.03} du={1.52} dw={0.07} cols={8} rows={1} stroke={stroke} />
					<IsoBlock u={u + 0.3} v={v + 0.14} w={w + 0.12} du={1.36} dv={0.46} dw={0.14} stroke={stroke} />
					<GlassPaneFront u={u + 0.42} v={v + 0.14} w={w + 0.15} du={1.1} dw={0.085} cols={6} rows={1} stroke={stroke} />
					<IsoBlock u={u + 0.78} v={v + 0.2} w={w + 0.26} du={0.74} dv={0.34} dw={0.15} stroke={stroke} />
					<GlassPaneFront u={u + 0.88} v={v + 0.2} w={w + 0.29} du={0.54} dw={0.09} cols={4} rows={1} stroke={stroke} />
					<TinyTree u={u + 0.48} v={v + 0.32} w={w + 0.26} h={0.12} />
				</g>
			)

		case 'courtyardCluster':
			return (
				<g>
					<IsoBlock u={u} v={v} w={w} du={1.82} dv={0.68} dw={0.045} topFill="#f8fafd" stroke={stroke} />
					<IsoBlock u={u + 0.12} v={v + 0.12} w={w + 0.045} du={0.44} dv={0.32} dw={0.15} stroke={stroke} />
					<GlassPaneFront u={u + 0.18} v={v + 0.12} w={w + 0.08} du={0.28} dw={0.08} cols={3} rows={1} stroke={stroke} />
					<IsoBlock u={u + 1.08} v={v + 0.24} w={w + 0.045} du={0.58} dv={0.34} dw={0.23} stroke={stroke} />
					<GlassPaneFront u={u + 1.18} v={v + 0.24} w={w + 0.1} du={0.38} dw={0.115} cols={3} rows={2} stroke={stroke} />
					<IsoBlock u={u + 0.62} v={v + 0.4} w={w + 0.045} du={0.36} dv={0.2} dw={0.11} stroke={stroke} />
					<TinyTree u={u + 0.76} v={v + 0.2} w={w + 0.045} h={0.14} />
					<TinyTree u={u + 0.32} v={v + 0.52} w={w + 0.045} h={0.11} />
				</g>
			)
	}
}

export function ShelfStudioProps() {
	const uBase = BAY_W + 0.28
	const vBase = 0.26
	const frameBottomFront = projectIso(uBase - 0.16, 0.02, W0)
	const frameBottomRight = projectIso(uBase + 0.48, 0.02, W0)
	const frameTopRight = projectIso(uBase + 0.48, 0.22, W0 + 0.62)
	const frameTopFront = projectIso(uBase - 0.16, 0.22, W0 + 0.62)
	const labelPt = projectIso(uBase + 0.18, 0.12, W0 + 0.26)

	return (
		<g className="hv3-studio-props">
			<IsoBlock
				u={BAY_W + 0.96}
				v={vBase}
				w={W0}
				du={0.78}
				dv={0.46}
				dw={0.055}
				topFill="#ffffff"
				rightFill="#f2f5fa"
				leftFill="#e7ecf5"
				stroke="#7486a1"
				strokeWidth={0.82}
			/>
			<IsoBlock
				u={BAY_W + 1.04}
				v={vBase + 0.05}
				w={W0 + 0.055}
				du={0.64}
				dv={0.36}
				dw={0.048}
				topFill="#ffffff"
				rightFill="#f6f8fc"
				leftFill="#ebf0f7"
				stroke="#7486a1"
				strokeWidth={0.82}
			/>
			<path
				d={isoPolyline([
					{ u: BAY_W + 1.12, v: vBase + 0.11, w: W0 + 0.104 },
					{ u: BAY_W + 1.58, v: vBase + 0.11, w: W0 + 0.104 },
				])}
				stroke="#a5b4ca"
				strokeWidth={0.78}
				fill="none"
			/>
			<polygon
				points={`${frameBottomFront.x.toFixed(1)},${frameBottomFront.y.toFixed(1)} ${frameBottomRight.x.toFixed(1)},${frameBottomRight.y.toFixed(1)} ${frameTopRight.x.toFixed(1)},${frameTopRight.y.toFixed(1)} ${frameTopFront.x.toFixed(1)},${frameTopFront.y.toFixed(1)}`}
				fill="#ffffff"
				stroke="#677996"
				strokeWidth={1.08}
				strokeLinejoin="round"
			/>
			<text
				x={labelPt.x}
				y={labelPt.y}
				textAnchor="middle"
				transform={`rotate(-25 ${labelPt.x.toFixed(1)} ${labelPt.y.toFixed(1)})`}
				className="hv3-plaque-mark"
			>
				_a
			</text>
		</g>
	)
}
