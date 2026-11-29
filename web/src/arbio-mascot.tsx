export type MascotMood = 'idle' | 'alert' | 'leaping' | 'working' | 'happy' | 'escalate'

export interface ArbioMascotProps {
	x: number
	y: number
	shadowX: number
	shadowY: number
	shadowVisible: boolean
	elevation: number
	scaleX: number
	scaleY: number
	tiltDeg: number
	facing: 1 | -1
	lookX: number
	lookY: number
	mood: MascotMood
	eyeOpen: number
	phase: number
	leanOffset: number
}

export function ArbioMascotShadow({
	shadowX,
	shadowY,
	elevation,
	visible,
}: {
	shadowX: number
	shadowY: number
	elevation: number
	visible: boolean
}) {
	if (!visible) return null
	const scale = Math.max(0.32, 1 - elevation * 0.42)
	const opacity = Math.max(0.05, 0.22 - elevation * 0.1)
	return (
		<ellipse
			cx={shadowX}
			cy={shadowY}
			rx={16 * scale}
			ry={6.4 * scale}
			fill="#9a3412"
			opacity={opacity}
			pointerEvents="none"
		/>
	)
}

export function ArbioMascot({
	x,
	y,
	scaleX,
	scaleY,
	tiltDeg,
	facing,
	lookX,
	lookY,
	mood,
	eyeOpen,
	phase,
	leanOffset,
}: ArbioMascotProps) {
	const open = Math.max(0, Math.min(1, eyeOpen))
	const eyeDx = Math.max(-2.6, Math.min(2.6, lookX * facing * 2.5))
	const eyeDy = Math.max(-2, Math.min(2, lookY * 1.8))

	const nearEyeH = Math.max(0.9, 10.2 * open)
	const farEyeH = Math.max(0.8, 9.2 * open)
	const nearEyeW = 4.6
	const farEyeW = 3.5

	return (
		<g className="hv3-mascot-layer" pointerEvents="none">
			<g transform={`translate(${(x + leanOffset).toFixed(1)} ${y.toFixed(1)})`}>
				<g
					transform={`rotate(${tiltDeg.toFixed(1)}) scale(${(facing * scaleX).toFixed(3)} ${scaleY.toFixed(3)})`}
				>
					<rect
						x="-14.5"
						y="-39"
						width="29"
						height="39"
						rx="14.5"
						ry="14.5"
						fill="url(#hv3OrangeCapsule)"
					/>

					<ellipse
						cx="-4.2"
						cy="-28.5"
						rx="6.2"
						ry="9.5"
						transform="rotate(-14 -4.2 -28.5)"
						fill="#ffd29d"
						opacity="0.34"
					/>

					<ellipse
						cx="0"
						cy="-5.2"
						rx="11"
						ry="3.6"
						fill="#c2410c"
						opacity="0.22"
					/>

					{open > 0.04 && (
						<g transform={`translate(${(2.6 + eyeDx).toFixed(2)} ${(-23.5 + eyeDy).toFixed(2)})`}>
							{mood === 'happy' && open > 0.45 ? (
								<>
									<path
										d="M -4.2 1 Q -1.2 -4.2 1.8 1"
										fill="none"
										stroke="#ffffff"
										strokeWidth="2.8"
										strokeLinecap="round"
									/>
									<path
										d="M 4.4 0.4 Q 6.8 -4 9.2 0.4"
										fill="none"
										stroke="#ffffff"
										strokeWidth="2.4"
										strokeLinecap="round"
									/>
								</>
							) : (
								<>
									<rect
										x={(-1.5 - nearEyeW / 2).toFixed(2)}
										y={(-nearEyeH / 2).toFixed(2)}
										width={nearEyeW}
										height={nearEyeH.toFixed(2)}
										rx={(Math.min(nearEyeW, nearEyeH) / 2).toFixed(2)}
										fill="#ffffff"
										transform="rotate(-14 -1.5 0)"
									/>
									<rect
										x={(6.4 - farEyeW / 2).toFixed(2)}
										y={(-1.4 - farEyeH / 2).toFixed(2)}
										width={farEyeW}
										height={farEyeH.toFixed(2)}
										rx={(Math.min(farEyeW, farEyeH) / 2).toFixed(2)}
										fill="#ffffff"
										transform="rotate(-18 6.4 -1.4)"
									/>
								</>
							)}
						</g>
					)}

					{mood === 'working' && (
						<g opacity="0.95">
							<circle cx="-6.5" cy="-45.5" r={1.8 + Math.sin(phase * 11) * 0.55} fill="#fb923c" />
							<circle cx="0" cy="-47.5" r={1.8 + Math.sin(phase * 11 + 1.6) * 0.55} fill="#f97316" />
							<circle cx="6.5" cy="-45.5" r={1.8 + Math.sin(phase * 11 + 3.2) * 0.55} fill="#ea580c" />
						</g>
					)}
				</g>
			</g>
		</g>
	)
}
