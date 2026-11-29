import type { Plugin } from 'vite'
import { createFixtureApi } from './api.ts'

export function fixtureApi(): Plugin {
	const api = createFixtureApi()
	return {
		name: 'arbio-fixture-api',
		configureServer(server) {
			server.middlewares.use(async (req, res, next) => {
				const url = new URL(req.url ?? '/', 'http://fixture.local')
				if (!url.pathname.startsWith('/api/')) return next()
				if (url.pathname === '/api/ops/live') {
					res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
					res.write(': connected\n\n')
					const unsubscribe = api.subscribeOps(() => res.write('event: ops.changed\ndata: {}\n\n'))
					res.on('close', unsubscribe)
					return
				}

				const eventCase = url.pathname.match(/^\/api\/ops\/cases\/([^/]+)\/events$/)?.[1]
				if (eventCase) {
					res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
					res.write(': connected\n\n')
					const cursor = req.headers['last-event-id']
					const unsubscribe = api.subscribe(decodeURIComponent(eventCase), typeof cursor === 'string' ? cursor : undefined, event => {
						res.write((event.eventId ? 'id: ' + event.eventId + '\n' : '') + 'event: ' + event.type + '\ndata: ' + JSON.stringify(event) + '\n\n')
					})
					if (!unsubscribe) {
						res.end('event: reset\ndata: {}\n\n')
						return
					}
					const heartbeat = setInterval(() => res.write(': heartbeat\n\n'), 15000)
					res.on('close', () => { clearInterval(heartbeat); unsubscribe() })
					return
				}
				try {
					let raw = ''
					if (req.method === 'POST') for await (const chunk of req) raw += chunk
					const body: unknown = raw ? JSON.parse(raw) : undefined
					const result = api.handle(req.method ?? 'GET', url, body)
					if (url.pathname === '/api/ops/agent/chat' && req.headers.accept === 'application/x-ndjson' && result.status === 200) {
						const payload = result.json
						res.writeHead(200, { 'Content-Type': 'application/x-ndjson' })
						if (payload && typeof payload === 'object' && 'reply' in payload && typeof payload.reply === 'string') {
							res.write(JSON.stringify({ type: 'text', text: payload.reply.slice(0, 25) }) + '\n')
						}
						res.end(JSON.stringify({ type: 'done', data: payload }) + '\n')
						return
					}
					res.writeHead(result.status, { 'Content-Type': 'application/json' })
					res.end(result.json === undefined ? undefined : JSON.stringify(result.json))
				} catch {
					res.writeHead(400, { 'Content-Type': 'application/json' })
					res.end(JSON.stringify({ error: { code: 'fixture_request', message: 'Invalid fixture request.' } }))
				}
			})
		},
	}
}
