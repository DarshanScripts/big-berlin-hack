import type { z } from 'zod'
import { channelLabel } from './ops-data'
import type { SourceChannel, situationSchema } from './ops-data'

export type SituationData = z.infer<typeof situationSchema>
export type RawTimelineEvent = SituationData['events'][number]
export type PlotTone = 'critical' | 'assigned' | 'completed-latest' | 'completed-older'

export type ThreadTopic =
	| 'noise'
	| 'pets'
	| 'extension'
	| 'internet'
	| 'heating'
	| 'access'
	| 'conflict'
	| 'plumbing'
	| 'appliances'
	| 'maintenance'
	| 'cleanliness'
	| 'stay'
	| 'general'

export type AnnotatedPlotEvent = RawTimelineEvent & {
	resolvedChannel: SourceChannel
	resolvedSourceLabel: string
	tone: PlotTone
	threadId: ThreadTopic
	threadLabel: string
	locator: string
	snap: string
	summary: string
	timeLabel: string
}

export type TimelinePlotPoint = {
	id: string
	xRatio: number
	yRatio: number
	threadId: ThreadTopic
	threadLabel: string
	locator: string
	dominantTone: PlotTone
	primaryChannel: SourceChannel
	primarySourceLabel: string
	events: AnnotatedPlotEvent[]
	primarySnap: string
	timeLabel: string
	dateLabel: string
	dayDateLabel: string
}

export type TimelineThreadLine = {
	threadId: ThreadTopic
	threadLabel: string
	problemTitle: string
	locator: string
	color: string
	dashed: boolean
	tone: PlotTone
	pointIds: string[]
}

export type ThreadLegendEntry = {
	threadId: ThreadTopic
	locator: string
	label: string
	problemTitle: string
	tone: PlotTone
	color: string
	dashed: boolean
	connected: boolean
}

export type DateTick = {
	ts: number
	xRatio: number
	label: string
}

export type TimeTick = {
	minutes: number
	yRatio: number
	label: string
}

const DAY_MS = 24 * 60 * 60 * 1000
const CLUSTER_WINDOW_MINUTES = 150

const localDateFmt = new Intl.DateTimeFormat('sv-SE', {
	timeZone: 'Europe/Berlin',
	year: 'numeric',
	month: '2-digit',
	day: '2-digit',
})

const localTimeFmt = new Intl.DateTimeFormat('en-GB', {
	timeZone: 'Europe/Berlin',
	hour: '2-digit',
	minute: '2-digit',
	hourCycle: 'h23',
})

const tickDateFmt = new Intl.DateTimeFormat('en-GB', {
	timeZone: 'Europe/Berlin',
	day: 'numeric',
	month: 'short',
})

const weekdayDateFmt = new Intl.DateTimeFormat('en-GB', {
	timeZone: 'Europe/Berlin',
	weekday: 'short',
	day: 'numeric',
	month: 'short',
})

const tickDateTimeFmt = new Intl.DateTimeFormat('en-GB', {
	timeZone: 'Europe/Berlin',
	day: 'numeric',
	month: 'short',
	hour: '2-digit',
	minute: '2-digit',
	hourCycle: 'h23',
})

const THREAD_LABELS: Record<ThreadTopic, string> = {
	noise: 'Noise & house rules',
	pets: 'Pets & house rules',
	extension: 'Stay change',
	internet: 'Internet',
	heating: 'Heating',
	access: 'Entry / Lock',
	conflict: 'Booking overlap',
	plumbing: 'Plumbing',
	appliances: 'Appliance',
	maintenance: 'Maintenance',
	cleanliness: 'Housekeeping',
	stay: 'Stay',
	general: 'Ops',
}

const THREAD_COLORS = [
	'#c86d68',
	'#4a88b5',
	'#7e74b8',
	'#c9884a',
	'#4c967b',
	'#b58c42',
] as const

const STOP_WORDS = new Set([
	'the', 'and', 'for', 'with', 'that', 'this', 'from', 'have', 'your', 'been',
	'were', 'will', 'about', 'into', 'their', 'there', 'here', 'just', 'very',
	'also', 'still', 'more', 'some', 'what', 'when', 'where', 'please', 'thank',
	'thanks', 'hello', 'dear', 'hi', 'hey', 'good', 'morning', 'evening', 'guest',
	'support', 'message', 'reply', 'recorded', 'activity', 'finished', 'maintenance',
	'update', 'status', 'case', 'arbio', 'is', 'an', 'am', 'are', 'was', 'has',
	'had', 'not', 'our', 'can', 'could', 'would', 'should', 'bring', 'sent',
	'received', 'sorry', 'hear', 'we', 'you', 'it', 'to', 'of', 'in', 'on', 'at',
	'my', 'no', 'yes', 'did', 'do', 'does', 'unread', 'gmail', 'from:', 'guten',
	'tag', 'sehr', 'geehrte', 'damen', 'herren', 'anbei', 'unser',
])

const KINDS: Record<RawTimelineEvent['kind'], string> = {
	case: 'Case open',
	message: 'Guest note',
	call: 'Voice call',
	transcript: 'Call log',
	repair: 'Repair job',
	update: 'Status note',
	suggestion: 'AI brief',
	reservation: 'Booking',
}

export const DEFAULT_TIME_TICKS: TimeTick[] = [
	{ minutes: 1440, yRatio: 0, label: '24:00' },
	{ minutes: 1080, yRatio: 0.25, label: '18:00' },
	{ minutes: 720, yRatio: 0.5, label: '12:00' },
	{ minutes: 360, yRatio: 0.75, label: '06:00' },
	{ minutes: 0, yRatio: 1, label: '00:00' },
]

function datePosition(value: Date): number {
	return Date.parse(`${localDateFmt.format(value)}T00:00:00Z`)
}

function formatHourTick(minutes: number): string {
	const clamped = Math.max(0, Math.min(1440, Math.round(minutes)))
	const hrs = Math.floor(clamped / 60)
	const mins = clamped % 60
	return `${String(hrs).padStart(2, '0')}:${String(mins).padStart(2, '0')}`
}

function fallbackChannel(event: RawTimelineEvent): SourceChannel {
	if (event.channel) return event.channel
	switch (event.kind) {
		case 'call': return 'call'
		case 'transcript': return 'transcript'
		case 'message': return 'chat'
		case 'repair': return 'repair'
		case 'suggestion': return 'suggestion'
		case 'reservation': return 'reservation'
		default: return 'update'
	}
}

function inferThreadTopic(event: RawTimelineEvent): ThreadTopic {
	const titleLower = event.title.toLowerCase()
	const detailLower = event.detail.toLowerCase()
	const combined = `${titleLower} ${detailLower}`

	if (/(double booking|overlap|overbook|booking conflict)/.test(combined)) {
		return 'conflict'
	}

	if (/(lärm|laerm|ruhestörung|polizei|police|noise|loud|party|nachbar|neighbours?|neighbors?|beschwerde|hausordnung|quiet hours|respect the house rules|course.*respect)/.test(combined)) {
		return 'noise'
	}

	if (/(hund|dog|pet|haustier|katze)/.test(combined) && event.kind !== 'reservation') {
		return 'pets'
	}

	if (event.kind === 'reservation') {
		return 'stay'
	}

	if (/(one more week|stay longer|longer stay|extend.*stay|verlängern|early check-in|come earlier|check in earlier|earlier arrival)/.test(combined)) {
		return 'extension'
	}

	if (/(thank you for booking|check-in from|check-in details|check-out until|we arrived|travel cot|welcome |self check-in|late arrival|parking|parcheggio|lettino|keys at the kiosk)/.test(detailLower)) {
		return 'stay'
	}

	if (/(türcode|door code|haustür|smart lock|battery|lockstate|keypad|key box|schlüssel|locked out|can't open|cannot open|access code)/.test(combined)) {
		return 'access'
	}

	if (/(router|wi-?fi|wlan|internet|fritz!?box|vodafone|fiber|modem|broadband|network)/.test(combined)) {
		return 'internet'
	}

	if (/(heating|heizung|boiler|gastherme|vaillant|f\.?28|radiator|heater|hot water|warmwasser|cold shower|15 degrees|thermostat|compensation)/.test(combined)) {
		return 'heating'
	}

	if (/(leak|water damage|pipe|drain|shower|toilet|sink|flood|clog|plumb)/.test(combined)) {
		return 'plumbing'
	}

	if (/(washing machine|dishwasher|fridge|refrigerator|oven|stove|dryer|air conditioning|elevator|lift|coffee machine|smoke detector)/.test(combined)) {
		return 'appliances'
	}

	if (/(terrace|balcony|furniture|store terrace)/.test(combined) || event.kind === 'repair') {
		return 'maintenance'
	}

	if (/(mould|mold|dehumidifier|bed ?bug|bites|mattress|clean|dirty|towel|linen|sheet|trash|stain|housekeep)/.test(combined)) {
		return 'cleanliness'
	}

	return 'general'
}

function cleanEventHeadline(raw: string): string {
	return raw
		.replace(/^UNREAD\s+/i, '')
		.replace(/^Gmail:\s*/i, '')
		.replace(/^(Guest message|Support reply):\s*/i, '')
		.trim()
}

function resolveThreadProblemTitle(
	threadId: ThreadTopic,
	allEvents: AnnotatedPlotEvent[],
	tone: PlotTone,
): string {
	if (threadId === 'conflict') return 'Double booking overlap'
	if (threadId === 'stay') {
		const bookingSit = allEvents.find(ev => ev.situationTitle && /(booking|arrival|car|studio|stay|week|earlier|italian)/i.test(ev.situationTitle))
		if (bookingSit?.situationTitle && tone !== 'completed-older') return bookingSit.situationTitle
		return 'Stay & check-in'
	}
	const taggedNonBooking = allEvents.find(ev => ev.situationTitle && ev.kind !== 'reservation')
	if (taggedNonBooking?.situationTitle) {
		const titleLower = taggedNonBooking.situationTitle.toLowerCase()
		const topicMatchesSituation =
			(threadId === 'noise' && /(police|noise|neighbour|neighbor|party|quiet)/.test(titleLower))
			|| (threadId === 'pets' && /(dog|pet|hund)/.test(titleLower))
			|| (threadId === 'extension' && /(week|longer|earlier|extend)/.test(titleLower))
			|| (threadId === 'heating' && /(heat|cold|shower|boiler|saturday)/.test(titleLower))
			|| (threadId === 'internet' && /(internet|wi-?fi|call)/.test(titleLower))
			|| (threadId === 'plumbing' && /(shower|drain|leak|water|cold)/.test(titleLower))
			|| (threadId === 'cleanliness' && /(mould|mold|bites|bed|clean)/.test(titleLower))
			|| (threadId === 'access' && /(arrival|lock|door|code|key)/.test(titleLower))
			|| threadId === 'general'
		if (topicMatchesSituation) return taggedNonBooking.situationTitle
	}
	const priorityEvent =
		allEvents.find(ev => ev.tone === 'critical')
		?? allEvents.find(ev => ev.kind === 'repair')
		?? allEvents.find(ev => ev.resolvedChannel === 'gmail')
		?? allEvents[allEvents.length - 1]
	if (priorityEvent) {
		const cleaned = cleanEventHeadline(priorityEvent.title)
		if (cleaned && !/^(Guest message|Support reply|Reservation created)$/i.test(cleaned)) {
			return cleaned
		}
		if (priorityEvent.situationTitle) return priorityEvent.situationTitle
		if (priorityEvent.snap) return priorityEvent.snap
	}
	return THREAD_LABELS[threadId]
}

function shortenUnitLabel(unitName: string): string {
	const cleaned = unitName.trim()
	if (!cleaned) return 'Unit'
	const aptMatch = cleaned.match(/\b(Loft|Studio|Flat|Apt|Apartment|Balcony|Classic)\s+\d+\b/i)
	if (aptMatch) return aptMatch[0]
	if (cleaned.length <= 18) return cleaned
	return cleaned.split(/\s+/).slice(0, 2).join(' ')
}

function extractContextFloor(events: RawTimelineEvent[]): string {
	for (const ev of events) {
		const text = `${ev.title} ${ev.detail}`
		const ogMatch = text.match(/\b(HH|VH)\s+(\d+\.\s*OG)\b/i)
		if (ogMatch) return `${ogMatch[1].toUpperCase()} ${ogMatch[2]}`
		const floorMatch = text.match(/\b(ground floor|1st floor|2nd floor|3rd floor|4th floor|5th floor)\b/i)
		if (floorMatch) {
			const val = floorMatch[1].toLowerCase()
			if (val === 'ground floor') return 'Ground Fl'
			return val.replace(' floor', ' Fl').replace(/^(\d)/, '$1')
		}
	}
	return ''
}

function extractEventLocator(
	event: RawTimelineEvent,
	unitShort: string,
	defaultFloor: string,
	threadId: ThreadTopic,
): string {
	const text = `${event.title} ${event.detail}`
	const lower = text.toLowerCase()

	if (threadId === 'stay') {
		if (/hallway cupboard|cupboard in the hallway/.test(lower)) {
			return `${unitShort} · Hallway`
		}
		if (defaultFloor) return `${unitShort} · ${defaultFloor}`
		return unitShort
	}

	const parts: string[] = []

	if (/vorderhaus/.test(lower)) {
		parts.push('Vorderhaus')
	} else if (/hinterhaus|\bhh\s*3\.\s*og\b|back building/.test(lower)) {
		const og = text.match(/\b(\d+)\.\s*og\b/i)
		const floor = text.match(/\b(\d)(?:st|nd|rd|th)\s+floor\b/i)
		parts.push(og ? `Back Bldg ${og[1]}F` : floor ? `Back Bldg ${floor[1]}F` : 'Back Bldg')
	} else if (/haustür|main door|building door/.test(lower)) {
		const street = text.match(/Am\s+Kanalbogen\s+\d+|Lindenhofer\s+Str(?:aße|\.)\s+\d+/i)
		parts.push(street ? `Main Entry · ${street[0]}` : 'Main Entry')
	} else if (/ground floor/.test(lower)) {
		parts.push('Ground Fl')
	} else {
		const floorMatch = text.match(/\b(\d)(?:st|nd|rd|th)\s+floor\b/i)
		const ogMatch = text.match(/\b(\d+)\.\s*og\b/i)
		if (floorMatch) parts.push(`${floorMatch[1]}F`)
		else if (ogMatch) parts.push(`${ogMatch[1]}F`)
	}

	if (/smart lock|keypad/.test(lower) && !/check-in from/.test(lower)) {
		parts.push(`${unitShort} Lock`)
	} else if (/bike room/.test(lower)) {
		parts.push('Bike Room')
	} else if (/hallway cupboard|cupboard in the hallway/.test(lower)) {
		parts.push('Hallway Cupboard')
	} else if (/bathroom|shower|drain/.test(lower)) {
		parts.push('Bathroom')
	} else if (/bedroom|under the roof|mattress/.test(lower)) {
		parts.push('Roof Bedroom')
	} else if (/double booking|overlap/.test(lower)) {
		parts.push(`${unitShort} Calendar`)
	}

	if (!parts.length) {
		if (defaultFloor) return `${unitShort} · ${defaultFloor}`
		return unitShort
	}

	if (!parts[0].toLowerCase().includes(unitShort.toLowerCase()) && !/vorderhaus|main entry/i.test(parts[0])) {
		return `${unitShort} · ${parts.join(' · ')}`
	}
	return parts.join(' · ')
}

function chooseThreadLocator(
	events: AnnotatedPlotEvent[],
	unitShort: string,
	defaultFloor: string,
	threadId: ThreadTopic,
): string {
	const specific = events
		.map(ev => ev.locator)
		.find(loc => loc !== unitShort && loc !== `${unitShort} · ${defaultFloor}`)
	if (specific) return `${specific} (${THREAD_LABELS[threadId]})`
	if (defaultFloor) return `${unitShort} · ${defaultFloor} (${THREAD_LABELS[threadId]})`
	return `${unitShort} (${THREAD_LABELS[threadId]})`
}

function deriveSnap(event: RawTimelineEvent): string {
	const combined = `${event.title} ${event.detail}`.toLowerCase()

	if (/double booking|overlap/.test(combined)) return 'Double booking'
	if (/lärmbeschwerde|ruhestörung|polizei|noise complaint/.test(combined)) return 'Noise complaint'
	if (/store terrace|terrace furniture/.test(combined)) return 'Terrace storage'
	if (/türcode|door code|haustür/.test(combined)) return 'New doorcode'
	if (/smart lock.*battery|battery.*low/.test(combined)) return 'Lock battery'
	if (/change smart lock batteries/.test(combined)) return 'Lock serviced'
	if (/wartungsarbeiten heizung/.test(combined)) return 'Heating notice'
	if (/angebot.*gastherme|vaillant.*eur|therme/.test(combined)) return 'Boiler quote'
	if (/electric heater/.test(combined) && /bring|cupboard/.test(combined)) return 'Backup heater'
	if (/one heater|bedroom.*cold/.test(combined)) return 'Room cold'
	if (/no heating.*f\.?28|no heating and no hot water|boiler says f28/.test(combined)) return 'Boiler F.28'
	if (/reset button|flame symbol/.test(combined)) return 'Reset steps'
	if (/f\.?28 again|radiators.*cold|reset didn't help/.test(combined)) return 'F.28 returned'
	if (/organising a technician|technician will come/.test(combined)) return 'Tech dispatch'
	if (/technician was here|heating works again/.test(combined)) return 'Heat restored'
	if (/compensation/.test(combined)) return 'Refund claim'
	if (/replace.*router|fritz!?box 5590/.test(combined)) return 'Router swap'
	if (/wifi is super fast|wifi.*fast/.test(combined)) return 'Wi-Fi fast'
	if (/internet is down|wifi.*down/.test(combined)) return 'Internet down'
	if (/unplug.*vodafone/.test(combined)) return 'Unplug router'
	if (/no vodafone.*fritz|internet light stays off/.test(combined)) return 'FRITZ offline'
	if (/passed this on|colleagues|weitergegeben/.test(combined)) return 'Escalated'
	if (/anti mould|mould|mold/.test(combined)) return 'Black mould'
	if (/dehumidifier/.test(combined)) return 'Dehumidifier'
	if (/bed ?bug|brown bugs|itchy red bites/.test(combined)) return 'Bedbugs found'
	if (/shower drains slowly/.test(combined)) return 'Slow drain'
	if (/travel cot|lettino/.test(combined)) return 'Travel cot'
	if (/hund|dog/.test(combined)) return 'Pet request'
	if (/arrive late|23:30|22:30/.test(combined)) return 'Late arrival'
	if (/check-in from|check-in details/.test(combined)) return 'Check-in info'
	if (/thank you for booking/.test(combined)) return 'Stay booked'
	if (event.kind === 'reservation') return 'Reservation'

	const cleanCandidate = (rawText: string) => {
		const words = rawText.replace(/[^A-Za-z0-9ÄÖÜäöüß\s.-]/g, ' ').trim().split(/\s+/)
		const picked: string[] = []
		for (const raw of words) {
			const clean = raw.replace(/^[.-]+|[.-]+$/g, '')
			if (clean.length < 2 || STOP_WORDS.has(clean.toLowerCase())) continue
			if (/^\d{5,}$/.test(clean)) continue
			if (!picked.some(w => w.toLowerCase() === clean.toLowerCase())) picked.push(clean.slice(0, 12))
			if (picked.length === 2) break
		}
		if (!picked.length) return ''
		const joined = picked.join(' ')
		return joined.charAt(0).toUpperCase() + joined.slice(1)
	}

	const fromTitle = cleanCandidate(event.title)
	if (fromTitle) return fromTitle
	const fromDetail = cleanCandidate(event.detail)
	if (fromDetail) return fromDetail
	return KINDS[event.kind]
}

function truncateCold(text: string, maxLen = 68): string {
	const normalized = text.replace(/\s+/g, ' ').trim()
	if (normalized.length <= maxLen) return normalized
	const cut = normalized.slice(0, maxLen - 1)
	const lastSpace = cut.lastIndexOf(' ')
	return `${(lastSpace > 24 ? cut.slice(0, lastSpace) : cut).replace(/[,;:\s-]+$/, '')}…`
}

function deriveLaconicSummary(event: RawTimelineEvent): string {
	const combined = `${event.title} ${event.detail}`.toLowerCase()

	if (/double booking|overlap/.test(combined)) {
		const names = event.detail.match(/:\s*([^(]+)\([^)]+\)\s*overlaps\s*([^(]+)\(/i)
		if (names) return truncateCold(`${names[1].trim()} overlaps ${names[2].trim()}; paid conflict.`)
		return 'Overlapping paid bookings detected.'
	}
	if (/türcode|door code/.test(combined)) {
		const dateM = event.detail.match(/\d{2}\.\d{2}\.\d{4}/)
		return dateM ? `Building entry code rotates ${dateM[0]} 00:00.` : 'Main entry code change notice; unread.'
	}
	if (/smart lock.*battery|battery.*low/.test(combined)) {
		const pct = event.detail.match(/(\d+)%/)
		return pct ? `Smart lock at ${pct[1]}% battery; lockout risk.` : 'Smart lock battery critical.'
	}
	if (/angebot.*gastherme|vaillant.*eur/.test(combined)) {
		const price = event.detail.match(/[\d.,]+\s*EUR/i)
		return price ? `Vaillant ecoTEC replacement quote: ${price[0]}, 2–3 wk ETA.` : 'Boiler replacement quote received.'
	}
	if (/wartungsarbeiten heizung/.test(combined)) {
		return 'Front-building heating maintenance notice; unread.'
	}
	if (/replace.*router|fritz!?box 5590/.test(combined)) {
		return 'Vodafone swapped for FRITZ!Box 5590; 500 Mbit verified.'
	}
	if (/wifi is super fast/.test(combined)) {
		return 'Guest confirmed fast Wi-Fi connection.'
	}
	if (/internet is down/.test(combined)) {
		return 'Outage since 08:30; guest client call at 11:00.'
	}
	if (/unplug.*vodafone/.test(combined)) {
		return 'Advised Vodafone reboot; stale hardware record.'
	}
	if (/no vodafone.*fritz|internet light stays off/.test(combined)) {
		return 'FRITZ!Box rebooted; Internet LED remains off.'
	}
	if (/electric heater/.test(combined) && /hallway cupboard/.test(combined) && event.kind === 'repair') {
		return 'Backup electric heater stored in hallway cupboard.'
	}
	if (/ignition electrode|boiler is from 2009/.test(combined)) {
		return '2009 boiler electrode cleaned; replacement advised.'
	}
	if (/no heating and no hot water|boiler.*f\.?28.*15 degrees/.test(combined)) {
		return 'F.28 fault; no heat/hot water, 15°C with toddler.'
	}
	if (/press the round reset button/.test(combined)) {
		return 'Sent 3s boiler reset instructions.'
	}
	if (/f\.?28 again|radiators.*cold/.test(combined)) {
		return 'Reset failed; F.28 returned, radiators cooling.'
	}
	if (/organising a technician/.test(combined)) {
		return 'Technician dispatch in progress; hallway heater advised.'
	}
	if (/one heater for the whole apartment/.test(combined)) {
		return 'Single heater insufficient; roof bedroom cold.'
	}
	if (/passed this on|colleagues|weitergegeben/.test(combined)) {
		return 'Escalated to ops team; awaiting action.'
	}
	if (/travel cot/.test(combined) && /cupboard/.test(combined)) {
		return 'Travel cot confirmed in hallway cupboard.'
	}
	if (/we arrived.*travel cot/.test(combined)) {
		return 'Guest arrived; requested travel cot location.'
	}
	if (/check-in from/.test(combined)) {
		return 'Sent self check-in codes, address, and Wi-Fi.'
	}
	if (/thank you for booking/.test(combined)) {
		return 'Booking confirmed; check-in details queued.'
	}
	if (event.kind === 'reservation') {
		return truncateCold(event.detail.replace(/\s*·\s*/g, ' / '))
	}

	const cleaned = event.detail
		.replace(/^From:\s*[^\n]+\n*/i, '')
		.replace(/^(?:Hi|Hello|Hey|Dear|Good morning|Bonjour|Buongiorno|Hallo|Guten Tag|Sehr geehrte[^,\n]*)[^,!.\n]*[,!.]\s*/i, '')
		.replace(/^(?:Thank you[^.!]*[.!]\s*|Thanks[^.!]*[.!]\s*|Sorry about that[.!]\s*|I am (?:very |really )?sorry[^.!]*[.!]\s*)+/i, '')
		.replace(/\s+/g, ' ')
		.trim()

	const firstSentence = cleaned.split(/(?<=[.!?])\s+/)[0] ?? cleaned
	return truncateCold(firstSentence || event.title)
}

function fallbackState(event: RawTimelineEvent): 'critical' | 'assigned' | 'completed' {
	if (event.state) return event.state
	const text = `${event.title} ${event.detail}`.toLowerCase()
	if (/(urgent|critical|emergency|outage|broken|failed|bounced|fault|error|leak|not working|down|blocked)/.test(text)) {
		return 'critical'
	}
	if (
		event.kind === 'call'
		|| event.kind === 'transcript'
		|| event.kind === 'suggestion'
		|| /(waiting|assigned|handoff|queued|ringing|connected|pending|scheduled|ongoing|progress)/.test(text)
	) {
		return 'assigned'
	}
	return 'completed'
}

function resolveDominantTone(events: AnnotatedPlotEvent[]): PlotTone {
	if (events.some(item => item.tone === 'critical')) return 'critical'
	if (events.some(item => item.tone === 'assigned')) return 'assigned'
	if (events.some(item => item.tone === 'completed-latest')) return 'completed-latest'
	return 'completed-older'
}

export function toneLabel(tone: PlotTone): string {
	switch (tone) {
		case 'critical': return 'Critical'
		case 'assigned': return 'Pending'
		case 'completed-latest': return 'Accomplished'
		case 'completed-older': return 'Completed'
	}
}

export function shortChannelLabel(channel: SourceChannel): string {
	switch (channel) {
		case 'gmail': return 'Gmail'
		case 'call': return 'Voice call'
		case 'transcript': return 'Transcript'
		case 'chat': return 'Chat'
		case 'repair': return 'Repair'
		case 'suggestion': return 'Copilot'
		case 'reservation': return 'Stay'
		case 'update': return 'Update'
	}
}

export function buildTimelinePlot(
	rawEvents: RawTimelineEvent[],
	units: string[] = [],
): {
	points: TimelinePlotPoint[]
	threadLines: TimelineThreadLine[]
	threadLegend: ThreadLegendEntry[]
	dateTicks: DateTick[]
	timeTicks: TimeTick[]
} {
	const sorted = [...rawEvents]
		.filter(ev => Number.isFinite(Date.parse(ev.timestamp)))
		.sort((a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp))

	if (!sorted.length) {
		return {
			points: [],
			threadLines: [],
			threadLegend: [],
			dateTicks: [],
			timeTicks: DEFAULT_TIME_TICKS,
		}
	}

	const unitShort = shortenUnitLabel(units[0] ?? 'Unit')
	const defaultFloor = extractContextFloor(sorted)

	let latestCompletedIndex = -1
	const baseStates = sorted.map((ev, index) => {
		const state = fallbackState(ev)
		if (state === 'completed') latestCompletedIndex = index
		return state
	})

	const rawTopics: ThreadTopic[] = sorted.map(ev => inferThreadTopic(ev))
	for (let i = 0; i < rawTopics.length; i += 1) {
		if (rawTopics[i] !== 'general') continue
		const currTs = Date.parse(sorted[i].timestamp)
		for (let j = i - 1; j >= 0; j -= 1) {
			const prevTs = Date.parse(sorted[j].timestamp)
			if (rawTopics[j] !== 'general' && currTs - prevTs <= 4 * 60 * 60 * 1000) {
				rawTopics[i] = rawTopics[j]
				break
			}
		}
	}

	const annotated: AnnotatedPlotEvent[] = sorted.map((ev, index) => {
		const state = baseStates[index]
		const tone: PlotTone = state === 'critical'
			? 'critical'
			: state === 'assigned'
				? 'assigned'
				: index === latestCompletedIndex
					? 'completed-latest'
					: 'completed-older'
		const resolvedChannel = fallbackChannel(ev)
		const threadId = rawTopics[index]
		return {
			...ev,
			resolvedChannel,
			resolvedSourceLabel: ev.sourceLabel ?? channelLabel(resolvedChannel),
			tone,
			threadId,
			threadLabel: THREAD_LABELS[threadId],
			locator: extractEventLocator(ev, unitShort, defaultFloor, threadId),
			snap: deriveSnap(ev),
			summary: deriveLaconicSummary(ev),
			timeLabel: localTimeFmt.format(new Date(ev.timestamp)),
		}
	})

	type DraftPoint = {
		id: string
		day: number
		ts: number
		minute: number
		threadId: ThreadTopic
		threadLabel: string
		events: AnnotatedPlotEvent[]
	}

	const drafts: DraftPoint[] = []
	const latestByDayAndThread = new Map<string, DraftPoint>()

	for (const ev of annotated) {
		const date = new Date(ev.timestamp)
		const ts = date.getTime()
		const day = datePosition(date)
		const [hour, minute] = localTimeFmt.format(date).split(':').map(Number)
		const totalMinutes = hour * 60 + minute
		const key = `${day}:${ev.threadId}`
		const prev = latestByDayAndThread.get(key)
		if (prev && Math.abs(totalMinutes - prev.minute) < CLUSTER_WINDOW_MINUTES) {
			prev.events.push(ev)
			prev.ts = Math.round((prev.ts + ts) / 2)
			continue
		}
		const draft: DraftPoint = {
			id: `${day}:${totalMinutes}:${ev.threadId}:${ev.id}`,
			day,
			ts,
			minute: totalMinutes,
			threadId: ev.threadId,
			threadLabel: ev.threadLabel,
			events: [ev],
		}
		drafts.push(draft)
		latestByDayAndThread.set(key, draft)
	}

	const minTs = drafts[0].ts
	const maxTs = drafts[drafts.length - 1].ts
	const tsSpan = maxTs - minTs
	const xForTs = (ts: number) => (tsSpan > 0 ? (ts - minTs) / tsSpan : 0.5)

	let minMinute = 1440
	let maxMinute = 0
	for (const draft of drafts) {
		if (draft.minute < minMinute) minMinute = draft.minute
		if (draft.minute > maxMinute) maxMinute = draft.minute
	}

	let yMin = Math.max(0, Math.floor((minMinute - 60) / 60) * 60)
	let yMax = Math.min(1440, Math.ceil((maxMinute + 60) / 60) * 60)
	if (yMax - yMin < 240) {
		const mid = Math.round((yMin + yMax) / 2 / 60) * 60
		yMin = Math.max(0, mid - 120)
		yMax = Math.min(1440, yMin + 240)
		yMin = Math.max(0, yMax - 240)
	}

	const ySpan = Math.max(60, yMax - yMin)
	const yForMinute = (minute: number) => Math.max(0, Math.min(1, 1 - (minute - yMin) / ySpan))

	const tickCount = 5
	const timeTicks: TimeTick[] = Array.from({ length: tickCount }, (_, idx) => {
		const ratio = idx / (tickCount - 1)
		const minutes = Math.round(yMax - ratio * ySpan)
		return {
			minutes,
			yRatio: ratio,
			label: formatHourTick(minutes),
		}
	})

	const points: TimelinePlotPoint[] = drafts.map(draft => {
		const latestEvent = draft.events[draft.events.length - 1]
		const dominantTone = resolveDominantTone(draft.events)
		const highlightedEvent = draft.events.find(e => e.tone === dominantTone) ?? latestEvent
		const dateObj = new Date(latestEvent.timestamp)
		return {
			id: draft.id,
			xRatio: xForTs(draft.ts),
			yRatio: yForMinute(draft.minute),
			threadId: draft.threadId,
			threadLabel: draft.threadLabel,
			locator: highlightedEvent.locator,
			dominantTone,
			primaryChannel: highlightedEvent.resolvedChannel,
			primarySourceLabel: highlightedEvent.resolvedSourceLabel,
			events: draft.events,
			primarySnap: highlightedEvent.snap,
			timeLabel: localTimeFmt.format(dateObj),
			dateLabel: tickDateFmt.format(dateObj),
			dayDateLabel: weekdayDateFmt.format(dateObj),
		}
	})

	if (!points.some(point => point.dominantTone === 'completed-latest')) {
		for (let i = points.length - 1; i >= 0; i -= 1) {
			if (points[i].dominantTone === 'completed-older') {
				const lastIdx = points[i].events.length - 1
				const updatedEvents = points[i].events.map((ev, idx) =>
					idx === lastIdx ? { ...ev, tone: 'completed-latest' as const } : ev,
				)
				points[i] = { ...points[i], dominantTone: 'completed-latest', events: updatedEvents }
				break
			}
		}
	}

	const byThread = new Map<ThreadTopic, TimelinePlotPoint[]>()
	for (const point of points) {
		const bucket = byThread.get(point.threadId)
		if (bucket) {
			bucket.push(point)
		} else {
			byThread.set(point.threadId, [point])
		}
	}

	const threadLines: TimelineThreadLine[] = []
	const threadLegend: ThreadLegendEntry[] = []
	let colorCursor = 0

	for (const [threadId, group] of byThread.entries()) {
		const allEvents = group.flatMap(p => p.events)
		const locator = chooseThreadLocator(allEvents, unitShort, defaultFloor, threadId)
		const tone = resolveDominantTone(allEvents)
		const problemTitle = resolveThreadProblemTitle(threadId, allEvents, tone)
		const connected = group.length >= 2
		const color = THREAD_COLORS[colorCursor % THREAD_COLORS.length]
		const dashed = connected && threadId === 'stay'
		if (connected) {
			colorCursor += 1
			threadLines.push({
				threadId,
				threadLabel: group[0].threadLabel,
				problemTitle,
				locator,
				color,
				dashed,
				tone,
				pointIds: group.map(p => p.id),
			})
			threadLegend.push({
				threadId,
				locator,
				label: group[0].threadLabel,
				problemTitle,
				tone,
				color,
				dashed,
				connected: true,
			})
		} else {
			threadLegend.push({
				threadId,
				locator,
				label: group[0].threadLabel,
				problemTitle,
				tone,
				color: 'rgba(17, 28, 46, 0.36)',
				dashed: false,
				connected: false,
			})
		}
	}

	const dateTicks: DateTick[] = []
	if (tsSpan === 0) {
		dateTicks.push({
			ts: minTs,
			xRatio: 0.5,
			label: tickDateTimeFmt.format(new Date(minTs)),
		})
	} else {
		const shortSpan = tsSpan <= 2 * DAY_MS
		const desiredTicks = Math.min(6, Math.max(3, drafts.length))
		for (let i = 0; i < desiredTicks; i += 1) {
			const ratio = i / (desiredTicks - 1)
			const ts = Math.round(minTs + ratio * tsSpan)
			dateTicks.push({
				ts,
				xRatio: ratio,
				label: shortSpan ? tickDateTimeFmt.format(new Date(ts)) : tickDateFmt.format(new Date(ts)),
			})
		}
	}

	return { points, threadLines, threadLegend, dateTicks, timeTicks }
}
