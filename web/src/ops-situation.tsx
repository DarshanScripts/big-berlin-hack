import { useCallback } from 'react'
import { request } from './api'
import { CaseTimeline } from './case-timeline'
import { formatTime, usePoll } from './hooks'
import { clusters, situationSchema } from './ops-data'
import { PageTitle } from './shared'

export function OpsSituation({ id }: { id: string }) {
	const load = useCallback(() => request('/api/ops/situations/' + encodeURIComponent(id), situationSchema), [id])
	const { data, error } = usePoll(load, 5000)
	const group = clusters.find(item => item.id === data?.cluster)
	const tone = data?.urgency === 'critical' ? 'critical' : data?.urgency === 'resolved' ? 'completed-latest' : 'assigned'
	return <>
		<a className="back" href="/ops">Back to overview</a>
		<PageTitle>{data?.title ?? 'Case stream'}</PageTitle>
		{error && <p role="alert">{error}</p>}
		{data ? <>
			<div className="case-meta">
				<span className="cluster-tag" data-cluster={data.cluster}>{group?.label}</span>
				<span>{data.id}</span>
				{data.units.length > 0 && <span>{data.units.join(', ')}</span>}
				{data.liveCaseIds && data.liveCaseIds.length > 0 && <span className="tone-pill" data-tone="assigned">
					{data.liveCaseIds.length} active {data.liveCaseIds.length === 1 ? 'case' : 'cases'}
				</span>}
			</div>
			<CaseTimeline
				events={data.events}
				scopeId={data.id}
				title={data.title}
				context={<div className="voice-studio-stack">
					<section className="card voice-studio-card">
						<div className="voice-studio-head">
							<span className={'voice-orb' + (data.urgency === 'critical' ? ' pulsing' : '')} aria-hidden="true" />
							<div>
								<h2>Voice agent copilot</h2>
								<p className="muted">
									{data.briefSource === 'llm' ? 'Live Gemini synthesis' : 'Live record synthesis'} · {formatTime(data.snapshotAt)}
								</p>
							</div>
						</div>
						{data.urgency && <div className="studio-status-row">
							<span className="tone-pill" data-tone={tone}>
								{data.urgency === 'critical' ? 'Needs urgent attention' : data.urgency === 'resolved' ? 'Resolved' : 'Active tracking'}
							</span>
						</div>}
						<p className="studio-brief">{data.brief}</p>
						{data.nextAction && <div className="studio-action-block">
							<span className="studio-action-label">Recommended next step</span>
							<p>{data.nextAction}</p>
						</div>}
						<div className="studio-links">
							{data.liveCaseIds?.map(cid => <a key={cid} className="button" href={'/ops/cases/' + encodeURIComponent(cid)}>Open live case</a>)}
							<a className={data.liveCaseIds?.length ? 'button secondary' : 'button'} href="/ops/queue">Open handoff queue</a>
						</div>
					</section>
				</div>}
			/>
		</> : !error && <p role="status">Synthesizing live timeline…</p>}
	</>
}
