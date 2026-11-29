import { useEffect, useState } from 'react'
import { HeroHeadline } from './hero-headline'
import { HeroWindCanvas } from './hero-wind'
import type { SceneMotionMode } from './hero-wind'
import './home.css'

export type HomeVersionId = 'v1' | 'v2' | 'v4'

interface HomeScene {
	readonly id: HomeVersionId
	readonly imageSrc: string
	readonly maskSrc: string
	readonly mode: SceneMotionMode
	readonly compactTop: boolean
}

const SCENES: Record<HomeVersionId, HomeScene> = {
	v1: {
		id: 'v1',
		imageSrc: '/hero-architecture.jpg',
		maskSrc: '/hero-foliage-mask.png',
		mode: 'foliage',
		compactTop: false,
	},
	v2: {
		id: 'v2',
		imageSrc: '/hero-bridge.jpg',
		maskSrc: '/hero-bridge-mask.png',
		mode: 'water-mist',
		compactTop: false,
	},
	v4: {
		id: 'v4',
		imageSrc: '/hero-shell.jpg',
		maskSrc: '/hero-shell-mask.png',
		mode: 'pool-scrub',
		compactTop: true,
	},
}

const VERSION_ORDER: readonly HomeVersionId[] = ['v1', 'v2', 'v4']

function parseVersion(pathname: string, search: string): HomeVersionId {
	if (pathname === '/v2') return 'v2'
	if (pathname === '/v4') return 'v4'
	const param = new URLSearchParams(search).get('v')
	if (param === '2' || param === 'v2') return 'v2'
	if (param === '4' || param === 'v4') return 'v4'
	return 'v1'
}

export function HomePage({ path }: { path: string }) {
	const [version, setVersion] = useState<HomeVersionId>(() => parseVersion(path, location.search))
	const scene = SCENES[version]

	useEffect(() => {
		const onKeyDown = (event: KeyboardEvent) => {
			if (event.metaKey || event.ctrlKey || event.altKey) return
			if (event.key === '3') {
				location.assign('/v3')
				return
			}
			let next: HomeVersionId | null = null
			if (event.key === '1') next = 'v1'
			else if (event.key === '2') next = 'v2'
			else if (event.key === '4') next = 'v4'
			else if (event.key === 'ArrowRight') {
				const idx = VERSION_ORDER.indexOf(version)
				next = VERSION_ORDER[(idx + 1) % VERSION_ORDER.length]
			} else if (event.key === 'ArrowLeft') {
				const idx = VERSION_ORDER.indexOf(version)
				next = VERSION_ORDER[(idx + VERSION_ORDER.length - 1) % VERSION_ORDER.length]
			}
			if (next && next !== version) {
				setVersion(next)
				history.replaceState(null, '', next === 'v1' ? '/' : `/${next}`)
			}
		}
		window.addEventListener('keydown', onKeyDown)
		return () => window.removeEventListener('keydown', onKeyDown)
	}, [version])

	return (
		<section
			className={scene.compactTop ? 'home-hero home-hero-compact' : 'home-hero'}
			aria-labelledby="home-hero-title"
		>
			<img
				key={scene.imageSrc}
				className="home-hero-image"
				src={scene.imageSrc}
				alt=""
				aria-hidden="true"
				decoding="async"
				fetchPriority="high"
			/>
			<HeroWindCanvas key={scene.id} imageSrc={scene.imageSrc} maskSrc={scene.maskSrc} mode={scene.mode} />
			<div className="home-hero-content">
				<HeroHeadline />
				<a className="home-cta" href="/ops">Get Started</a>
			</div>
		</section>
	)
}
