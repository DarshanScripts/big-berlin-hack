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
	const request = useRef({ sequence: 0 })
	const refresh = useCallback(async (throwOnError = false) => {
		const sequence = ++request.current.sequence
		try {
			const result = await load()
			if (sequence === request.current.sequence) {
				setData(result)
				setError('')
			}
		} catch (cause) {
			if (sequence === request.current.sequence) setError(errorText(cause))
			if (throwOnError) throw cause
		}
	}, [load])
	useEffect(() => {
		const generation = request.current
		let active = true
		let timer: ReturnType<typeof setTimeout>
		async function poll() {
			await refresh()
			if (active) timer = setTimeout(poll, interval)
		}
		void poll()
		return () => { active = false; generation.sequence++; clearTimeout(timer) }
	}, [refresh, interval])
	return { data, error, refresh }
}
