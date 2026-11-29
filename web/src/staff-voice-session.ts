import { createLocalAudioTrack, Room, RoomEvent, Track } from 'livekit-client'
import { z } from 'zod'
import { request } from './api'
import { agentChatResponseSchema } from './ops-data'

const tokenSchema = z.object({ url: z.string(), token: z.string() })
const turnSchema = z.object({
	id: z.string(), role: z.enum(['user', 'assistant']), text: z.string(),
	final: z.boolean().default(true),
	answer: agentChatResponseSchema.optional(),
})
export type StaffVoiceTurn = z.infer<typeof turnSchema>
export type StaffVoicePhase = 'connecting' | 'listening' | 'thinking' | 'speaking'

export function openStaffVoice({
	scope, onTurn, onCaption, onPhase, onError,
}: {
	scope: { type: 'global' } | { type: 'case' | 'situation'; id: string }
	onTurn: (turn: StaffVoiceTurn) => void
	onCaption: (caption: { id: string; text: string; final: boolean }) => void
	onPhase: (phase: StaffVoicePhase) => void
	onError: (message: string) => void
}) {
	const room = new Room()
	const players = new Set<HTMLMediaElement>()
	let microphone: Awaited<ReturnType<typeof createLocalAudioTrack>> | undefined
	let closed = false
	let readyTimer: ReturnType<typeof setTimeout> | undefined

	function close() {
		if (closed) return
		closed = true
		clearTimeout(readyTimer)
		microphone?.stop()
		players.forEach(player => player.remove())
		players.clear()
		void room.disconnect().catch(() => undefined)
	}

	function phase(value: unknown) {
		if (value !== 'listening' && value !== 'thinking' && value !== 'speaking') return
		clearTimeout(readyTimer)
		if (!closed) onPhase(value)
	}

	room.on(RoomEvent.ParticipantAttributesChanged, (_changed, participant) => phase(participant.attributes['lk.agent.state']))
	room.on(RoomEvent.ParticipantConnected, participant => phase(participant.attributes['lk.agent.state']))
	room.on(RoomEvent.Reconnecting, () => { if (!closed) onPhase('connecting') })
	room.on(RoomEvent.Reconnected, () => {
		room.remoteParticipants.forEach(participant => phase(participant.attributes['lk.agent.state']))
	})
	room.on(RoomEvent.Disconnected, () => {
		if (!closed) onError('Voice disconnected. Press the microphone to reconnect.')
	})
	room.on(RoomEvent.TrackSubscribed, track => {
		if (track.kind !== Track.Kind.Audio || closed) return
		const player = track.attach()
		player.hidden = true
		document.body.append(player)
		players.add(player)
	})
	room.on(RoomEvent.TrackUnsubscribed, track => {
		track.detach().forEach(player => { player.remove(); players.delete(player) })
	})
	const captionPrefix = crypto.randomUUID()
	room.registerTextStreamHandler('lk.transcription', async (reader, sender) => {
		if (sender.identity !== room.localParticipant.identity) return
		const id = reader.info.attributes?.['lk.segment_id']
		if (!id) return
		try {
			const segmentId = captionPrefix + ':' + id
			let text = ''
			for await (const chunk of reader) {
				text += chunk
				if (!closed && text.trim()) onCaption({ id: segmentId, text: text.trim(), final: false })
			}
			if (!closed && text.trim() && reader.info.attributes?.['lk.transcription_final'] === 'true') {
				onCaption({ id: segmentId, text: text.trim(), final: true })
			}
		} catch { return }
	})
	room.registerTextStreamHandler('arbio.voice', async reader => {
		try {
			const packet: unknown = JSON.parse(await reader.readAll())
			const turn = turnSchema.safeParse(packet)
			if (!closed && turn.success) onTurn(turn.data)
		} catch { return }
	})

	onPhase('connecting')
	void room.startAudio().catch(() => undefined)
	void (async () => {
		try {
			microphone = await createLocalAudioTrack({ echoCancellation: true, noiseSuppression: true })
			if (closed) { microphone.stop(); return }
			const result = await request('/api/ops/agent/voice-session', tokenSchema, {
				scopeType: scope.type, ...('id' in scope && { scopeId: scope.id }),
			})
			if (closed) return
			await room.connect(result.url, result.token)
			if (closed) { await room.disconnect(); return }
			readyTimer = setTimeout(() => {
				if (!closed) onError('The voice agent has not joined. Check the LiveKit worker and try again.')
			}, 22000)
			await room.localParticipant.publishTrack(microphone, { source: Track.Source.Microphone })
			room.remoteParticipants.forEach(participant => phase(participant.attributes['lk.agent.state']))
		} catch (cause) {
			if (closed) return
			const message = cause instanceof DOMException && cause.name === 'NotAllowedError'
				? 'Microphone access is blocked. Check browser and system permissions.'
				: cause instanceof Error ? cause.message : 'Voice could not connect.'
			onError(message)
		}
	})()
	return { close }
}
