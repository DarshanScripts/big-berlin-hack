import { useEffect, useEffectEvent } from 'react'

const listeners = new Set<() => void>()
let source: EventSource | undefined
let reconnect: ReturnType<typeof setTimeout>
const notify = () => listeners.forEach(listener => listener())

function connect() {
	const stream = new EventSource('/api/ops/live')
	source = stream
	stream.onopen = notify
	stream.addEventListener('ops.changed', notify)
	stream.onerror = () => {
		if (source === stream && stream.readyState === EventSource.CLOSED) reconnect = setTimeout(connect, 5000)
	}
}

export function useOpsLive(onChange: () => void) {
	const refresh = useEffectEvent(onChange)
	useEffect(() => {
		const listener = () => refresh()
		listeners.add(listener)
		if (!source) connect()
		return () => {
			listeners.delete(listener)
			if (!listeners.size) {
				clearTimeout(reconnect)
				source?.close()
				source = undefined
			}
		}
	}, [])
}
