import { useCallback, useState } from 'react'
import { request } from './api'
import { CaseTimeline } from './case-timeline'
import { CopilotRail } from './copilot-rail'
import { formatTime, usePoll } from './hooks'
import { clusters, situationSchema } from './ops-data'
import { PageTitle } from './shared'

export function OpsSituation({ id }: { id: string }) {
	const load = useCallback(() => request('/api/ops/situations/' + encodeURIComponent(id), situationSchema), [id])
	const { data, error, refresh } = usePoll(load, 5000)
	const [promptSeed, setPromptSeed] = useState<string>()
	const group = clusters.find(item => item.id === data?.cluster)
	const tone = data?.urgency === 'critical' ? 'critical' : data?.urgency === 'resolved' ? 'completed-latest' : 'assigned'

	async function handleQuickAction(payload: { kind: 'ticket' | 'email'; title: string; detail: string; etaHours: number }) {
		if (!data) return
		const eta = new Date(Date.now() + payload.etaHours * 3600 * 1000).toISOString()
		const text = payload.kind === 'ticket'
			? `${payload.detail} · Expected completion: ${eta.slice(0, 16).replace('T', ' ')} UTC`
			: payload.detail
		const res = await fetch('/api/ops/feeds/ingest', {
			method: 'POST',
			credentials: 'same-origin',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({
				kind: payload.kind === 'ticket' ? 'repair' : 'message',
				unitId: data.units[0] ?? data.id,
				channel: payload.kind === 'email' ? 'email' : 'repair',
				title: payload.title,
				text,
			}),
		})
		if (!res.ok) throw new Error('Ingest failed')
		await refresh()
	}

	return <div className="detail-cockpit">
		<div className="cockpit-bar">
			<div className="cockpit-bar-left">
				<a className="back" href="/ops">← Overview</a>
				<PageTitle>{data?.title ?? 'Case stream'}</PageTitle>
				{data && <>
					<span className="cluster-tag" data-cluster={data.cluster}>{group?.label}</span>
					<span className="meta-pill">{data.id} · {data.units.join(', ')}</span>
				</>}
			</div>
			<div className="cockpit-bar-right">
				{data?.liveCaseIds?.map(cid => <a key={cid} className="button compact-btn" href={'/ops/cases/' + encodeURIComponent(cid)}>Open live case</a>)}
				<a className="button secondary compact-btn" href="/ops/queue">Queue</a>
			</div>
		</div>
		{error && <p role="alert">{error}</p>}
		{data ? <CaseTimeline
			events={data.events}
			scopeId={data.id}
			title={data.title}
			onAskCopilot={q => setPromptSeed(q)}
			context={<CopilotRail
				scopeType="situation"
				scopeId={data.id}
				title="Arbio Copilot"
				subtitle={data.briefSource === 'llm' ? 'Pre-rendered Gemini + ClickHouse RAG' : 'Live record RAG'}
				activeVoice={data.urgency === 'critical'}
				promptSeed={promptSeed}
				onPromptConsumed={() => setPromptSeed(undefined)}
				onQuickAction={handleQuickAction}
				topContent={<div className="copilot-brief-card">
					<div className="brief-meta-row">
						<span className="tone-dot" data-tone={tone}>
							{data.urgency === 'critical' ? 'Urgent' : data.urgency === 'resolved' ? 'Resolved' : 'Active'}
						</span>
						<span className="muted">{formatTime(data.snapshotAt)}</span>
					</div>
					<p className="studio-brief">{data.brief}</p>
					{data.nextAction && <div className="studio-action-block">
						<span className="studio-action-label">Recommended next step</span>
						<p>{data.nextAction}</p>
					</div>}
				</div>}
			/>}
		/> : !error && <p role="status">Loading pre-rendered timeline…</p>}
	</div>
}
