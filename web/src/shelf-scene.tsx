import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArbioMascot, ArbioMascotShadow } from './arbio-mascot'
import type { MascotMood } from './arbio-mascot'
import {
	computeBallisticJump,
	isoBoxFaces,
	isoPolyline,
	lerp,
	projectIso,
	sampleBallistic,
} from './iso-math'
import type { BallisticJump, Point2, Vec3 } from './iso-math'
import {
	BAY_W,
	SHELF_D,
	SHELF_HOMES,
	SHELF_T,
	TIER_LEVELS,
} from './shelf-catalog'
import type { HomeActivityState, HomeSignalSpec, ShelfHomeSpec } from './shelf-catalog'
import { ShelfHomeModel, ShelfStudioProps } from './shelf-homes'

export type ShelfActivity = {
	phase: 'working' | 'finished'
	id: number
	title: string
	home: string
	reply: string
	escalated: boolean
	origin: Point2
}

interface QueuedSignal {
	readonly id: number
	readonly homeId: string
	readonly spec: HomeSignalSpec
}

interface FlashOutcome {
	readonly homeId: string
	readonly kind: 'resolved' | 'escalated'
	readonly label: string
	readonly expiresAt: number
}

interface ImpactBurst {
	readonly id: number
	readonly x: number
	readonly y: number
	readonly startedAt: number
	readonly kind: 'land' | 'tap'
}

interface AnimFrameState {
	readonly x: number
	readonly y: number
	readonly shadowX: number
	readonly shadowY: number
	readonly shadowVisible: boolean
	readonly inFrontOfPosts: boolean
	readonly elevation: number
	readonly scaleX: number
	readonly scaleY: number
	readonly tiltDeg: number
	readonly facing: 1 | -1
	readonly lookX: number
	readonly lookY: number
	readonly mood: MascotMood
	readonly eyeOpen: number
	readonly phase: number
	readonly leanOffset: number
	readonly trail: readonly Point2[]
}

const TOTAL_W = BAY_W * 3
const POST_TOP = TIER_LEVELS[3] + 0.34
const POST_R = 0.02

const HOME_BY_ID: ReadonlyMap<string, ShelfHomeSpec> = new Map(
	SHELF_HOMES.map(h => [h.id, h]),
)

function pickSignalForHome(home: ShelfHomeSpec): HomeSignalSpec {
	const needsStaff = Math.random() < 0.2
	const matching = home.signals.filter(signal => (signal.kind === 'escalate') === needsStaff)
	const pool = matching.length ? matching : home.signals
	const signal = pool[Math.floor(Math.random() * pool.length)]
	return needsStaff ? { ...signal, kind: 'escalate', reply: 'Calling staff' } : signal
}

function pickNextRandomHome(excludeIds: ReadonlySet<string>, lastHomeId: string): ShelfHomeSpec {
	const last = HOME_BY_ID.get(lastHomeId)
	const candidates = SHELF_HOMES.filter(h => !excludeIds.has(h.id))
	const pool = candidates.length > 0 ? candidates : SHELF_HOMES
	if (!last) return pool[Math.floor(Math.random() * pool.length)]
	const distant = pool.filter(h => h.bay !== last.bay || Math.abs(h.tier - last.tier) >= 2)
	const weighted = distant.length > 0 && Math.random() < 0.8 ? distant : pool
	return weighted[Math.floor(Math.random() * weighted.length)]
}

function ShelfPost({ u, v, front }: { u: number; v: number; front: boolean }) {
	const bot = projectIso(u, v, 0)
	const top = projectIso(u, v, POST_TOP)
	const leftBot = projectIso(u - POST_R, v, 0)
	const leftTop = projectIso(u - POST_R, v, POST_TOP)
	const rightBot = projectIso(u + POST_R, v, 0)
	const rightTop = projectIso(u + POST_R, v, POST_TOP)
	return (
		<g className={front ? 'hv3-post-front' : 'hv3-post-back'}>
			<polygon
				points={`${leftBot.x.toFixed(1)},${leftBot.y.toFixed(1)} ${rightBot.x.toFixed(1)},${rightBot.y.toFixed(1)} ${rightTop.x.toFixed(1)},${rightTop.y.toFixed(1)} ${leftTop.x.toFixed(1)},${leftTop.y.toFixed(1)}`}
				fill={front ? '#fcfdff' : '#f2f5fa'}
				stroke={front ? '#7385a1' : '#a4b3c9'}
				strokeWidth={front ? 0.9 : 0.72}
			/>
			<line
				x1={bot.x}
				y1={bot.y}
				x2={top.x}
				y2={top.y}
				stroke={front ? '#92a3bd' : '#c0ccde'}
				strokeWidth={0.5}
			/>
		</g>
	)
}

function ShelfPlank({ w }: { w: number }) {
	const faces = isoBoxFaces(0, 0, w, TOTAL_W, SHELF_D, SHELF_T)
	const seam1 = isoPolyline([
		{ u: BAY_W, v: 0, w: w + SHELF_T },
		{ u: BAY_W, v: SHELF_D, w: w + SHELF_T },
	])
	const seam2 = isoPolyline([
		{ u: BAY_W * 2, v: 0, w: w + SHELF_T },
		{ u: BAY_W * 2, v: SHELF_D, w: w + SHELF_T },
	])
	return (
		<g>
			<polygon points={faces.frontLeft} fill="#eaedf4" stroke="#8091ab" strokeWidth={0.85} strokeLinejoin="round" />
			<polygon points={faces.frontRight} fill="#f4f6fa" stroke="#8091ab" strokeWidth={0.85} strokeLinejoin="round" />
			<polygon points={faces.top} fill="#ffffff" stroke="#8091ab" strokeWidth={0.9} strokeLinejoin="round" />
			<path d={seam1} stroke="#bcc8da" strokeWidth={0.72} fill="none" />
			<path d={seam2} stroke="#bcc8da" strokeWidth={0.72} fill="none" />
		</g>
	)
}

export function ShelfScene({ onActivity, listening }: { onActivity: (outcome: ShelfActivity) => void; listening: boolean }) {
	const svgRef = useRef<SVGSVGElement>(null)
	const listeningRef = useRef(listening)
	useEffect(() => { listeningRef.current = listening }, [listening])
	const initialHome = SHELF_HOMES[1]
	const initialPt = projectIso(initialHome.perch.u, initialHome.perch.v, initialHome.perch.w)

	const [hoveredId, setHoveredId] = useState<string | null>(null)
	const [queue, setQueue] = useState<readonly QueuedSignal[]>([])
	const [activeSignal, setActiveSignal] = useState<QueuedSignal | null>(null)
	const [activeHomeId, setActiveHomeId] = useState<string | null>(null)
	const [activePhase, setActivePhase] = useState<'none' | 'working' | 'resolved' | 'escalated'>('none')
	const [flashes, setFlashes] = useState<readonly FlashOutcome[]>([])
	const [bursts, setBursts] = useState<readonly ImpactBurst[]>([])
	const [burstNow, setBurstNow] = useState(0)
	const [anim, setAnim] = useState<AnimFrameState>({
		x: initialPt.x,
		y: initialPt.y,
		shadowX: initialPt.x,
		shadowY: initialPt.y,
		shadowVisible: true,
		inFrontOfPosts: false,
		elevation: 0,
		scaleX: 1,
		scaleY: 1,
		tiltDeg: 0,
		facing: 1,
		lookX: 0,
		lookY: 0,
		mood: 'idle',
		eyeOpen: 1,
		phase: 0,
		leanOffset: 0,
		trail: [],
	})

	const queueRef = useRef<QueuedSignal[]>([])
	const currentHomeRef = useRef<ShelfHomeSpec>(initialHome)
	const nextIdRef = useRef(1)
	const flashesRef = useRef<FlashOutcome[]>([])
	const burstsRef = useRef<ImpactBurst[]>([])

	const triggerHomeSignal = useCallback((homeId: string, prioritize: boolean) => {
		const home = HOME_BY_ID.get(homeId)
		if (!home) return
		if (queueRef.current.some(item => item.homeId === homeId)) return
		const spec = pickSignalForHome(home)
		const entry: QueuedSignal = {
			id: nextIdRef.current++,
			homeId,
			spec,
		}
		if (prioritize) {
			queueRef.current = [entry, ...queueRef.current.slice(0, 2)]
		} else {
			queueRef.current = [...queueRef.current.slice(0, 2), entry]
		}
		setQueue([...queueRef.current])
	}, [])

	useEffect(() => {
		const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches

		function report(phase: ShelfActivity['phase'], home: ShelfHomeSpec, signal: QueuedSignal, point: Point2) {
			const screen = svgRef.current?.getScreenCTM()
			const origin = screen ? new DOMPoint(point.x, point.y).matrixTransform(screen) : point
			onActivity({
				phase,
				id: signal.id,
				title: signal.spec.label,
				home: home.name,
				reply: signal.spec.reply,
				escalated: signal.spec.kind === 'escalate',
				origin,
			})
		}

		type MachineState =
			| { kind: 'idle'; since: number; restUntil: number; facing: 1 | -1 }
			| { kind: 'anticipate'; since: number; target: ShelfHomeSpec; signal: QueuedSignal; facing: 1 | -1 }
			| {
					kind: 'leap'
					since: number
					jump: BallisticJump
					fromFloorW: number
					to: ShelfHomeSpec
					signal: QueuedSignal
					facing: 1 | -1
			  }
			| {
					kind: 'land'
					since: number
					target: ShelfHomeSpec
					signal: QueuedSignal
					impactSpeed: number
					facing: 1 | -1
					reboundFired: boolean
			  }
			| {
					kind: 'work'
					since: number
					target: ShelfHomeSpec
					signal: QueuedSignal
					tap1Fired: boolean
					tap2Fired: boolean
					facing: 1 | -1
			  }
			| { kind: 'resolve'; since: number; target: ShelfHomeSpec; signal: QueuedSignal; facing: 1 | -1 }

		let state: MachineState = {
			kind: 'idle',
			since: performance.now(),
			restUntil: performance.now() + 420,
			facing: 1,
		}

		let nextSpawnAt = performance.now() + 400
		let rafId = 0
		let cancelled = false
		let lastCommit = 0

		const addBurst = (pt: Point2, kind: 'land' | 'tap', now: number) => {
			const entry: ImpactBurst = {
				id: nextIdRef.current++,
				x: pt.x,
				y: pt.y,
				startedAt: now,
				kind,
			}
			burstsRef.current = [...burstsRef.current.filter(b => now - b.startedAt < 480), entry]
			setBursts([...burstsRef.current])
		}

		const firstHome = HOME_BY_ID.get('glassTower') ?? SHELF_HOMES[5]
		const seedEntry: QueuedSignal = {
			id: nextIdRef.current++,
			homeId: firstHome.id,
			spec: pickSignalForHome(firstHome),
		}
		queueRef.current = [seedEntry]
		setQueue([seedEntry])

		const tick = (now: number) => {
			if (cancelled) return
			if (listeningRef.current) {
				rafId = requestAnimationFrame(tick)
				return
			}

			if (flashesRef.current.length > 0) {
				const alive = flashesRef.current.filter(f => f.expiresAt > now)
				if (alive.length !== flashesRef.current.length) {
					flashesRef.current = alive
					setFlashes(alive)
				}
			}

			if (burstsRef.current.length > 0) {
				const alive = burstsRef.current.filter(b => now - b.startedAt < 460)
				if (alive.length !== burstsRef.current.length) {
					burstsRef.current = alive
					setBursts(alive)
				}
			}

			if (now >= nextSpawnAt && queueRef.current.length < 2) {
				const busy = new Set<string>([
					currentHomeRef.current.id,
					...queueRef.current.map(q => q.homeId),
				])
				if (state.kind === 'leap') busy.add(state.to.id)
				else if (state.kind !== 'idle') busy.add(state.target.id)
				const nextHome = pickNextRandomHome(busy, currentHomeRef.current.id)
				const entry: QueuedSignal = {
					id: nextIdRef.current++,
					homeId: nextHome.id,
					spec: pickSignalForHome(nextHome),
				}
				queueRef.current = [...queueRef.current, entry]
				setQueue([...queueRef.current])
				nextSpawnAt = now + (reduced ? 3400 : 1850 + Math.random() * 1050)
			}

			const sec = now / 1000
			const cycle = sec % 3.9
			let blinkFactor = 1
			if (cycle > 3.58 && cycle < 3.84) {
				const u = (cycle - 3.58) / 0.26
				blinkFactor = 0.5 + 0.5 * Math.cos(u * Math.PI * 2)
			}

			let frame: AnimFrameState

			if (state.kind === 'idle') {
				const home = currentHomeRef.current
				const pt = projectIso(home.perch.u, home.perch.v, home.perch.w)
				const breathe = Math.sin(sec * 2.8) * 0.032
				let facing = state.facing

				if (now >= state.restUntil && queueRef.current.length > 0) {
					const [nextSig, ...rest] = queueRef.current
					const target = HOME_BY_ID.get(nextSig.homeId)
					queueRef.current = rest
					setQueue([...rest])
					if (target) {
						setActiveSignal(nextSig)
						const tp = projectIso(target.perch.u, target.perch.v, target.perch.w)
						facing = tp.x >= pt.x ? 1 : -1
						state = { kind: 'anticipate', since: now, target, signal: nextSig, facing }
					}
				}

				const peekTarget = queueRef.current[0] ? HOME_BY_ID.get(queueRef.current[0].homeId) : null
				let lookX = Math.sin(sec * 0.85) * 0.35
				let lookY = 0
				if (peekTarget) {
					const tp = projectIso(peekTarget.perch.u, peekTarget.perch.v, peekTarget.perch.w)
					const dx = tp.x - pt.x
					const dy = tp.y - pt.y
					const mag = Math.hypot(dx, dy) || 1
					lookX = dx / mag
					lookY = dy / mag
				}

				frame = {
					x: pt.x,
					y: pt.y,
					shadowX: pt.x,
					shadowY: pt.y,
					shadowVisible: true,
					inFrontOfPosts: home.perch.v < 0.06,
					elevation: 0,
					scaleX: 1 - breathe * 0.65,
					scaleY: 1 + breathe,
					tiltDeg: 0,
					facing,
					lookX,
					lookY,
					mood: peekTarget ? 'alert' : 'idle',
					eyeOpen: blinkFactor,
					phase: sec,
					leanOffset: 0,
					trail: [],
				}
			} else if (state.kind === 'anticipate') {
				const dur = reduced ? 130 : 240
				const t = Math.min(1, (now - state.since) / dur)
				const home = currentHomeRef.current
				const pt = projectIso(home.perch.u, home.perch.v, home.perch.w)
				const tp = projectIso(state.target.perch.u, state.target.perch.v, state.target.perch.w)
				const dx = tp.x - pt.x
				const dy = tp.y - pt.y
				const mag = Math.hypot(dx, dy) || 1

				const squash = Math.sin(t * Math.PI * 0.5)
				frame = {
					x: pt.x,
					y: pt.y + squash * 4.5,
					shadowX: pt.x,
					shadowY: pt.y,
					shadowVisible: true,
					inFrontOfPosts: home.perch.v < 0.06,
					elevation: 0,
					scaleX: 1 + squash * 0.28,
					scaleY: 1 - squash * 0.32,
					tiltDeg: state.facing * squash * 7,
					facing: state.facing,
					lookX: dx / mag,
					lookY: dy / mag,
					mood: 'alert',
					eyeOpen: Math.max(0, 1 - t * 1.4),
					phase: sec,
					leanOffset: 0,
					trail: [],
				}

				if (t >= 1) {
					const crossTier = home.tier !== state.target.tier
					const jump = computeBallisticJump(home.perch, state.target.perch, crossTier)
					state = {
						kind: 'leap',
						since: now,
						jump: reduced ? { ...jump, durationSec: jump.durationSec * 0.55 } : jump,
						fromFloorW: home.perch.w,
						to: state.target,
						signal: state.signal,
						facing: state.facing,
					}
				}
			} else if (state.kind === 'leap') {
				const elapsedSec = (now - state.since) / 1000
				const sample = sampleBallistic(state.jump, elapsedSec)
				const { pos, vel, t } = sample
				const pt = projectIso(pos.u, pos.v, pos.w)
				const groundW = lerp(state.fromFloorW, state.to.perch.w, t)
				const groundPt = projectIso(pos.u, Math.max(0.04, pos.v), groundW)
				const elevation = Math.max(0, pos.w - groundW)

				const screenVx = (vel.u - vel.v) * 0.9
				const screenVy = -(vel.u + vel.v) * 0.42 - vel.w
				const speed = Math.hypot(screenVx, screenVy) || 1
				const velocityTilt = Math.max(
					-28,
					Math.min(28, Math.atan2(screenVy, Math.abs(screenVx) + 2.4) * (180 / Math.PI) * state.facing * 0.65),
				)

				const stretch = Math.min(0.24, Math.abs(vel.w) * 0.042)
				const trailPoints: Point2[] = []
				const steps = 14
				for (let i = 0; i <= steps; i++) {
					const st = (t * i) / steps
					if (st < Math.max(0, t - 0.52)) continue
					const p3: Vec3 = sampleBallistic(state.jump, st * state.jump.durationSec).pos
					trailPoints.push(projectIso(p3.u, p3.v, p3.w))
				}

				frame = {
					x: pt.x,
					y: pt.y,
					shadowX: groundPt.x,
					shadowY: groundPt.y,
					shadowVisible: pos.v > -0.2,
					inFrontOfPosts: pos.v < 0.08,
					elevation,
					scaleX: 1 - stretch * 0.72,
					scaleY: 1 + stretch,
					tiltDeg: velocityTilt,
					facing: state.facing,
					lookX: screenVx / speed,
					lookY: screenVy / speed,
					mood: 'leaping',
					eyeOpen: 0,
					phase: sec,
					leanOffset: 0,
					trail: trailPoints,
				}

				if (t >= 1) {
					currentHomeRef.current = state.to
					setActiveHomeId(state.to.id)
					setActivePhase('working')
					const landPt = projectIso(state.to.perch.u, state.to.perch.v, state.to.perch.w)
					addBurst(landPt, 'land', now)
					const touchPt = projectIso(state.to.touchTarget.u, state.to.touchTarget.v, state.to.touchTarget.w)
					const workFacing: 1 | -1 = touchPt.x >= landPt.x ? 1 : -1
					state = {
						kind: 'land',
						since: now,
						target: state.to,
						signal: state.signal,
						impactSpeed: state.jump.impactSpeed,
						facing: workFacing,
						reboundFired: false,
					}
				}
			} else if (state.kind === 'land') {
				const dur = reduced ? 180 : 440
				const t = Math.min(1, (now - state.since) / dur)
				const pt = projectIso(state.target.perch.u, state.target.perch.v, state.target.perch.w)
				const impactFactor = Math.min(1.4, Math.max(0.75, state.impactSpeed / 3.8))

				let hopY = 0
				let scaleX = 1
				let scaleY = 1
				let eyeOpen = 0

				if (t < 0.24) {
					const u = t / 0.24
					const s = Math.sin(u * Math.PI) * impactFactor
					scaleX = 1 + s * 0.34
					scaleY = 1 - s * 0.36
					hopY = -s * 4.5
				} else if (t < 0.62) {
					const u = (t - 0.24) / 0.38
					const arc = 4 * u * (1 - u)
					hopY = arc * 15 * impactFactor
					scaleX = 1 - arc * 0.1
					scaleY = 1 + arc * 0.12
					eyeOpen = Math.max(0, (u - 0.5) * 1.4)
				} else {
					if (!state.reboundFired) {
						state.reboundFired = true
						addBurst(pt, 'land', now)
					}
					const u = (t - 0.62) / 0.38
					const settle = Math.exp(-5.5 * u) * Math.sin(u * Math.PI * 1.5)
					scaleX = 1 + settle * 0.18
					scaleY = 1 - settle * 0.2
					eyeOpen = Math.min(1, 0.35 + u * 0.9)
				}

				frame = {
					x: pt.x,
					y: pt.y - hopY,
					shadowX: pt.x,
					shadowY: pt.y,
					shadowVisible: true,
					inFrontOfPosts: state.target.perch.v < 0.06,
					elevation: Math.max(0, hopY / 28),
					scaleX,
					scaleY,
					tiltDeg: 0,
					facing: state.facing,
					lookX: state.facing * 0.5,
					lookY: 0.25,
					mood: 'working',
					eyeOpen,
					phase: sec,
					leanOffset: 0,
					trail: [],
				}
				if (t >= 1) {
					report('working', state.target, state.signal, pt)
					state = {
						kind: 'work',
						since: now,
						target: state.target,
						signal: state.signal,
						tap1Fired: false,
						tap2Fired: false,
						facing: state.facing,
					}
				}
			} else if (state.kind === 'work') {
				const dur = reduced ? 680 : 1550
				const t = Math.min(1, (now - state.since) / dur)
				const pt = projectIso(state.target.perch.u, state.target.perch.v, state.target.perch.w)
				const touchPt = projectIso(state.target.touchTarget.u, state.target.touchTarget.v, state.target.touchTarget.w)

				const pulse1 = t >= 0.18 && t <= 0.44 ? Math.sin(((t - 0.18) / 0.26) * Math.PI) : 0
				const pulse2 = t >= 0.54 && t <= 0.8 ? Math.sin(((t - 0.54) / 0.26) * Math.PI) : 0
				const tapAmp = Math.max(pulse1, pulse2)

				if (t >= 0.3 && !state.tap1Fired) {
					state.tap1Fired = true
					addBurst(touchPt, 'tap', now)
				}
				if (t >= 0.66 && !state.tap2Fired) {
					state.tap2Fired = true
					addBurst(touchPt, 'tap', now)
				}

				const scanLook = Math.sin(t * Math.PI * 3.5) * 0.85

				frame = {
					x: pt.x,
					y: pt.y - Math.abs(Math.sin(t * Math.PI * 2)) * 2.5,
					shadowX: pt.x,
					shadowY: pt.y,
					shadowVisible: true,
					inFrontOfPosts: state.target.perch.v < 0.06,
					elevation: 0.04,
					scaleX: 1 + tapAmp * 0.09,
					scaleY: 1 - tapAmp * 0.09,
					tiltDeg: state.facing * tapAmp * 10,
					facing: state.facing,
					lookX: scanLook,
					lookY: 0.2,
					mood: 'working',
					eyeOpen: blinkFactor,
					phase: sec,
					leanOffset: state.facing * tapAmp * 5,
					trail: [],
				}
				if (t >= 1) {
					const isEscalate = state.signal.spec.kind === 'escalate'
					setActivePhase(isEscalate ? 'escalated' : 'resolved')
					setActiveSignal(null)
					report('finished', state.target, state.signal, pt)
					const outcome: FlashOutcome = {
						homeId: state.target.id,
						kind: isEscalate ? 'escalated' : 'resolved',
						label: isEscalate ? `→ ${state.signal.spec.reply}` : `✓ ${state.signal.spec.reply}`,
						expiresAt: now + 1350,
					}
					flashesRef.current = [...flashesRef.current.filter(f => f.homeId !== outcome.homeId), outcome]
					setFlashes([...flashesRef.current])
					state = { kind: 'resolve', since: now, target: state.target, signal: state.signal, facing: state.facing }
				}
			} else {
				const dur = reduced ? 520 : 720
				const t = Math.min(1, (now - state.since) / dur)
				const pt = projectIso(state.target.perch.u, state.target.perch.v, state.target.perch.w)
				const hopT = Math.min(1, t / 0.48)
				const hop = t < 0.48 ? 4 * hopT * (1 - hopT) * 11 : 0
				const isEscalate = state.signal.spec.kind === 'escalate'

				frame = {
					x: pt.x,
					y: pt.y - hop,
					shadowX: pt.x,
					shadowY: pt.y,
					shadowVisible: true,
					inFrontOfPosts: state.target.perch.v < 0.06,
					elevation: hop / 28,
					scaleX: 1 - hop * 0.008,
					scaleY: 1 + hop * 0.01,
					tiltDeg: 0,
					facing: state.facing,
					lookX: 0,
					lookY: 0,
					mood: isEscalate ? 'escalate' : 'happy',
					eyeOpen: 1,
					phase: sec,
					leanOffset: 0,
					trail: [],
				}
				if (t >= 1) {
					setActiveHomeId(null)
					setActivePhase('none')
					state = { kind: 'idle', since: now, restUntil: now + (reduced ? 650 : 240), facing: state.facing }
				}
			}

			if (now - lastCommit >= 16) {
				lastCommit = now
				setAnim(frame)
				if (burstsRef.current.length > 0) setBurstNow(now)
			}
			rafId = requestAnimationFrame(tick)
		}

		rafId = requestAnimationFrame(tick)
		return () => {
			cancelled = true
			if (rafId) cancelAnimationFrame(rafId)
		}
	}, [onActivity])

	const homeStateMap = useMemo(() => {
		const map = new Map<string, HomeActivityState>()
		for (const home of SHELF_HOMES) map.set(home.id, 'idle')
		for (const item of queue) map.set(item.homeId, 'signaling')
		for (const flash of flashes) map.set(flash.homeId, flash.kind)
		if (activeHomeId && activePhase !== 'none') map.set(activeHomeId, activePhase)
		return map
	}, [queue, flashes, activeHomeId, activePhase])

	const postPositions = [0, BAY_W, BAY_W * 2, BAY_W * 3]
	const homesByTier = useMemo(() => {
		const grouped: ShelfHomeSpec[][] = [[], [], [], []]
		for (const h of SHELF_HOMES) grouped[h.tier].push(h)
		for (const list of grouped) list.sort((a, b) => b.bay - a.bay)
		return grouped
	}, [])

	const mascotElement = (
		<ArbioMascot
			x={anim.x}
			y={anim.y}
			shadowX={anim.shadowX}
			shadowY={anim.shadowY}
			shadowVisible={anim.shadowVisible}
			elevation={anim.elevation}
			scaleX={anim.scaleX * 1.16}
			scaleY={anim.scaleY * 1.16}
			tiltDeg={anim.tiltDeg}
			facing={anim.facing}
			lookX={anim.lookX}
			lookY={anim.lookY}
			mood={anim.mood}
			eyeOpen={anim.eyeOpen}
			phase={anim.phase}
			leanOffset={anim.leanOffset}
		/>
	)

	return (
		<svg
			ref={svgRef}
			className="hv3-shelf-svg"
			viewBox="184 -20 884 865"
			role="img"
			aria-label="Isometric architectural shelf of diverse homes and glass towers with an autonomous orange bouncing concierge capsule leaping across tiers to handle guest signals"
		>
			<defs>
				<radialGradient id="hv3OrangeCapsule" cx="34%" cy="28%" r="72%">
					<stop offset="0%" stopColor="#ffae42" />
					<stop offset="42%" stopColor="#ff7315" />
					<stop offset="82%" stopColor="#f25705" />
					<stop offset="100%" stopColor="#d94400" />
				</radialGradient>
				<linearGradient id="hv3GlassFront" x1="0" y1="0" x2="1" y2="1">
					<stop offset="0%" stopColor="#eef5ff" stopOpacity="0.88" />
					<stop offset="50%" stopColor="#dbe9fa" stopOpacity="0.62" />
					<stop offset="100%" stopColor="#f8fbff" stopOpacity="0.82" />
				</linearGradient>
				<linearGradient id="hv3GlassSide" x1="0" y1="0" x2="1" y2="1">
					<stop offset="0%" stopColor="#d7e4f5" stopOpacity="0.72" />
					<stop offset="100%" stopColor="#eaf1fa" stopOpacity="0.58" />
				</linearGradient>
				<filter id="hv3PillShadow" x="-20%" y="-30%" width="140%" height="180%">
					<feDropShadow dx="0" dy="4" stdDeviation="5" floodColor="#09214d" floodOpacity="0.1" />
				</filter>
			</defs>

			<g className="hv3-posts-back-group">
				{postPositions.map(u => (
					<ShelfPost key={`back-${u}`} u={u} v={SHELF_D} front={false} />
				))}
			</g>

			{TIER_LEVELS.map((tierW, tierIdx) => (
				<g key={`tier-${tierIdx}`}>
					<ShelfPlank w={tierW} />
					{tierIdx === 0 && <ShelfStudioProps />}
					{homesByTier[tierIdx].map(home => {
						const st = homeStateMap.get(home.id) ?? 'idle'
						const isHovered = hoveredId === home.id
						return (
							<g
								key={home.id}
								className="hv3-home-hit"
								role="button"
								tabIndex={0}
								aria-label={`Send guest signal to ${home.name} in ${home.city}`}
								onClick={() => triggerHomeSignal(home.id, true)}
								onFocus={() => setHoveredId(home.id)}
								onBlur={() => setHoveredId(prev => prev === home.id ? null : prev)}
								onMouseEnter={() => setHoveredId(home.id)}
								onMouseLeave={() => setHoveredId(prev => (prev === home.id ? null : prev))}
								onKeyDown={e => {
									if (e.key === 'Enter' || e.key === ' ') {
										e.preventDefault()
										triggerHomeSignal(home.id, true)
									}
								}}
							>
								<ShelfHomeModel home={home} state={st} hovered={isHovered} />
							</g>
						)
					})}
				</g>
			))}

			<ArbioMascotShadow
				shadowX={anim.shadowX}
				shadowY={anim.shadowY}
				elevation={anim.elevation}
				visible={anim.shadowVisible && !listening}
			/>

			{!listening && !anim.inFrontOfPosts && mascotElement}

			<g className="hv3-posts-front-group" pointerEvents="none">
				{postPositions.map(u => (
					<ShelfPost key={`front-${u}`} u={u} v={0} front={true} />
				))}
			</g>

			<g className="hv3-bursts-layer" pointerEvents="none">
				{bursts.map(b => {
					const p = Math.max(0, Math.min(1, (burstNow - b.startedAt) / 420))
					const op = (1 - p) * 0.72
					if (b.kind === 'tap') {
						return (
							<circle
								key={b.id}
								cx={b.x}
								cy={b.y}
								r={5 + p * 18}
								fill="none"
								stroke="#ea580c"
								strokeWidth={1.6 * (1 - p * 0.5)}
								opacity={op}
							/>
						)
					}
					const spread = 6 + p * 16
					return (
						<g key={b.id} stroke="#425573" strokeWidth={1.3} strokeLinecap="round" opacity={op}>
							<line x1={b.x - spread} y1={b.y - p * 4} x2={b.x - spread - 5} y2={b.y - p * 6} />
							<line x1={b.x + spread} y1={b.y - p * 4} x2={b.x + spread + 5} y2={b.y - p * 6} />
							<line x1={b.x} y1={b.y + 3 + p * 4} x2={b.x} y2={b.y + 7 + p * 5} />
						</g>
					)
				})}
			</g>

			{anim.trail.length > 1 && (
				<g pointerEvents="none">
					<path
						d={anim.trail
							.map((pt, i) => `${i === 0 ? 'M' : 'L'}${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
							.join(' ')}
						fill="none"
						stroke="#f97316"
						strokeWidth="2.1"
						strokeLinecap="round"
						strokeDasharray="2 7"
						opacity="0.54"
					/>
				</g>
			)}

			{!listening && anim.inFrontOfPosts && mascotElement}

			<g className="hv3-signals-layer" pointerEvents="none">
				{(activeSignal ? [activeSignal, ...queue.filter(item => item.homeId !== activeSignal.homeId)] : queue).map(item => {
					const home = HOME_BY_ID.get(item.homeId)
					if (!home) return null
					const anchor = projectIso(home.signalAnchor.u, home.signalAnchor.v, home.signalAnchor.w)
					const ringPt = projectIso(home.touchTarget.u, home.touchTarget.v, home.touchTarget.w)
					const isEsc = item.spec.kind === 'escalate'
					const accent = isEsc ? '#e11d48' : '#ea580c'
					const pillW = Math.max(82, item.spec.label.length * 7.8 + 32)
					return (
						<g key={item.id}>
							<g transform={`translate(${ringPt.x.toFixed(1)} ${ringPt.y.toFixed(1)})`}>
								<ellipse cx="0" cy="0" rx="16" ry="7.5" fill="none" stroke={accent} strokeWidth="1.5" className="hv3-radar-ring" />
								<ellipse cx="0" cy="0" rx="16" ry="7.5" fill="none" stroke={accent} strokeWidth="1.1" className="hv3-radar-ring hv3-radar-ring-delay" />
							</g>
							<g transform={`translate(${anchor.x.toFixed(1)} ${anchor.y.toFixed(1)})`}>
								<g filter="url(#hv3PillShadow)" className="hv3-signal-pill">
									<rect
										x={-pillW / 2}
										y="-21"
										width={pillW}
										height="28"
										rx="14"
										fill="#ffffff"
										stroke={accent}
										strokeWidth="1.2"
									/>
									<circle cx={-pillW / 2 + 11.5} cy="-7" r="3.5" fill={accent} />
									<text x={-pillW / 2 + 22} y="-2.5" className="hv3-pill-text" fill="#132642">
										{item.spec.label}
									</text>
								</g>
							</g>
						</g>
					)
				})}

				{flashes.map(flash => {
					const home = HOME_BY_ID.get(flash.homeId)
					if (!home) return null
					const anchor = projectIso(home.perch.u, home.perch.v, home.perch.w + 0.56)
					const isEsc = flash.kind === 'escalated'
					const accent = isEsc ? '#e11d48' : '#059669'
					const pillW = Math.max(84, flash.label.length * 7.8 + 28)
					return (
						<g
							key={`${flash.homeId}-${flash.expiresAt}`}
							transform={`translate(${anchor.x.toFixed(1)} ${anchor.y.toFixed(1)})`}
						>
							<g filter="url(#hv3PillShadow)" className="hv3-outcome-pill">
								<rect
									x={-pillW / 2}
									y="-21"
									width={pillW}
									height="28"
									rx="14"
									fill="#ffffff"
									stroke={accent}
									strokeWidth="1.2"
								/>
								<text x="0" y="-2.5" textAnchor="middle" className="hv3-pill-text" fill={accent}>
									{flash.label}
								</text>
							</g>
						</g>
					)
				})}

				{hoveredId && !queue.some(q => q.homeId === hoveredId) && !flashes.some(f => f.homeId === hoveredId) && (() => {
					const home = HOME_BY_ID.get(hoveredId)
					if (!home) return null
					const anchor = projectIso(home.signalAnchor.u, home.signalAnchor.v, home.signalAnchor.w)
					const label = `${home.name} · ${home.city}`
					const pillW = Math.max(108, label.length * 7.4 + 28)
					return (
						<g transform={`translate(${anchor.x.toFixed(1)} ${anchor.y.toFixed(1)})`} filter="url(#hv3PillShadow)">
							<rect
								x={-pillW / 2}
								y="-21"
								width={pillW}
								height="28"
								rx="14"
								fill="#ffffff"
								stroke="#3c4d66"
								strokeWidth="1.1"
							/>
							<text x="0" y="-2.5" textAnchor="middle" className="hv3-pill-text" fill="#132642">
								{label}
							</text>
						</g>
					)
				})()}
			</g>
		</svg>
	)
}
