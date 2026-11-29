import { useEffect, useImperativeHandle, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import type { Point2 } from './iso-math'
import type { ShelfActivity } from './shelf-scene'

type Priority = 'Urgent' | 'Standard' | 'Low'
type Flight = { ticket: ShelfActivity; from: Point2; to: Point2 }
type TicketStatus = 'Working' | 'With staff' | 'Resolved'
type PostedTicket = { activity: ShelfActivity; priority: Priority; status: TicketStatus }
const notePositions = [0, 1, 2, 3]

function updateStatus(tickets: (PostedTicket | undefined)[], id: number, status: TicketStatus) {
	return tickets.map(ticket => ticket?.activity.id === id ? { ...ticket, status } : ticket)
}

function Ticket({ ticket }: { ticket: ShelfActivity }) {
	return <div className="hv3-ticket-copy"><strong>{ticket.title}</strong><span>{ticket.home}</span></div>
}

function PersonAvatar({ guest = false }: { guest?: boolean }) {
	return <span className={guest ? "hv3-staff-avatar is-guest" : "hv3-staff-avatar"} aria-hidden="true">
		<span className="hv3-staff-headset"><i /></span>
		<span className="hv3-staff-shoulders" />
	</span>
}

export type ShelfTicketBoardHandle = { record: (outcome: ShelfActivity) => void }

export function ShelfTicketBoard({ ref, stage, onCallChange }: {
	ref: RefObject<ShelfTicketBoardHandle | null>
	stage: RefObject<HTMLDivElement | null>
	onCallChange: (listening: boolean) => void
}) {
	const reduced = useReducedMotion()
	const slots = useRef<(HTMLDivElement | null)[]>([])
	const nextPosition = useRef(0)
	const [tickets, setTickets] = useState<(PostedTicket | undefined)[]>([])
	const [flight, setFlight] = useState<Flight | null>(null)
	const [call, setCall] = useState<ShelfActivity | null>(null)

	useImperativeHandle(ref, () => ({ record(outcome) {
		if (outcome.phase === 'finished') {
			setTickets(current => updateStatus(current, outcome.id, outcome.escalated ? 'With staff' : 'Resolved'))
			if (outcome.escalated) {
				setCall(outcome)
				onCallChange(true)
			}
			return
		}
		const first = nextPosition.current === 0
		const draw = Math.random()
		if (!first && !outcome.escalated && draw >= 0.45) return
		const priority = outcome.escalated ? 'Urgent' : draw < 0.15 ? 'Low' : 'Standard'
		const position = nextPosition.current++ % notePositions.length
		setTickets(current => {
			const next = [...current]
			next[position] = { activity: outcome, priority, status: 'Working' }
			return next
		})
		const bounds = stage.current?.getBoundingClientRect()
		const slot = slots.current[position]?.getBoundingClientRect()
		if (reduced || !bounds || !slot) return
		setFlight({
			ticket: outcome,
			from: { x: outcome.origin.x - bounds.left, y: outcome.origin.y - bounds.top },
			to: { x: slot.left + slot.width / 2 - bounds.left, y: slot.top + slot.height / 2 - bounds.top },
		})
	} }), [onCallChange, reduced, stage])

	useEffect(() => {
		if (!call) return
		const timer = window.setTimeout(() => {
			setTickets(current => updateStatus(current, call.id, 'Resolved'))
			setCall(null)
			onCallChange(false)
		}, 4400)
		return () => window.clearTimeout(timer)
	}, [call, onCallChange])

	const bendX = flight ? (flight.from.x + flight.to.x) / 2 : 0
	const bendY = flight ? Math.min(flight.from.y, flight.to.y) - 30 : 0

	return <>
		<div className="hv3-workflow">
			<section className="hv3-ticket-board" aria-labelledby="hv3-board-title">
				<header><h2 id="hv3-board-title">Ticket board</h2><span>Demo</span></header>
				<div className="hv3-note-field">
					{notePositions.map(position => {
						const ticket = tickets[position]
						return <div className="hv3-ticket-slot" key={position} ref={node => { slots.current[position] = node }}>
								<AnimatePresence initial={false}>
									{ticket && flight?.ticket.id !== ticket.activity.id && <motion.div className="hv3-ticket hv3-ticket-pinned"
										key={ticket.activity.id} data-priority={ticket.priority}
										initial={reduced ? false : { scale: 0.94, rotate: -3 }}
										animate={{ scale: [0.94, 1.04, 1], rotate: [-3, 0, [-5, 4, 3, -4][position]] }}
										exit={{ opacity: 0, scale: 0.96 }}
										transition={{ duration: reduced ? 0 : 0.3 }}>
										<Ticket ticket={ticket.activity} />
										<div className="hv3-ticket-meta" aria-live="polite">
											<span className="hv3-ticket-priority">{ticket.priority}</span>
											<AnimatePresence initial={false} mode="popLayout">
												<motion.span key={ticket.status} className="hv3-ticket-status" data-status={ticket.status}
													initial={reduced ? false : { opacity: 0, y: 4 }}
													animate={{ opacity: 1, y: 0 }}
													exit={{ opacity: 0 }}
													transition={{ duration: reduced ? 0 : 0.24 }}>{ticket.status}</motion.span>
											</AnimatePresence>
										</div>
									</motion.div>}
								</AnimatePresence>
						</div>
					})}
				</div>
			</section>

			<div className="hv3-call-area" aria-live="polite">
				{call && <motion.div className="hv3-call-participants" key={call.id} role="group"
					aria-label={`Staff on the call: ${call.title}, ${call.home}`}
					initial={reduced ? false : { opacity: 0 }}
					animate={{ opacity: 1 }}
					transition={{ duration: reduced ? 0 : 0.3 }}>
					<svg className="hv3-call-route" viewBox="0 0 300 48" preserveAspectRatio="none" aria-hidden="true">
						<path d="M 31 14 Q 99 13 150 24 T 270 34 M 270 14 Q 201 13 150 24 T 31 34" />
						<path className="hv3-call-arrow" d="M 38 29 L 31 34 L 40 38 M 262 29 L 270 34 L 261 38" />
					</svg>
					<div><PersonAvatar guest /><span>Guest</span></div>
					<div><span className="hv3-call-bot" aria-hidden="true" /><span>Listening</span></div>
					<div><PersonAvatar /><span>Staff</span></div>
				</motion.div>}
			</div>
		</div>

		{flight && <div className="hv3-flight-layer" aria-hidden="true">
			<motion.svg className="hv3-flight-path" initial={{ opacity: 0 }} animate={{ opacity: [0, 0.7, 0.7, 0] }}
				transition={{ duration: 1.05 }}>
				<path d={`M ${flight.from.x} ${flight.from.y} Q ${bendX} ${bendY - 50} ${flight.to.x} ${flight.to.y}`} />
			</motion.svg>
			<motion.div key={flight.ticket.id} className="hv3-ticket hv3-ticket-flying"
				initial={{ x: flight.from.x, y: flight.from.y, opacity: 0, scale: 0.58, rotate: -8 }}
				animate={{
					x: [flight.from.x, bendX, flight.to.x],
					y: [flight.from.y, (flight.from.y + flight.to.y) / 4 + (bendY - 50) / 2, flight.to.y],
					opacity: [0, 1, 1], scale: [0.58, 0.93, 1], rotate: [-8, -4, 0],
				}}
				transition={{ duration: 1.05, ease: 'easeInOut', times: [0, 0.5, 1] }}
				onAnimationComplete={() => {
					setFlight(current => current?.ticket.id === flight.ticket.id ? null : current)
				}}>
				<Ticket ticket={flight.ticket} />
			</motion.div>
		</div>}
	</>
}
