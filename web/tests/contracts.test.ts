import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createFixtureApi } from '../fixtures/api.ts'
import { callPage, callerContextSummary, caseProposalsResponse, guestCase, opsCase, staffEvent, turnReceipt } from '../src/contracts.ts'
import { mergeSegment } from '../src/transcript.ts'
import type { StaffEvent } from '../src/contracts.ts'

test('S09 guest projection stays private and closes only after confirmation', () => {
	const fixture = createFixtureApi()
	const send = (method: string, path: string, body?: object) => fixture.handle(method, new URL(path, 'http://fixture.local'), body)
	const report = { requestId: 'report', issueType: 'internet', text: 'Internet went down. I already rebooted.' }
	const created = send('POST', '/api/guest/cases', report)
	assert.equal(created.status, 201)
	const item = guestCase.parse(created.json)
	assert.deepEqual(Object.keys(created.json ?? {}).sort(), ['caseId', 'messages', 'nextUpdateAt', 'ownerTeam', 'status'])
	assert.equal(item.status, 'waiting')
	assert.match(item.messages[1].text, /FRITZ!Box 5590 Fiber/)
	assert.deepEqual(send('POST', '/api/guest/cases', report), created)
	const path = '/api/guest/cases/' + item.caseId
	send('POST', path + '/turns', { requestId: 'deadline', text: 'I found a workaround for the meeting.' })
	assert.equal(guestCase.parse(send('GET', path).json).status, 'waiting')
	const reply = { requestId: 'confirm', text: 'Internet is working again.' }
	assert.ok(turnReceipt.parse(send('POST', path + '/turns', reply).json))
	const closed = guestCase.parse(send('GET', path).json)
	assert.equal(closed.status, 'closed')
	assert.match(closed.messages.at(-1)?.text ?? '', /confirmed your connection/)
	assert.deepEqual(send('POST', path + '/turns', { ...reply, text: 'Different text.' }).status, 409)
})

test('S01 resumes private final captions and keeps work waiting after takeover', async () => {
	const fixture = createFixtureApi()
	const send = (method: string, path: string, body?: object) => fixture.handle(method, new URL(path, 'http://fixture.local'), body)
	const events: StaffEvent[] = []
	const suggestion = Promise.withResolvers<void>()
	const unsubscribe = fixture.subscribe('case-s01', undefined, event => {
		events.push(staffEvent.parse(event))
		if (event.type === 'suggestion.updated') suggestion.resolve()
	})
	const accepted = send('POST', '/api/ops/calls/call-s01/accept', { requestId: 'accept', expectedVersion: 7, allowLiveAssist: true })
	assert.equal(accepted.status, 202)
	await suggestion.promise
	unsubscribe?.()
	const segments = events.flatMap(event => event.type === 'transcript.segment' ? [event.data] : [])
	const captions = segments.reduce(mergeSegment, [])
	assert.deepEqual(captions.map(caption => caption.speaker), ['caller', 'staff'])
	assert.ok(captions.every(caption => caption.isFinal))
	assert.deepEqual(mergeSegment(captions, segments[0]), captions)
	const reply = events.find(event => event.type === 'suggestion.updated')
	assert.ok(reply?.type === 'suggestion.updated' && reply.data.evidenceIds.length)
	const cursor = events.find(event => event.type === 'call.state')?.eventId
	assert.ok(cursor)
	const replay: StaffEvent[] = []
	fixture.subscribe('case-s01', cursor, event => replay.push(event))?.()
	assert.ok(replay.some(event => event.type === 'transcript.segment'))
	assert.ok(replay.every(event => event.eventId && (event.type !== 'transcript.segment' || event.data.isFinal)))
	assert.equal(fixture.subscribe('case-s01', 'expired', () => {}), undefined)
	const path = '/api/ops/cases/case-s01'
	const current = opsCase.parse(send('GET', path).json)
	assert.equal(current.replyOwner, 'staff')
	const work = current.workItems[0]
	const body = {
		requestId: 'work', type: 'update_work',
		data: { workId: work.workId, status: 'waiting', ownerTeam: work.ownerTeam, dueAt: work.dueAt, evidenceIds: [] },
	}
	assert.equal(send('POST', path + '/actions', { ...body, expectedVersion: current.version - 1 }).status, 409)
	assert.equal(send('POST', path + '/actions', { ...body, expectedVersion: current.version }).status, 202)
	const waiting = opsCase.parse(send('GET', path).json)
	assert.equal(waiting.status, 'open')
	assert.equal(waiting.workItems[0].status, 'waiting')
	assert.equal(send('GET', '/api/guest/cases/case-s01').status, 404)
})

test('S01 AI action proposals parse cleanly and execute against case actions', () => {
	const fixture = createFixtureApi()
	const send = (method: string, path: string, body?: object) => fixture.handle(method, new URL(path, 'http://fixture.local'), body)
	const path = '/api/ops/cases/case-s01'
	const res = send('POST', path + '/proposals', { forceRefresh: false })
	assert.equal(res.status, 200)
	const parsed = caseProposalsResponse.parse(res.json)
	assert.ok(parsed.proposals.length >= 3)
	for (const [index, proposal] of parsed.proposals.entries()) {
		const current = opsCase.parse(send('GET', path).json)
		const exec = send('POST', path + '/actions', {
			requestId: 'prop-test-' + index,
			expectedVersion: current.version,
			type: proposal.actionType,
			data: proposal.data,
		})
		assert.equal(exec.status, 202)
	}
	const ctxRes = send('GET', path + '/context')
	assert.equal(ctxRes.status, 200)
	const ctx = callerContextSummary.parse(ctxRes.json)
	assert.ok(ctx.guestName && ctx.unitName && ctx.alreadyCovered.length > 0)
	const callsRes = send('GET', '/api/ops/calls?mode=handoff_pending')
	assert.equal(callsRes.status, 200)
	const parsedCalls = callPage.parse(callsRes.json)
	assert.ok(parsedCalls.items[0]?.callerContext?.guestName)
})
