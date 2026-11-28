import { useCallback, useEffect, useRef, useState } from 'react'

export const formatTime = (time: string) => new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(time))
export const errorText = (error: unknown) => error instanceof Error ? error.message : 'Request failed. Try again.'

export function useRequestKey() {
	const last = useRef<{ body: string; requestId: string } | null>(null)
	return {
		for(body: object) {
			const fingerprint = JSON.stringify(body)
			if (last.current?.body !== fingerprint) last.current = { body: fingerprint, requestId: crypto.randomUUID() }
			return last.current.requestId
		},
		reset() { last.current = null },
	}
}

export function usePoll<T>(load: () => Promise<T>, interval: number) {
	const [data, setData] = useState<T>()
	const [error, setError] = useState('')
	const refresh = useCallback(async () => {
		try {
			const result = await load()
			setData(result)
			setError('')
		} catch (cause) {
			setError(errorText(cause))
		}
	}, [load])
	useEffect(() => {
		let active = true
		let timer: ReturnType<typeof setTimeout>
		async function poll() {
			try {
				const result = await load()
				if (active) { setData(result); setError('') }
			} catch (cause) {
				if (active) setError(errorText(cause))
			} finally {
				if (active) timer = setTimeout(poll, interval)
			}
		}
		void poll()
		return () => { active = false; clearTimeout(timer) }
	}, [load, interval])
	return { data, error, refresh }
}
