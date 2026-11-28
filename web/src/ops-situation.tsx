import { useCallback } from 'react'
import { request } from './api'
import { CaseTimeline } from './case-timeline'
import { formatTime, usePoll } from './hooks'
import { clusters, situationSchema } from './ops-data'
import { PageTitle } from './shared'

export function OpsSituation({ id }: { id: string }) {
	const load = useCallback(() => request('/api/ops/situations/' + encodeURIComponent(id), situationSchema), [id])
	const { data, error } = usePoll(load, 30000)
	const group = clusters.find(item => item.id === data?.cluster)
	return <>
		<a className="back" href="/ops">Back to overview</a>
		<PageTitle>{data?.title ?? 'Scenario timeline'}</PageTitle>
		{error && <p role="alert">{error}</p>}
		{data ? <>
			<div className="case-meta">
				<span className="cluster-tag" data-cluster={data.cluster}>{group?.label}</span>
				<span>{data.id} · Imported scenario</span>
				{data.units.length > 0 && <span>{data.units.join(', ')}</span>}
			</div>
			<CaseTimeline events={data.events} context={<section className="card">
				<h2>Scenario brief</h2>
				<p>{data.brief}</p>
				<p className="muted">Snapshot · {formatTime(data.snapshotAt)}</p>
			</section>} />
		</> : !error && <p role="status">Loading scenario…</p>}
	</>
}
