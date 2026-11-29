import { useEffect, useState } from 'react'

const PHRASES: readonly string[] = [
	'ARBIO',
	'Every Stay',
	'Dream Away',
	'Zero Delay',
	'Night or Day',
	'Smooth the Way',
	'Here to Stay',
]

const GLYPHS = 'ABCDEFGHJKLMNPQRSTUVWXYZ0123456789#%&*+=/<>'
const DECODE_MS = 520
const HOLD_MS = 1250
const SWAP_INTERVAL_MS = 32

function scrambleText(target: string, elapsed: number, reveals: readonly number[]): string {
	let out = ''
	for (let i = 0; i < target.length; i++) {
		const ch = target[i]
		if (ch === ' ' || ch === '/' || elapsed >= reveals[i]) {
			out += ch
		} else {
			out += GLYPHS.charAt(Math.floor(Math.random() * GLYPHS.length))
		}
	}
	return out
}

export function HeroHeadline() {
	const [index, setIndex] = useState(0)
	const [display, setDisplay] = useState(() => PHRASES[0])

	useEffect(() => {
		const phrase = PHRASES[index]
		const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
		let cancelled = false
		let rafId = 0
		const timers: number[] = []

		const schedule = (fn: () => void, ms: number) => {
			const id = window.setTimeout(() => {
				if (!cancelled) fn()
			}, ms)
			timers.push(id)
		}

		if (reduced) {
			schedule(() => {
				setDisplay(phrase)
				schedule(() => {
					setIndex(prev => (prev + 1) % PHRASES.length)
				}, HOLD_MS + 600)
			}, 0)
			return () => {
				cancelled = true
				timers.forEach(clearTimeout)
			}
		}

		const reveals = Array.from(phrase, () => DECODE_MS * (0.18 + Math.random() * 0.82))
		const start = performance.now()
		let lastSwap = 0

		const step = (now: number) => {
			if (cancelled) return
			const elapsed = now - start
			if (elapsed >= DECODE_MS) {
				setDisplay(phrase)
				schedule(() => {
					setIndex(prev => (prev + 1) % PHRASES.length)
				}, HOLD_MS)
				return
			}
			if (now - lastSwap >= SWAP_INTERVAL_MS) {
				lastSwap = now
				setDisplay(scrambleText(phrase, elapsed, reveals))
			}
			rafId = requestAnimationFrame(step)
		}

		rafId = requestAnimationFrame(step)

		return () => {
			cancelled = true
			if (rafId) cancelAnimationFrame(rafId)
			timers.forEach(clearTimeout)
		}
	}, [index])

	return (
		<h1 id="home-hero-title" className="home-headline">
			<span className="sr-only" aria-live="polite">{PHRASES[index]}</span>
			<span className="home-headline-fx" aria-hidden="true">{display}</span>
		</h1>
	)
}
