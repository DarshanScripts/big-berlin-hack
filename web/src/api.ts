import type { ZodType } from 'zod'
import type { StaffAction } from './contracts'
import { actionReceipt, callPage, callReceipt, callerContextSummary, casePage, caseProposalsResponse, guestCase, opsCase, opsMetrics, phoneCode, turnReceipt } from './contracts'

export class ApiError extends Error {
	readonly status: number
	constructor(status: number, message: string) {
		super(message)
		this.status = status
	}
}

export async function request<T>(path: string, schema: ZodType<T>, body?: object): Promise<T> {
	const response = await fetch(path, {
		credentials: 'same-origin',
		...(body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
	})
	const payload: unknown = response.status === 204 ? undefined : await response.json().catch(() => undefined)
	if (!response.ok) {
		const detail = payload && typeof payload === 'object' && 'error' in payload ? payload.error : undefined
		const message = detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string'
			? detail.message : response.status === 401 ? 'Open your enrollment link to sign in.' : 'Request failed. Try again.'
		throw new ApiError(response.status, message)
	}
	const result = schema.safeParse(payload)
	if (!result.success) throw new Error('Support returned an unexpected response.')
	return result.data
}

const casePath = (caseId: string) => '/api/guest/cases/' + encodeURIComponent(caseId)
export const guestApi = {
	create: (body: { requestId: string; issueType: string; text: string }) => request('/api/guest/cases', guestCase, body),
	get: (caseId: string) => request(casePath(caseId), guestCase),
	turn: (caseId: string, body: { requestId: string; text: string }) => request(casePath(caseId) + '/turns', turnReceipt, body),
	phone: (caseId?: string) => request('/api/guest/phone-code', phoneCode, caseId ? { caseId } : {}),
}

export const opsCasePath = (id: string) => '/api/ops/cases/' + encodeURIComponent(id)
const opsCallPath = (id: string) => '/api/ops/calls/' + encodeURIComponent(id)
type Versioned = { requestId: string; expectedVersion: number }

export const opsApi = {
	createCase: (body: { requestId: string; unitId: string; ticket: Extract<StaffAction, { type: 'create_work' }>['data'] }) =>
		request('/api/ops/cases', opsCase, body),
	cases: (cursor?: string) => request('/api/ops/cases?' + new URLSearchParams(cursor ? { cursor } : {}), casePage),
	calls: (mode?: 'handoff_pending', cursor?: string) => request('/api/ops/calls?' + new URLSearchParams({
		...(mode && { mode }), ...(cursor && { cursor }),
	}), callPage),
	get: (id: string) => request(opsCasePath(id), opsCase),
	context: (id: string) => request(opsCasePath(id) + '/context', callerContextSummary),
	accept: (id: string, body: Versioned & { allowLiveAssist: boolean }) => request(opsCallPath(id) + '/accept', callReceipt, body),
	pause: (id: string, body: Versioned) => request(opsCallPath(id) + '/pause-assist', callReceipt, body),
	action: (id: string, body: StaffAction & Versioned) => request(opsCasePath(id) + '/actions', actionReceipt, body),
	proposals: (id: string, forceRefresh = false, instruction?: string) => request(opsCasePath(id) + '/proposals', caseProposalsResponse, { forceRefresh, instruction }),
	metrics: () => request('/api/ops/metrics', opsMetrics),
}
