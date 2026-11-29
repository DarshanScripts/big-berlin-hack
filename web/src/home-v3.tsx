import { useEffect } from 'react'
import { HeroHeadline } from './hero-headline'
import { ShelfScene } from './shelf-scene'
import './home-v3.css'

export function HomeV3Page() {
	useEffect(() => {
		const onKeyDown = (event: KeyboardEvent) => {
			if (event.metaKey || event.ctrlKey || event.altKey) return
			if (event.target instanceof HTMLElement && ['INPUT', 'TEXTAREA'].includes(event.target.tagName)) return
			if (event.key === '1') location.assign('/')
			else if (event.key === '2') location.assign('/v2')
			else if (event.key === '4') location.assign('/v4')
		}
		window.addEventListener('keydown', onKeyDown)
		return () => window.removeEventListener('keydown', onKeyDown)
	}, [])

	return (
		<section className="hv3-page" aria-labelledby="home-hero-title">
			<div className="hv3-header">
				<HeroHeadline />
			</div>

			<div className="hv3-stage">
				<ShelfScene />
			</div>

			<div className="hv3-footer">
				<a className="hv3-cta" href="/ops">
					Get Started
				</a>
			</div>
		</section>
	)
}
