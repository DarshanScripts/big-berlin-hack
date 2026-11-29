import { useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { ChannelIcon } from './icons'
import { shortChannelLabel, toneLabel } from './situation-timeline-data'
import type {
	AnnotatedPlotEvent,
	PlotTone,
	ThreadTopic,
	TimelinePlotPoint,
} from './situation-timeline-data'

type ToneRing = {
	border: string
	halo: string
	tint: string
}

const TONE_RING: Record<PlotTone, ToneRing> = {
	'completed-older': {
		border: '#93a3ba',
		halo: 'rgba(147, 163, 186, 0.24)',
		tint: '#f6f8fb',
	},
	'completed-latest': {
		border: '#459678',
		halo: 'rgba(69, 150, 120, 0.26)',
		tint: '#f2faf6',
	},
	assigned: {
		border: '#c8943c',
		halo: 'rgba(200, 148, 60, 0.26)',
		tint: '#fdf9ef',
	},
	critical: {
		border: '#cc635b',
		halo: 'rgba(204, 99, 91, 0.28)',
		tint: '#fdf4f3',
	},
}

const SPRING_SOOTHING = { type: 'spring' as const, stiffness: 210, damping: 25, mass: 0.92 }
const SPRING_ENTRANCE = { type: 'spring' as const, stiffness: 175, damping: 23, mass: 0.96 }
const SPRING_UNSTACK = { type: 'spring' as const, stiffness: 195, damping: 24, mass: 0.9 }
const EASE_CALM = [0.16, 1, 0.3, 1] as const

function CircularIconOrb({
	tone,
	channel,
	sourceLabel,
	compact = false,
	selected = false,
}: {
	tone: PlotTone
	channel: TimelinePlotPoint['primaryChannel']
	sourceLabel?: string
	compact?: boolean
	selected?: boolean
}) {
	const ring = TONE_RING[tone]
	const iconSize = compact ? 27 : 36
	return (
		<span
			className={`sit-circle-orb${compact ? ' is-compact' : ''}${selected ? ' is-selected' : ''}`}
			style={{
				borderColor: ring.border,
				boxShadow: selected
					? `0 0 0 4px ${ring.halo}, 0 10px 24px rgba(17, 28, 46, 0.12)`
					: `0 6px 18px rgba(17, 28, 46, 0.08)`,
			}}
			aria-hidden="true"
		>
			<ChannelIcon channel={channel} sourceLabel={sourceLabel} size={iconSize} />
		</span>
	)
}

function StackedCircularOrbs({
	point,
	open,
	selected,
}: {
	point: TimelinePlotPoint
	open: boolean
	selected: boolean
}) {
	const backEvents = point.events.slice(0, Math.min(2, point.events.length - 1)).reverse()
	return (
		<span className="sit-circle-stack" aria-hidden="true">
			{backEvents.map((ev, idx) => {
				const depth = backEvents.length - idx
				const ring = TONE_RING[ev.tone]
				return (
					<motion.span
						key={ev.id}
						className="sit-circle-stack-echo"
						style={{ borderColor: ring.border, backgroundColor: '#f3f5f9' }}
						initial={false}
						animate={
							open
								? { x: depth * 9, y: -depth * 7, scale: 0.94 }
								: { x: depth * 5.5, y: -depth * 4.5, scale: 0.92 }
						}
						transition={SPRING_SOOTHING}
					/>
				)
			})}
			<CircularIconOrb
				tone={point.dominantTone}
				channel={point.primaryChannel}
				sourceLabel={point.primarySourceLabel}
				selected={selected}
			/>
		</span>
	)
}

function UnstackedColumn({
	events,
	growUp,
	alignLeft,
	onSelectEvent,
}: {
	events: AnnotatedPlotEvent[]
	growUp: boolean
	alignLeft: boolean
	onSelectEvent: (ev: AnnotatedPlotEvent) => void
}) {
	const [focusedId, setFocusedId] = useState<string | null>(null)
	const ordered = [...events].reverse()

	return (
		<motion.div
			className={`sit-unstack-tower${growUp ? ' is-up' : ' is-down'}${alignLeft ? ' is-left' : ' is-right'}`}
			role="list"
			aria-label="Unstacked events"
			initial={{ opacity: 0 }}
			animate={{ opacity: 1 }}
			exit={{ opacity: 0 }}
			transition={{ duration: 0.22, ease: EASE_CALM }}
		>
			<span className="sit-unstack-spine" aria-hidden="true" />
			{ordered.map((ev, idx) => {
				const isActive = focusedId === ev.id
				const orderOffset = growUp ? ordered.length - 1 - idx : idx
				return (
					<motion.button
						key={ev.id}
						type="button"
						role="listitem"
						className={`sit-unstack-row${isActive ? ' is-focused' : ''}`}
						initial={{
							opacity: 0,
							y: growUp ? (orderOffset + 1) * 20 : -(orderOffset + 1) * 20,
							scale: 0.88,
						}}
						animate={{ opacity: 1, y: 0, scale: 1 }}
						exit={{
							opacity: 0,
							y: growUp ? 14 : -14,
							scale: 0.92,
						}}
						transition={{ ...SPRING_UNSTACK, delay: orderOffset * 0.04 }}
						onMouseEnter={() => setFocusedId(ev.id)}
						onMouseLeave={() => setFocusedId(null)}
						onClick={() => onSelectEvent(ev)}
					>
						<span className="sit-unstack-file">
							<CircularIconOrb
								tone={ev.tone}
								channel={ev.resolvedChannel}
								sourceLabel={ev.resolvedSourceLabel}
								compact
								selected={isActive}
							/>
						</span>

						<div className="sit-unstack-meta" data-tone={ev.tone}>
							<div className="sit-unstack-top">
								<span className="sit-unstack-title">{ev.snap}</span>
								<span className="sit-status-pill" data-tone={ev.tone}>{toneLabel(ev.tone)}</span>
								<span className="sit-unstack-time">{ev.timeLabel}</span>
							</div>
							<p className="sit-unstack-summary">{ev.summary}</p>
						</div>
					</motion.button>
				)
			})}
		</motion.div>
	)
}

export function FolderNode({
	point,
	x,
	y,
	index,
	dimmed,
	selected,
	neighborTranslucent,
	onHoverNode,
	onSelectEvent,
}: {
	point: TimelinePlotPoint
	x: number
	y: number
	index: number
	dimmed: boolean
	selected: boolean
	neighborTranslucent: boolean
	onHoverNode: (payload: { pointId: string; threadId: ThreadTopic; isStack: boolean } | null) => void
	onSelectEvent: (ev: AnnotatedPlotEvent) => void
}) {
	const [open, setOpen] = useState(false)
	const isStack = point.events.length > 1
	const flipBelow = point.yRatio < 0.24
	const growUp = point.yRatio >= 0.42
	const alignLeft = point.xRatio > 0.52
	const alignX = point.xRatio < 0.16 ? '-12%' : point.xRatio > 0.84 ? '-88%' : '-50%'
	const primaryEvent = point.events[point.events.length - 1]
	const label = `${point.locator}: ${point.primarySnap} · ${shortChannelLabel(point.primaryChannel)} · ${toneLabel(point.dominantTone)} · ${point.dateLabel} ${point.timeLabel}${isStack ? ` · ${point.events.length} events` : ''}`

	const activate = () => {
		setOpen(true)
		onHoverNode({ pointId: point.id, threadId: point.threadId, isStack })
	}

	const deactivate = () => {
		setOpen(false)
		onHoverNode(null)
	}

	const handlePick = (ev: AnnotatedPlotEvent) => {
		setOpen(false)
		onHoverNode(null)
		onSelectEvent(ev)
	}

	const anchorClass = [
		'sit-folder-anchor',
		neighborTranslucent ? 'is-neighbor-translucent' : dimmed ? 'is-dimmed' : '',
		open && isStack ? 'is-unstacked' : '',
		selected ? 'is-selected-anchor' : '',
	]
		.filter(Boolean)
		.join(' ')

	return (
		<div
			className={anchorClass}
			style={{ left: `${x.toFixed(1)}px`, top: `${y.toFixed(1)}px` }}
			onMouseEnter={activate}
			onMouseLeave={deactivate}
		>
			<AnimatePresence>
				{open && !isStack ? (
					<motion.div
						className={`sit-quickview${flipBelow ? ' is-below' : ''}`}
						data-tone={point.dominantTone}
						role="tooltip"
						initial={{ opacity: 0, x: alignX, y: flipBelow ? -8 : 8, scale: 0.94 }}
						animate={{ opacity: 1, x: alignX, y: 0, scale: 1 }}
						exit={{ opacity: 0, x: alignX, y: flipBelow ? -6 : 6, scale: 0.95 }}
						transition={{ duration: 0.26, ease: EASE_CALM }}
					>
						<div className="sit-quickview-head">
							<span className="sit-quickview-loc">{point.locator}</span>
							<span className="sit-status-pill" data-tone={point.dominantTone}>
								{toneLabel(point.dominantTone)}
							</span>
						</div>
						<div className="sit-quickview-main">
							<span className="sit-quickview-text">{primaryEvent.snap}</span>
							<span className="sit-quickview-when">{point.dayDateLabel} · {primaryEvent.timeLabel}</span>
						</div>
						<p className="sit-quickview-summary">{primaryEvent.summary}</p>
					</motion.div>
				) : null}
			</AnimatePresence>

			<AnimatePresence>
				{open && isStack ? (
					<UnstackedColumn
						events={point.events}
						growUp={growUp}
						alignLeft={alignLeft}
						onSelectEvent={handlePick}
					/>
				) : null}
			</AnimatePresence>

			<motion.button
				type="button"
				className={`sit-folder-node${open && isStack ? ' is-ghost-base' : ''}${selected ? ' is-selected' : ''}`}
				data-tone={point.dominantTone}
				data-kind={isStack ? 'stack' : 'file'}
				data-thread={point.threadId}
				aria-label={label}
				aria-pressed={selected}
				initial={{ opacity: 0, scale: 0.62, y: 14 }}
				animate={{ opacity: open && isStack ? 0 : 1, scale: 1, y: 0 }}
				transition={open && isStack ? { duration: 0.18 } : { ...SPRING_ENTRANCE, delay: 0.28 + index * 0.07 }}
				whileHover={isStack ? undefined : { y: -3, scale: 1.07 }}
				whileTap={{ scale: 0.95 }}
				onFocus={activate}
				onBlur={deactivate}
				onClick={() => handlePick(primaryEvent)}
			>
				{point.dominantTone === 'critical' ? (
					<span className="sit-node-pulse" aria-hidden="true" />
				) : null}

				<span className="sit-node-graphic">
					{isStack ? (
						<StackedCircularOrbs point={point} open={open} selected={selected} />
					) : (
						<CircularIconOrb
							tone={point.dominantTone}
							channel={point.primaryChannel}
							sourceLabel={point.primarySourceLabel}
							selected={selected}
						/>
					)}
					{isStack ? (
						<span className="sit-node-count" aria-hidden="true">×{point.events.length}</span>
					) : null}
				</span>

				<span className="sit-node-snap">{point.primarySnap}</span>
			</motion.button>
		</div>
	)
}
