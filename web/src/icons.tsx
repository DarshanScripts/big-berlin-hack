export type SourceChannel = 'gmail' | 'call' | 'transcript' | 'chat' | 'repair' | 'suggestion' | 'reservation' | 'update'

function resolveIconPath(channel: SourceChannel, sourceLabel?: string): string {
	const src = (sourceLabel ?? '').toLowerCase()
	if (channel === 'gmail' || src.includes('gmail') || src.includes('mail')) return '/icons/gmail.svg'
	if (src.includes('booking')) return '/icons/booking.svg'
	if (src.includes('airbnb')) return '/icons/airbnb.svg'
	if (src.includes('whatsapp')) return '/icons/whatsapp.svg'
	if (src.includes('expedia')) return '/icons/expedia.svg'
	switch (channel) {
		case 'call': return '/icons/call.svg'
		case 'transcript': return '/icons/transcript.svg'
		case 'chat': return '/icons/chat.svg'
		case 'repair': return '/icons/repair.svg'
		case 'suggestion': return '/icons/suggestion.svg'
		case 'reservation': return '/icons/calendar.svg'
		case 'update': return '/icons/update.svg'
	}
}

export function ChannelIcon({
	channel,
	sourceLabel,
	size = 18,
}: {
	channel: SourceChannel
	sourceLabel?: string
	size?: number
}) {
	const src = resolveIconPath(channel, sourceLabel)
	return (
		<img
			src={src}
			width={size}
			height={size}
			alt=""
			aria-hidden="true"
			draggable={false}
			style={{
				width: `${size}px`,
				height: `${size}px`,
				objectFit: 'contain',
				display: 'block',
				flexShrink: 0,
			}}
		/>
	)
}
