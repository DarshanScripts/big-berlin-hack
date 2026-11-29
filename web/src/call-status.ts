import type { CallState } from './contracts'

export function callLabel(call: CallState) {
	switch (call.state) {
		case 'ringing': return 'Ringing staff phone'
		case 'connected': return 'Connected'
		case 'failed': return 'Call failed'
		case 'callback': return 'Callback queued'
		case 'ended': return 'Call ended'
	}
	switch (call.mode) {
		case 'handoff_pending': return 'Awaiting staff'
		case 'staff_assist':
		case 'staff_only': return 'Connected'
		case 'ended': return 'Call ended'
		default: return 'With support assistant'
	}
}
