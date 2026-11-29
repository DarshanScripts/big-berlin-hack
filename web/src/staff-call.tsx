import { useState } from 'react'
import { ApiError, opsApi } from './api'
import type { CallState } from './contracts'
import { errorText, useRequestKey } from './hooks'

function callLabel(call: CallState) {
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

export function CallControls({ call, refresh, onResult }: {
	call: CallState
	refresh: () => Promise<unknown>
	onResult: (call: CallState) => void
}) {
	const [allowLiveAssist, setAllowLiveAssist] = useState(import.meta.env.MODE !== 'fixtures')
	const [busy, setBusy] = useState(false)
	const [needsRefresh, setNeedsRefresh] = useState(false)
	const [error, setError] = useState('')
	const key = useRequestKey()

	async function changeCall(action: 'accept' | 'pause') {
		if (busy || needsRefresh) return
		setBusy(true)
		setError('')
		const body = { expectedVersion: call.version }
		try {
			const result = action === 'accept'
				? await opsApi.accept(call.callId, { ...body, allowLiveAssist, requestId: key.for({ action, ...body, allowLiveAssist }) })
				: await opsApi.pause(call.callId, { ...body, requestId: key.for({ action, ...body }) })
			key.reset()
			onResult({ ...call, ...result, state: action === 'accept' ? 'ringing' : 'connected' })
		} catch (cause) {
			if (cause instanceof ApiError && cause.status === 409) {
				key.reset()
				setNeedsRefresh(true)
				setError('Call changed. Refresh before trying again.')
				try {
					await refresh()
					setNeedsRefresh(false)
					setError('Call refreshed. Check its status before trying again.')
				} catch { setError('Call changed. Refresh failed.') }
			} else setError(errorText(cause))
		} finally { setBusy(false) }
	}

	const accepting = call.mode === 'handoff_pending' && !call.state
	const pausing = call.mode === 'staff_assist' && (!call.state || call.state === 'connected')
	return <div className="stack">
		<p role="status"><strong>{callLabel(call)}</strong>{call.mode === 'staff_only' && call.state !== 'ended' && ' · Assist paused'}</p>
		{call.terminalReason && <p>{call.terminalReason}</p>}
		{accepting && <>
			<label className="checkbox"><input type="checkbox" checked={allowLiveAssist} onChange={event => setAllowLiveAssist(event.target.checked)} disabled={busy} /> Allow live assistance if caller consents</label>
			<button onClick={() => void changeCall('accept')} disabled={busy || needsRefresh}>Accept Call</button>
		</>}
		{pausing && <button className="secondary" onClick={() => void changeCall('pause')} disabled={busy || needsRefresh}>Pause Assist</button>}
		{needsRefresh && <button className="secondary" onClick={async () => {
			try { await refresh(); setNeedsRefresh(false); setError('Call refreshed. Check its status before trying again.') }
			catch { setError('Refresh failed. Try again.') }
		}}>Refresh call</button>}
		{error && <p role="alert">{error}</p>}
	</div>
}
