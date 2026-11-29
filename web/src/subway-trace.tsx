import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { ChannelIcon } from './icons'
import { shortChannelLabel, toneLabel } from './situation-timeline-data'
import type { AnnotatedPlotEvent } from './situation-timeline-data'

const fullDateFmt = new Intl.DateTimeFormat('en-GB', {
	timeZone: 'Europe/Berlin',
	weekday: 'short',
	day: 'numeric',
	month: 'short',
	hour: '2-digit',
	minute: '2-digit',
	hourCycle: 'h23',
})

const shortDateFmt = new Intl.DateTimeFormat('en-GB', {
	timeZone: 'Europe/Berlin',
	day: 'numeric',
	month: 'short',
})

const SOOTHING_EASE = [0.16, 1, 0.3, 1] as const
const SOFT_SPRING = { type: 'spring' as const, stiffness: 185, damping: 24, mass: 0.96 }

function resolveSpeaker(ev: AnnotatedPlotEvent): { isStaff: boolean; name: string; role: string } {
	const t = ev.title.toLowerCase()
	const isStaff = t.includes('support reply') || t.includes('outbound') || t.includes('arbio')
	if (!isStaff) {
		return { isStaff: false, name: 'Guest', role: ev.resolvedSourceLabel }
	}
	const namedFromArbio = ev.detail.match(/this is\s+([A-ZÄÖÜ][a-zäöüß]+)\s+from\s+Arbio/i)
	if (namedFromArbio) {
		return { isStaff: true, name: namedFromArbio[1], role: 'Arbio Staff' }
	}
	const namedHere = ev.detail.match(/,\s*([A-ZÄÖÜ][a-zäöüß]+)\s+here\b/i)
	if (namedHere) {
		return { isStaff: true, name: namedHere[1], role: 'Arbio Staff' }
	}
	if (/thank you for booking|check-in from|passed this on to my colleagues/i.test(ev.detail)) {
		return { isStaff: true, name: 'Arbio', role: 'Auto Support' }
	}
	return { isStaff: true, name: 'Arbio', role: 'Support Agent' }
}

function parseEmailDetail(ev: AnnotatedPlotEvent): {
	subject: string
	from: string
	body: string
	unread: boolean
} {
	const unread = /^UNREAD\b/i.test(ev.title)
	const subject = ev.title.replace(/^UNREAD\s+/i, '').replace(/^Gmail:\s*/i, '').trim()
	const fromMatch = ev.detail.match(/^From:\s*([^\n]+)\n*/i)
	const from = fromMatch ? fromMatch[1].trim() : ev.resolvedSourceLabel
	const body = fromMatch ? ev.detail.slice(fromMatch[0].length).trim() : ev.detail.trim()
	return { subject, from, body, unread }
}

function HorizontalBrushDivider({ filterId }: { filterId: string }) {
	return (
		<motion.div
			className="sit-hdivider"
			aria-hidden="true"
			initial={{ scaleX: 0, opacity: 0 }}
			animate={{ scaleX: 1, opacity: 1 }}
			exit={{ scaleX: 0, opacity: 0 }}
			transition={{ duration: 0.56, ease: SOOTHING_EASE }}
			style={{ transformOrigin: 'left center' }}
		>
			<svg
				className="sit-hdivider-svg"
				viewBox="0 0 1000 14"
				preserveAspectRatio="none"
			>
				<defs>
					<filter id={filterId} x="-2%" y="-40%" width="104%" height="180%">
						<feTurbulence
							type="fractalNoise"
							baseFrequency="0.024 0.18"
							numOctaves={2}
							seed={19}
							result="noise"
						/>
						<feDisplacementMap
							in="SourceGraphic"
							in2="noise"
							scale={1.3}
							xChannelSelector="R"
							yChannelSelector="G"
						/>
					</filter>
				</defs>
				<g filter={`url(#${filterId})`}>
					<path
						className="sit-hdivider-stroke"
						d="M 6 7.2 C 190 5.6, 460 8.8, 740 6.6 C 860 5.9, 950 7.4, 994 7.0 C 950 8.1, 860 8.4, 740 8.2 C 460 9.6, 190 7.8, 6 7.2 Z"
					/>
				</g>
			</svg>
		</motion.div>
	)
}

function ChatDetailView({
	selected,
	threadEvents,
	onSelectEvent,
}: {
	selected: AnnotatedPlotEvent
	threadEvents: AnnotatedPlotEvent[]
	onSelectEvent: (eventId: string) => void
}) {
	const activeRef = useRef<HTMLButtonElement>(null)
	const chatMessages = useMemo(
		() => threadEvents.filter(ev => ev.resolvedChannel === 'chat'),
		[threadEvents],
	)

	useEffect(() => {
		activeRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
	}, [selected.id])

	return (
		<motion.div
			className="sit-chat-view"
			role="log"
			aria-label="Conversation trace"
			initial={{ opacity: 0, y: 8 }}
			animate={{ opacity: 1, y: 0 }}
			exit={{ opacity: 0, y: -6 }}
			transition={{ duration: 0.3, ease: SOOTHING_EASE }}
		>
			{chatMessages.map((msg, idx) => {
				const speaker = resolveSpeaker(msg)
				const active = msg.id === selected.id
				return (
					<motion.button
						key={msg.id}
						ref={active ? activeRef : undefined}
						type="button"
						className={`sit-chat-bubble ${speaker.isStaff ? 'is-staff' : 'is-client'}${active ? ' is-active' : ''}`}
						data-tone={msg.tone}
						initial={{ opacity: 0, y: 8, scale: 0.98 }}
						animate={{ opacity: active ? 1 : 0.88, y: 0, scale: 1 }}
						transition={{ duration: 0.32, delay: Math.min(idx * 0.035, 0.2), ease: SOOTHING_EASE }}
						whileHover={{ scale: 1.005 }}
						onClick={() => onSelectEvent(msg.id)}
					>
						<div className="sit-chat-meta">
							<span className="sit-chat-who">{speaker.name}</span>
							<span className="sit-chat-role">{speaker.role}</span>
							<span className="sit-chat-stamp">{msg.timeLabel}</span>
						</div>
						<p className="sit-chat-body">{msg.detail}</p>
					</motion.button>
				)
			})}
		</motion.div>
	)
}

export function SubwayTracePanel({
	events,
	selectedEventId,
	threadColor,
	threadLocator,
	onSelectEvent,
	onClose,
}: {
	events: AnnotatedPlotEvent[]
	selectedEventId: string
	threadColor: string
	threadLocator: string
	onSelectEvent: (eventId: string) => void
	onClose: () => void
}) {
	const [popupOpen, setPopupOpen] = useState(false)
	const activeStopRef = useRef<HTMLButtonElement>(null)
	const popupScrollRef = useRef<HTMLDivElement>(null)
	const rawId = useId()
	const cleanId = rawId.replace(/[^a-zA-Z0-9_-]/g, '')
	const dividerFilterId = `hdiv-${cleanId}`

	const selectedIndex = Math.max(0, events.findIndex(ev => ev.id === selectedEventId))
	const selected = events[selectedIndex] ?? events[events.length - 1]

	useEffect(() => {
		activeStopRef.current?.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' })
		if (popupOpen && selected && selected.resolvedChannel !== 'chat' && popupScrollRef.current) {
			popupScrollRef.current.scrollTop = 0
		}
	}, [selectedEventId, selected, popupOpen])

	useEffect(() => {
		const onKeyDown = (e: KeyboardEvent) => {
			if (e.key === 'Escape') {
				e.preventDefault()
				if (popupOpen) {
					setPopupOpen(false)
				} else {
					onClose()
				}
			} else if (e.key === 'ArrowLeft' && selectedIndex > 0) {
				e.preventDefault()
				onSelectEvent(events[selectedIndex - 1].id)
			} else if (e.key === 'ArrowRight' && selectedIndex < events.length - 1) {
				e.preventDefault()
				onSelectEvent(events[selectedIndex + 1].id)
			}
		}
		window.addEventListener('keydown', onKeyDown)
		return () => window.removeEventListener('keydown', onKeyDown)
	}, [events, selectedIndex, popupOpen, onSelectEvent, onClose])

	if (!selected) return null

	const handleNodeClick = (eventId: string) => {
		onSelectEvent(eventId)
		setPopupOpen(true)
	}

	const email = selected.resolvedChannel === 'gmail' ? parseEmailDetail(selected) : null
	const ticketHeading = email
		? email.subject
		: selected.resolvedChannel === 'chat'
			? threadLocator
			: selected.title

	const detailKey = selected.resolvedChannel === 'chat'
		? `chat:${threadLocator}`
		: `item:${selected.id}`

	return (
		<>
			<motion.section
				className="sit-subway-open"
				aria-label={`Trace for ${threadLocator}`}
				initial={{ opacity: 0, maxHeight: 0, y: 18 }}
				animate={{ opacity: 1, maxHeight: 225, y: 0 }}
				exit={{ opacity: 0, maxHeight: 0, y: 12 }}
				transition={{ duration: 0.48, ease: SOOTHING_EASE }}
			>
				<HorizontalBrushDivider filterId={dividerFilterId} />

				<motion.div
					className="sit-subway-bar"
					initial={{ opacity: 0, y: 6 }}
					animate={{ opacity: 1, y: 0 }}
					transition={{ duration: 0.4, delay: 0.08, ease: SOOTHING_EASE }}
				>
					<div className="sit-subway-bar-left">
						<span className="sit-subway-wire-swatch" style={{ backgroundColor: threadColor }} aria-hidden="true" />
						<span className="sit-subway-locator">{threadLocator}</span>
						<span className="sit-status-pill" data-tone={selected.tone}>
							{toneLabel(selected.tone)}
						</span>
					</div>
					<button
						type="button"
						className="sit-subway-close"
						onClick={onClose}
						aria-label="Close subway timeline"
					>
						×
					</button>
				</motion.div>

				<div className="sit-subway-rail-scroll">
					<div className="sit-subway-rail-inner">
						{events.length > 1 ? (
							<motion.div
								className="sit-subway-track-bed"
								aria-hidden="true"
								initial={{ scaleX: 0, opacity: 0 }}
								animate={{ scaleX: 1, opacity: 1 }}
								transition={{ duration: 0.62, delay: 0.12, ease: SOOTHING_EASE }}
								style={{
									transformOrigin: 'left center',
									background: `linear-gradient(90deg, transparent 0%, ${threadColor}22 4%, ${threadColor}36 50%, ${threadColor}22 96%, transparent 100%)`,
								}}
							>
								<span
									className="sit-subway-track-core"
									style={{ backgroundColor: threadColor }}
								/>
							</motion.div>
						) : null}

						<ol className="sit-subway-chain">
							{events.map((ev, idx) => {
								const dateStr = shortDateFmt.format(new Date(ev.timestamp))
								const prevDateStr = idx > 0 ? shortDateFmt.format(new Date(events[idx - 1].timestamp)) : ''
								const showDate = dateStr !== prevDateStr
								const active = ev.id === selected.id
								return (
									<motion.li
										key={ev.id}
										className="sit-subway-stop"
										initial={{ opacity: 0, y: 12, scale: 0.78 }}
										animate={{ opacity: 1, y: 0, scale: 1 }}
										transition={{ ...SOFT_SPRING, delay: 0.12 + idx * 0.05 }}
									>
										<span className={`sit-subway-date${showDate ? ' is-visible' : ''}`}>
											{showDate ? dateStr : ''}
										</span>

										<div className="sit-subway-track-row">
											<motion.button
												ref={active ? activeStopRef : undefined}
												type="button"
												className={`sit-subway-node${active ? ' is-selected' : ''}`}
												data-tone={ev.tone}
												data-channel={ev.resolvedChannel}
												aria-current={active ? 'step' : undefined}
												aria-label={`${ev.snap}, ${toneLabel(ev.tone)}, ${ev.timeLabel}`}
												whileHover={{ scale: 1.09, y: -2 }}
												whileTap={{ scale: 0.94 }}
												transition={SOFT_SPRING}
												onClick={() => handleNodeClick(ev.id)}
											>
												{active ? (
													<motion.span
														layoutId="sit-subway-active-halo"
														className="sit-subway-active-halo"
														data-tone={ev.tone}
														transition={SOFT_SPRING}
														aria-hidden="true"
													/>
												) : null}
												<ChannelIcon
													channel={ev.resolvedChannel}
													sourceLabel={ev.resolvedSourceLabel}
													size={33}
												/>
											</motion.button>
										</div>

										<button
											type="button"
											className={`sit-subway-caption${active ? ' is-selected' : ''}`}
											onClick={() => handleNodeClick(ev.id)}
										>
											<span className="sit-subway-snap">{ev.snap}</span>
											<span className="sit-subway-time" data-tone={ev.tone}>{ev.timeLabel}</span>
										</button>
									</motion.li>
								)
							})}
						</ol>
					</div>
				</div>
			</motion.section>

			<AnimatePresence>
				{popupOpen ? (
					<motion.div
						className="sit-popup-backdrop"
						role="dialog"
						aria-modal="true"
						aria-label={`${ticketHeading} ticket`}
						initial={{ opacity: 0 }}
						animate={{ opacity: 1 }}
						exit={{ opacity: 0 }}
						transition={{ duration: 0.26, ease: SOOTHING_EASE }}
						onClick={() => setPopupOpen(false)}
					>
						<motion.div
							className="sit-popup-card sit-ticket-card"
							initial={{ opacity: 0, scale: 0.95, y: 14 }}
							animate={{ opacity: 1, scale: 1, y: 0 }}
							exit={{ opacity: 0, scale: 0.96, y: 10 }}
							transition={{ duration: 0.34, ease: SOOTHING_EASE }}
							onClick={e => e.stopPropagation()}
						>
							<div className="sit-popup-head">
								<div className="sit-popup-head-left">
									<span className="sit-popup-channel-orb" data-tone={selected.tone} aria-hidden="true">
										<ChannelIcon
											channel={selected.resolvedChannel}
											sourceLabel={selected.resolvedSourceLabel}
											size={24}
										/>
									</span>
									<h3 className="sit-ticket-title">{ticketHeading}</h3>
									<span className="sit-status-pill" data-tone={selected.tone}>
										{toneLabel(selected.tone)}
									</span>
									{email?.unread ? <span className="sit-status-pill" data-tone="critical">Unread</span> : null}
								</div>

								<div className="sit-popup-controls">
									{events.length > 1 ? (
										<>
											<button
												type="button"
												className="sit-popup-nav"
												disabled={selectedIndex <= 0}
												onClick={() => onSelectEvent(events[selectedIndex - 1].id)}
												aria-label="Previous step"
											>
												‹
											</button>
											<span className="sit-popup-step">{selectedIndex + 1}/{events.length}</span>
											<button
												type="button"
												className="sit-popup-nav"
												disabled={selectedIndex >= events.length - 1}
												onClick={() => onSelectEvent(events[selectedIndex + 1].id)}
												aria-label="Next step"
											>
												›
											</button>
										</>
									) : null}
									<button
										type="button"
										className="sit-subway-close"
										onClick={() => setPopupOpen(false)}
										aria-label="Close ticket popup"
									>
										×
									</button>
								</div>
							</div>

							<div className="sit-ticket-meta-bar">
								<div className="sit-ticket-meta-item">
									<span className="sit-ticket-meta-label">Location</span>
									<span className="sit-ticket-meta-value">{selected.locator}</span>
								</div>
								<div className="sit-ticket-meta-item">
									<span className="sit-ticket-meta-label">Source</span>
									<span className="sit-ticket-meta-value">{email ? email.from : shortChannelLabel(selected.resolvedChannel)}</span>
								</div>
								<div className="sit-ticket-meta-item">
									<span className="sit-ticket-meta-label">Logged</span>
									<span className="sit-ticket-meta-value">{fullDateFmt.format(new Date(selected.timestamp))}</span>
								</div>
							</div>

							<div ref={popupScrollRef} className="sit-popup-body">
								<AnimatePresence mode="wait">
									{selected.resolvedChannel === 'chat' ? (
										<ChatDetailView
											key={detailKey}
											selected={selected}
											threadEvents={events}
											onSelectEvent={onSelectEvent}
										/>
									) : email ? (
										<motion.pre
											key={detailKey}
											className="sit-email-body"
											initial={{ opacity: 0, y: 6 }}
											animate={{ opacity: 1, y: 0 }}
											exit={{ opacity: 0, y: -4 }}
											transition={{ duration: 0.26, ease: SOOTHING_EASE }}
										>
											{email.body}
										</motion.pre>
									) : (
										<motion.p
											key={detailKey}
											className="sit-record-body"
											initial={{ opacity: 0, y: 6 }}
											animate={{ opacity: 1, y: 0 }}
											exit={{ opacity: 0, y: -4 }}
											transition={{ duration: 0.26, ease: SOOTHING_EASE }}
										>
											{selected.detail}
										</motion.p>
									)}
								</AnimatePresence>
							</div>
						</motion.div>
					</motion.div>
				) : null}
			</AnimatePresence>
		</>
	)
}
