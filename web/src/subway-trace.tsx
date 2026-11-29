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
const SOFT_SPRING = { type: 'spring' as const, stiffness: 175, damping: 23, mass: 1.0 }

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
			transition={{ duration: 0.6, ease: SOOTHING_EASE }}
			style={{ transformOrigin: 'left center' }}
		>
			<svg
				className="sit-hdivider-svg"
				viewBox="0 0 1000 16"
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
							scale={1.6}
							xChannelSelector="R"
							yChannelSelector="G"
						/>
					</filter>
				</defs>
				<g filter={`url(#${filterId})`}>
					<path
						className="sit-hdivider-stroke"
						d="M 6 8.2 C 190 6.2, 460 10.2, 740 7.4 C 860 6.5, 950 8.6, 994 8.0 C 950 9.4, 860 9.8, 740 9.6 C 460 11.2, 190 8.8, 6 8.2 Z"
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
			initial={{ opacity: 0, y: 10 }}
			animate={{ opacity: 1, y: 0 }}
			exit={{ opacity: 0, y: -6 }}
			transition={{ duration: 0.34, ease: SOOTHING_EASE }}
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
						initial={{ opacity: 0, y: 10, scale: 0.97 }}
						animate={{ opacity: active ? 1 : 0.8, y: 0, scale: 1 }}
						transition={{ duration: 0.38, delay: Math.min(idx * 0.04, 0.22), ease: SOOTHING_EASE }}
						whileHover={{ scale: 1.008 }}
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

function EmailDetailView({ event }: { event: AnnotatedPlotEvent }) {
	const email = parseEmailDetail(event)
	return (
		<motion.div
			className="sit-popup-email"
			initial={{ opacity: 0, y: 10 }}
			animate={{ opacity: 1, y: 0 }}
			exit={{ opacity: 0, y: -6 }}
			transition={{ duration: 0.34, ease: SOOTHING_EASE }}
		>
			<div className="sit-email-top">
				<span className="sit-detail-big-icon" aria-hidden="true">
					<ChannelIcon channel="gmail" size={28} />
				</span>
				<div className="sit-email-head-text">
					<div className="sit-email-subject-row">
						<span className="sit-email-subject">{email.subject}</span>
						{email.unread ? <span className="sit-email-unread">UNREAD</span> : null}
					</div>
					<div className="sit-email-submeta">
						<span>{email.from}</span>
						<span>·</span>
						<span>{fullDateFmt.format(new Date(event.timestamp))}</span>
					</div>
				</div>
			</div>
			<pre className="sit-email-body">{email.body}</pre>
		</motion.div>
	)
}

function StructuredDetailView({ event }: { event: AnnotatedPlotEvent }) {
	return (
		<motion.div
			className="sit-popup-record"
			initial={{ opacity: 0, y: 10 }}
			animate={{ opacity: 1, y: 0 }}
			exit={{ opacity: 0, y: -6 }}
			transition={{ duration: 0.34, ease: SOOTHING_EASE }}
		>
			<div className="sit-record-top">
				<span className="sit-detail-big-icon" aria-hidden="true">
					<ChannelIcon channel={event.resolvedChannel} size={24} />
				</span>
				<div className="sit-record-head-text">
					<h3 className="sit-record-title">{event.title}</h3>
					<div className="sit-email-submeta">
						<span>{shortChannelLabel(event.resolvedChannel)}</span>
						<span>·</span>
						<span>{event.locator}</span>
					</div>
				</div>
			</div>
			<p className="sit-record-body">{event.detail}</p>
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
	const railFilterId = `rail-${cleanId}`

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

	const detailKey = selected.resolvedChannel === 'chat'
		? `chat:${threadLocator}`
		: `item:${selected.id}`

	return (
		<>
			<motion.section
				className="sit-subway-open"
				aria-label={`Trace for ${threadLocator}`}
				initial={{ opacity: 0, maxHeight: 0, y: 18 }}
				animate={{ opacity: 1, maxHeight: 195, y: 0 }}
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
							<motion.svg
								className="sit-subway-brush-rail"
								viewBox="0 0 1000 14"
								preserveAspectRatio="none"
								aria-hidden="true"
								initial={{ scaleX: 0, opacity: 0 }}
								animate={{ scaleX: 1, opacity: 1 }}
								transition={{ duration: 0.65, delay: 0.14, ease: SOOTHING_EASE }}
								style={{ transformOrigin: 'left center' }}
							>
								<defs>
									<filter id={railFilterId} x="-2%" y="-40%" width="104%" height="180%">
										<feTurbulence
											type="fractalNoise"
											baseFrequency="0.03 0.22"
											numOctaves={2}
											seed={11}
											result="noise"
										/>
										<feDisplacementMap
											in="SourceGraphic"
											in2="noise"
											scale={1.4}
											xChannelSelector="R"
											yChannelSelector="G"
										/>
									</filter>
								</defs>
								<g filter={`url(#${railFilterId})`}>
									<path
										d="M 46 7.2 C 260 5.3, 520 9.1, 780 6.5 C 875 5.8, 930 7.6, 954 7.0 C 930 8.4, 875 8.7, 780 8.4 C 520 10.3, 260 7.8, 46 7.2 Z"
										fill={threadColor}
										fillOpacity="0.88"
									/>
								</g>
							</motion.svg>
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
										initial={{ opacity: 0, y: 12, scale: 0.76 }}
										animate={{ opacity: 1, y: 0, scale: 1 }}
										transition={{ ...SOFT_SPRING, delay: 0.14 + idx * 0.055 }}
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
												whileHover={{ scale: 1.1, y: -2 }}
												whileTap={{ scale: 0.94 }}
												transition={SOFT_SPRING}
												onClick={() => handleNodeClick(ev.id)}
											>
												<ChannelIcon channel={ev.resolvedChannel} size={23} />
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
						aria-label={`${selected.snap} details`}
						initial={{ opacity: 0 }}
						animate={{ opacity: 1 }}
						exit={{ opacity: 0 }}
						transition={{ duration: 0.28, ease: SOOTHING_EASE }}
						onClick={() => setPopupOpen(false)}
					>
						<motion.div
							className="sit-popup-card"
							initial={{ opacity: 0, scale: 0.93, y: 18 }}
							animate={{ opacity: 1, scale: 1, y: 0 }}
							exit={{ opacity: 0, scale: 0.95, y: 12 }}
							transition={{ duration: 0.36, ease: SOOTHING_EASE }}
							onClick={e => e.stopPropagation()}
						>
							<div className="sit-popup-head">
								<div className="sit-popup-head-left">
									<span className="sit-popup-loc">{selected.locator}</span>
									<span className="sit-status-pill" data-tone={selected.tone}>
										{toneLabel(selected.tone)}
									</span>
									<span className="sit-popup-when">
										{fullDateFmt.format(new Date(selected.timestamp))}
									</span>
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
										aria-label="Close detail popup"
									>
										×
									</button>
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
									) : selected.resolvedChannel === 'gmail' ? (
										<EmailDetailView key={detailKey} event={selected} />
									) : (
										<StructuredDetailView key={detailKey} event={selected} />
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
