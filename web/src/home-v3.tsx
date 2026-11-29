import { useCallback, useRef, useState } from 'react'
import { HeroHeadline } from './hero-headline'
import { ShelfScene } from './shelf-scene'
import type { ShelfActivity } from './shelf-scene'
import { ShelfTicketBoard } from './shelf-ticket-board'
import type { ShelfTicketBoardHandle } from './shelf-ticket-board'
import './home-v3.css'

export function HomeV3Page() {
	const stage = useRef<HTMLDivElement>(null)
	const board = useRef<ShelfTicketBoardHandle>(null)
	const [listening, setListening] = useState(false)
	const recordActivity = useCallback((outcome: ShelfActivity) => board.current?.record(outcome), [])

	return (
		<section className="hv3-page" aria-labelledby="home-hero-title">
			<div className="hv3-header">
				<HeroHeadline />
			</div>

			<div className="hv3-stage" ref={stage}>
				<div className="hv3-shelf"><ShelfScene onActivity={recordActivity} listening={listening} /></div>
				<ShelfTicketBoard ref={board} stage={stage} onCallChange={setListening} />
			</div>

			<div className="hv3-footer">
				<a className="hv3-cta" href="/map">
					Get Started
				</a>
			</div>
		</section>
	)
}
