import type { TranscriptSegment } from './contracts.ts'

export function mergeSegment(current: TranscriptSegment[], incoming: TranscriptSegment) {
	const previous = current.find(segment => segment.callId === incoming.callId && segment.sequence === incoming.sequence)
	if (previous?.isFinal && !incoming.isFinal) return current
	return [...current.filter(segment => segment !== previous), incoming].sort((a, b) => a.sequence - b.sequence)
}
