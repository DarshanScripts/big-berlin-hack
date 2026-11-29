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

type TonePalette = {
	back: string
	side: string
	body: string
	front: string
	edge: string
	ink: string
	badgeBg: string
	glow: string
}

const PALETTE: Record<PlotTone, TonePalette> = {
	'completed-older': {
		back: '#5d697a',
		side: '#475262',
		body: '#8e9bad',
		front: '#b4bfd0',
		edge: '#e2e8f0',
		ink: '#1e293b',
		badgeBg: '#f8fafc',
		glow: 'rgba(180, 191, 208, 0.3)',
	},
	'completed-latest': {
		back: '#0d7545',
		side: '#085934',
		body: '#18b86d',
		front: '#2be08b',
		edge: '#a7f3d0',
		ink: '#05442b',
		badgeBg: '#f0fdf4',
		glow: 'rgba(43, 224, 139, 0.38)',
	},
	assigned: {
		back: '#b07b08',
		side: '#8a5d04',
		body: '#e5b020',
		front: '#fcd34d',
		edge: '#fef3c7',
		ink: '#63350a',
		badgeBg: '#fffbeb',
		glow: 'rgba(252, 211, 77, 0.42)',
	},
	critical: {
		back: '#8c0a19',
		side: '#660611',
		body: '#cc1226',
		front: '#ef283e',
		edge: '#fecdd3',
		ink: '#580515',
		badgeBg: '#fff1f2',
		glow: 'rgba(239, 40, 62, 0.52)',
	},
}

const SPRING_SOOTHING = { type: 'spring' as const, stiffness: 210, damping: 24, mass: 0.92 }
const SPRING_ENTRANCE = { type: 'spring' as const, stiffness: 170, damping: 22, mass: 0.98 }
const SPRING_UNSTACK = { type: 'spring' as const, stiffness: 190, damping: 23, mass: 0.9 }
const EASE_CALM = [0.16, 1, 0.3, 1] as const

const SINGLE_BACK_PATH = 'M 14 14 H 28 C 31.5 14 33.5 16 35.5 18.5 C 37 20 39 20 42 20 H 61 C 64.5 20 66.5 22.5 66 26 L 62 50 C 61.5 53.5 58.8 56 55.3 56 H 10 C 6.4 56 4 53.4 4.5 49.8 L 8.5 19.6 C 9 16.4 11 14 14 14 Z'
const SINGLE_SIDE_PATH = 'M 65.2 21.8 L 70.6 18.4 C 71.8 19.6 72.2 21.5 71.8 23.8 L 67.4 48.8 C 67 51.2 65.4 52.8 63.2 54 L 59.8 55.2 C 61.4 53.6 62 51.4 62.4 49 L 65.8 26 C 66.1 24.1 65.9 22.8 65.2 21.8 Z'
const SINGLE_FRONT_PATH = 'M 11.5 23 H 60.5 C 63.8 23 66 25.4 65.5 28.6 L 61.2 50.6 C 60.7 53.8 58 56 54.8 56 H 9.5 C 6.2 56 4 53.6 4.5 50.4 L 7.4 28.4 C 7.8 25.2 9.4 23 11.5 23 Z'

const STACK_LAYER_PATH = 'M 12 24 H 25 C 28 24 30 25.8 32 28 C 33.5 29.2 35.5 29.2 38 29.2 H 57 C 60.4 29.2 62.5 31.6 62 35 L 58 57.6 C 57.5 60.8 54.8 63 51.5 63 H 8.5 C 5.2 63 3 60.6 3.5 57.4 L 7 29.4 C 7.4 26.2 9.4 24 12 24 Z'
const STACK_SIDE_PATH = 'M 61.4 30.8 L 66.6 27.6 C 67.8 28.8 68.2 30.6 67.8 32.8 L 63.4 56 C 63 58.2 61.4 59.8 59.2 61 L 56 62.2 C 57.5 60.6 58.1 58.6 58.5 56.2 L 62 34.8 C 62.3 33 62.1 31.7 61.4 30.8 Z'
const STACK_FRONT_PATH = 'M 10 32 H 57.5 C 60.8 32 63 34.4 62.4 37.6 L 58 57.6 C 57.4 60.8 54.8 63 51.5 63 H 8.5 C 5.2 63 3 60.6 3.5 57.4 L 6.4 37.4 C 6.8 34.2 8.2 32 10 32 Z'

function SingleTiltedFile({
	palette,
	channel,
	open,
	compact = false,
}: {
	palette: TonePalette
	channel: TimelinePlotPoint['primaryChannel']
	open: boolean
	compact?: boolean
}) {
	const w = compact ? 58 : 78
	const h = compact ? 49 : 66
	const iconSize = compact ? 22 : 28
	return (
		<div className={`sit-file-shell ${compact ? 'sit-file-compact' : 'sit-file-single'}`}>
			<svg className="sit-node-svg" width={w} height={h} viewBox="0 0 76 64" aria-hidden="true">
				<path
					d={SINGLE_BACK_PATH}
					fill={palette.back}
					stroke={palette.edge}
					strokeOpacity="0.68"
					strokeWidth="1.1"
				/>

				<path
					d={SINGLE_SIDE_PATH}
					fill={palette.side}
					stroke={palette.edge}
					strokeOpacity="0.5"
					strokeWidth="0.95"
				/>

				<motion.g
					initial={false}
					animate={open ? { y: -11, x: 2, rotate: -3 } : { y: 0, x: 0, rotate: 0 }}
					transition={SPRING_SOOTHING}
					style={{ transformOrigin: '36px 38px' }}
				>
					<rect
						x="13"
						y="20"
						width="43"
						height="29"
						rx="5"
						fill="#fdfdfd"
						stroke="rgba(18, 24, 38, 0.2)"
						strokeWidth="0.9"
					/>
					<line x1="19" y1="27" x2="48" y2="27" stroke={palette.ink} strokeOpacity="0.4" strokeWidth="1.3" strokeLinecap="round" />
					<line x1="19" y1="32" x2="41" y2="32" stroke={palette.ink} strokeOpacity="0.26" strokeWidth="1.3" strokeLinecap="round" />
				</motion.g>

				<motion.g
					initial={false}
					animate={open ? { y: 3.5, scaleY: 0.85, skewX: -5 } : { y: 0, scaleY: 1, skewX: 0 }}
					transition={SPRING_SOOTHING}
					style={{ transformOrigin: '34px 56px' }}
				>
					<path
						d={SINGLE_FRONT_PATH}
						fill={palette.front}
						stroke={palette.edge}
						strokeOpacity="0.9"
						strokeWidth="1.15"
					/>
				</motion.g>
			</svg>

			<motion.span
				className={`sit-channel-plate${compact ? ' sit-channel-plate-compact' : ''}`}
				style={{ backgroundColor: palette.badgeBg, color: palette.ink, borderColor: palette.side }}
				initial={false}
				animate={open ? { y: -2, scale: 1.07 } : { y: 0, scale: 1 }}
				transition={SPRING_SOOTHING}
				aria-hidden="true"
			>
				<ChannelIcon channel={channel} size={iconSize} />
			</motion.span>
		</div>
	)
}

function StackedTiltedFiles({
	point,
	palette,
	open,
}: {
	point: TimelinePlotPoint
	palette: TonePalette
	open: boolean
}) {
	const visibleCount = Math.min(3, point.events.length)
	const backLayers = point.events.slice(0, visibleCount - 1).reverse()

	return (
		<div className="sit-file-shell sit-file-stack">
			<svg className="sit-node-svg" width="88" height="70" viewBox="0 0 88 70" aria-hidden="true">
				{backLayers.map((ev, idx) => {
					const depth = backLayers.length - idx
					const dx = depth * 7.6
					const dy = -depth * 5.8
					const layerPalette = PALETTE[ev.tone]
					return (
						<motion.g
							key={ev.id}
							initial={false}
							animate={open
								? { x: dx + depth * 3.5, y: dy - depth * 3.2, rotate: depth * 2 }
								: { x: dx, y: dy, rotate: 0 }}
							transition={SPRING_SOOTHING}
							style={{ transformOrigin: '38px 46px' }}
						>
							<path
								d={STACK_LAYER_PATH}
								fill={layerPalette.front}
								stroke={layerPalette.edge}
								strokeOpacity="0.8"
								strokeWidth="1.05"
							/>
							<path
								d={STACK_SIDE_PATH}
								fill={layerPalette.side}
								stroke={layerPalette.edge}
								strokeOpacity="0.6"
								strokeWidth="0.95"
							/>
							<rect x="12" y="28" width="42" height="5" rx="2.5" fill="#fdfdfd" fillOpacity="0.9" />
						</motion.g>
					)
				})}

				<path
					d={STACK_LAYER_PATH}
					fill={palette.back}
					stroke={palette.edge}
					strokeOpacity="0.72"
					strokeWidth="1.1"
				/>
				<path
					d={STACK_SIDE_PATH}
					fill={palette.side}
					stroke={palette.edge}
					strokeOpacity="0.6"
					strokeWidth="0.95"
				/>

				<rect
					x="12"
					y="29"
					width="42"
					height="28"
					rx="5"
					fill="#fdfdfd"
					stroke="rgba(18, 24, 38, 0.2)"
					strokeWidth="0.9"
				/>

				<path
					d={STACK_FRONT_PATH}
					fill={palette.front}
					stroke={palette.edge}
					strokeOpacity="0.94"
					strokeWidth="1.2"
				/>
			</svg>

			<span
				className="sit-channel-plate sit-channel-plate-stack"
				style={{ backgroundColor: palette.badgeBg, color: palette.ink, borderColor: palette.side }}
				aria-hidden="true"
			>
				<ChannelIcon channel={point.primaryChannel} size={28} />
			</span>
		</div>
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
			aria-label="Unstacked files"
			initial={{ opacity: 0 }}
			animate={{ opacity: 1 }}
			exit={{ opacity: 0 }}
			transition={{ duration: 0.22, ease: EASE_CALM }}
		>
			<span className="sit-unstack-spine" aria-hidden="true" />
			{ordered.map((ev, idx) => {
				const evPalette = PALETTE[ev.tone]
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
							y: growUp ? (orderOffset + 1) * 24 : -(orderOffset + 1) * 24,
							scale: 0.86,
						}}
						animate={{ opacity: 1, y: 0, scale: 1 }}
						exit={{
							opacity: 0,
							y: growUp ? 16 : -16,
							scale: 0.9,
						}}
						transition={{ ...SPRING_UNSTACK, delay: orderOffset * 0.042 }}
						onMouseEnter={() => setFocusedId(ev.id)}
						onMouseLeave={() => setFocusedId(null)}
						onClick={() => onSelectEvent(ev)}
					>
						<span
							className="sit-unstack-file"
							style={{ filter: `drop-shadow(0 6px 12px ${evPalette.glow})` }}
						>
							<SingleTiltedFile
								palette={evPalette}
								channel={ev.resolvedChannel}
								open={isActive}
								compact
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
	const palette = PALETTE[point.dominantTone]
	const isStack = point.events.length > 1
	const flipBelow = point.yRatio < 0.24
	const growUp = point.yRatio >= 0.42
	const alignLeft = point.xRatio > 0.52
	const alignX = point.xRatio < 0.16 ? '-12%' : point.xRatio > 0.84 ? '-88%' : '-50%'
	const primaryEvent = point.events[point.events.length - 1]
	const label = `${point.locator}: ${point.primarySnap} · ${shortChannelLabel(point.primaryChannel)} · ${toneLabel(point.dominantTone)} · ${point.dateLabel} ${point.timeLabel}${isStack ? ` · ${point.events.length} files` : ''}`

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
				initial={{ opacity: 0, scale: 0.56, y: 16 }}
				animate={{ opacity: open && isStack ? 0 : 1, scale: 1, y: 0 }}
				transition={open && isStack ? { duration: 0.18 } : { ...SPRING_ENTRANCE, delay: 0.34 + index * 0.09 }}
				whileHover={isStack ? undefined : { y: -4, scale: 1.06 }}
				whileTap={{ scale: 0.96 }}
				onFocus={activate}
				onBlur={deactivate}
				onClick={() => handlePick(primaryEvent)}
			>
				{point.dominantTone === 'critical' ? (
					<span className="sit-node-pulse" aria-hidden="true" />
				) : null}

				<span
					className="sit-node-graphic"
					style={{ filter: `drop-shadow(0 10px 18px ${palette.glow})` }}
				>
					{isStack
						? <StackedTiltedFiles point={point} palette={palette} open={open} />
						: <SingleTiltedFile palette={palette} channel={point.primaryChannel} open={open} />}
					{isStack ? (
						<span className="sit-node-count" aria-hidden="true">×{point.events.length}</span>
					) : null}
				</span>

				<span className="sit-node-snap">{point.primarySnap}</span>
			</motion.button>
		</div>
	)
}
