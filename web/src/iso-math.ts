export interface Vec3 {
	readonly u: number
	readonly v: number
	readonly w: number
}

export interface Point2 {
	readonly x: number
	readonly y: number
}

const COS_ISO = 0.9
const SIN_ISO = 0.42

export const ISO_ORIGIN_X = 315
export const ISO_ORIGIN_Y = 835
export const ISO_SCALE = 112

export function projectIso(u: number, v: number, w: number): Point2 {
	return {
		x: ISO_ORIGIN_X + (u - v) * COS_ISO * ISO_SCALE,
		y: ISO_ORIGIN_Y - (u + v) * SIN_ISO * ISO_SCALE - w * ISO_SCALE,
	}
}

export function isoPoints(verts: readonly Vec3[]): string {
	return verts
		.map(p => {
			const pt = projectIso(p.u, p.v, p.w)
			return `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`
		})
		.join(' ')
}

export function isoPolyline(verts: readonly Vec3[]): string {
	return verts
		.map((p, idx) => {
			const pt = projectIso(p.u, p.v, p.w)
			return `${idx === 0 ? 'M' : 'L'}${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`
		})
		.join(' ')
}

export interface BoxFaces {
	readonly top: string
	readonly frontRight: string
	readonly frontLeft: string
}

export function isoBoxFaces(
	u0: number,
	v0: number,
	w0: number,
	du: number,
	dv: number,
	dw: number,
): BoxFaces {
	const u1 = u0 + du
	const v1 = v0 + dv
	const w1 = w0 + dw

	const top = isoPoints([
		{ u: u0, v: v0, w: w1 },
		{ u: u1, v: v0, w: w1 },
		{ u: u1, v: v1, w: w1 },
		{ u: u0, v: v1, w: w1 },
	])

	const frontRight = isoPoints([
		{ u: u0, v: v0, w: w0 },
		{ u: u1, v: v0, w: w0 },
		{ u: u1, v: v0, w: w1 },
		{ u: u0, v: v0, w: w1 },
	])

	const frontLeft = isoPoints([
		{ u: u0, v: v0, w: w0 },
		{ u: u0, v: v1, w: w0 },
		{ u: u0, v: v1, w: w1 },
		{ u: u0, v: v0, w: w1 },
	])

	return { top, frontRight, frontLeft }
}

export function lerp(a: number, b: number, t: number): number {
	return a + (b - a) * t
}

export interface BallisticJump {
	readonly from: Vec3
	readonly to: Vec3
	readonly gravity: number
	readonly durationSec: number
	readonly vw0: number
	readonly vu: number
	readonly vv: number
	readonly frontSweep: number
	readonly impactSpeed: number
}

export function computeBallisticJump(from: Vec3, to: Vec3, crossTier: boolean): BallisticJump {
	const gravity = 12.6
	const du = to.u - from.u
	const dv = to.v - from.v
	const dw = to.w - from.w
	const horizDist = Math.hypot(du, dv)
	const apexClearance = crossTier
		? Math.max(0.4, Math.min(0.76, 0.34 + horizDist * 0.085))
		: Math.max(0.32, Math.min(0.64, 0.28 + horizDist * 0.08))
	const apexW = Math.max(from.w, to.w) + apexClearance
	const rise = Math.max(0.1, apexW - from.w)
	const drop = Math.max(0.1, apexW - to.w)
	const vw0 = Math.sqrt(2 * gravity * rise)
	const tUp = vw0 / gravity
	const tDown = Math.sqrt((2 * drop) / gravity)
	const durationSec = Math.max(0.42, tUp + tDown)
	const impactSpeed = gravity * tDown
	const frontSweep = crossTier ? -Math.min(0.72, 0.42 + Math.abs(dw) * 0.12) : -Math.min(0.26, horizDist * 0.05)

	return {
		from,
		to,
		gravity,
		durationSec,
		vw0,
		vu: du / durationSec,
		vv: dv / durationSec,
		frontSweep,
		impactSpeed,
	}
}

export function sampleBallistic(jump: BallisticJump, elapsedSec: number): {
	readonly pos: Vec3
	readonly vel: Vec3
	readonly t: number
} {
	const t = Math.max(0, Math.min(1, elapsedSec / jump.durationSec))
	const s = t * jump.durationSec
	const sweep = Math.sin(Math.PI * t) * jump.frontSweep
	const sweepDeriv = (Math.PI * Math.cos(Math.PI * t) * jump.frontSweep) / jump.durationSec

	const u = jump.from.u + jump.vu * s
	const v = jump.from.v + jump.vv * s + sweep
	const w = jump.from.w + jump.vw0 * s - 0.5 * jump.gravity * s * s

	const vel: Vec3 = {
		u: jump.vu,
		v: jump.vv + sweepDeriv,
		w: jump.vw0 - jump.gravity * s,
	}

	return { pos: { u, v, w }, vel, t }
}
