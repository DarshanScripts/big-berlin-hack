import { z } from 'zod'
import { ApiError } from './api'
import { agentChatResponseSchema } from './ops-data'

export const maxAttachmentBytes = 5 * 1024 * 1024
export const attachmentTypes = [
	'image/jpeg', 'image/png', 'image/webp', 'application/pdf', 'text/plain',
	'audio/wav', 'audio/mpeg', 'audio/mp4', 'audio/ogg', 'audio/webm',
]

const frame = z.discriminatedUnion('type', [
	z.object({ type: z.literal('text'), text: z.string() }),
	z.object({ type: z.literal('done'), data: agentChatResponseSchema }),
	z.object({ type: z.literal('error'), message: z.string() }),
])

function encodeFile(file: File) {
	return new Promise<string>((resolve, reject) => {
		const reader = new FileReader()
		reader.onerror = () => reject(new Error('Could not read ' + file.name))
		reader.onload = () => {
			const result = reader.result
			if (typeof result !== 'string' || !result.includes(',')) reject(new Error('Could not read ' + file.name))
			else resolve(result.slice(result.indexOf(',') + 1))
		}
		reader.readAsDataURL(file)
	})
}

export async function askVoiceAgent({ scope, question, files, history, onText, signal }: {
	scope: { type: 'global' } | { type: 'case' | 'situation'; id: string }
	question: string
	files: File[]
	history: { role: 'employee' | 'assistant'; text: string }[]
	onText: (text: string) => void
	signal: AbortSignal
}) {
	const attachments = await Promise.all(files.map(async file => ({
		name: file.name, mimeType: file.type, data: await encodeFile(file),
	})))
	const response = await fetch('/api/ops/agent/chat', {
		method: 'POST',
		credentials: 'same-origin',
		signal,
		headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson' },
		body: JSON.stringify({
			scopeType: scope.type,
			...('id' in scope && { scopeId: scope.id }),
			message: question || 'Review the attached material and summarize what is relevant to this conversation.',
			history,
			...(attachments.length > 0 && { attachments }),
		}),
	})
	if (!response.ok) {
		const invalid = z.object({ error: z.object({ message: z.string() }) }).safeParse(await response.json().catch(() => undefined))
		throw new ApiError(response.status, invalid.success ? invalid.data.error.message : 'The copilot could not respond. Try again.')
	}
	if (!response.headers.get('Content-Type')?.includes('application/x-ndjson')) {
		if (attachments.length) throw new Error('File analysis is unavailable on this server.')
		return agentChatResponseSchema.parse(await response.json())
	}
	const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader()
	if (!reader) throw new Error('Copilot stream is unavailable.')
	let pending = ''
	try {
		for (;;) {
			const chunk = await reader.read()
			if (chunk.done) break
			pending += chunk.value
			const lines = pending.split('\n')
			pending = lines.pop() ?? ''
			for (const line of lines) {
				if (!line.trim()) continue
				const event = frame.parse(JSON.parse(line))
				if (event.type === 'done') return event.data
				if (event.type === 'error') throw new Error(event.message)
				onText(event.text)
			}
		}
		throw new Error('Copilot connection ended early. Try again.')
	} finally {
		await reader.cancel().catch(() => undefined)
		reader.releaseLock()
	}
}
