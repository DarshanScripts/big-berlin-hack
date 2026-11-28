import { useState } from 'react'
import { z } from 'zod'
import { opsApi, request } from './api'
import { formatTime, usePoll } from './hooks'
import { PageTitle } from './shared'
import { cluster, clusters, situationRow } from './ops-data'
import type { Cluster } from './ops-data'

type BoardItem = {
	id: string
	title: string
	cluster: Cluster
	context: string
	status: string
	href: string
	when: string | null
	source: 'Scenario' | 'Case'
}

const getSituations = () => import.meta.env.MODE === 'fixtures'
	? Promise.resolve([])
	: request('/api/ops/situations', z.array(situationRow))
const getCases = () => opsApi.cases()

export function OpsBoard() {
	const situations = usePoll(getSituations, 30000)
	const cases = usePoll(getCases, 5000)
	const [filter, setFilter] = useState<Cluster | 'all'>('all')
	const items: BoardItem[] = [
		...(cases.data?.items ?? []).map(item => ({
			id: item.caseId, title: item.playbookId === 'S09' ? 'Internet connectivity' : item.playbookId === 'S01' ? 'Heating repair' : 'Guest report',
			cluster: item.playbookId === 'S09' || item.playbookId === 'S01' ? 'repairs' as const : 'stay' as const,
			context: item.ownerTeam, status: item.status, when: item.nextUpdateAt, source: 'Case' as const,
			href: '/ops/cases/' + encodeURIComponent(item.caseId),
		})),
		...(situations.data ?? []).map(item => ({
			id: item.id, title: item.title, cluster: item.cluster, context: item.units.join(', '),
			status: 'Snapshot', when: item.snapshotAt, source: 'Scenario' as const,
			href: '/ops/situations/' + encodeURIComponent(item.id),
		})),
	]
	const visible = items.filter(item => filter === 'all' || item.cluster === filter)
	const error = cases.error || situations.error

	return <>
		<div className="ops-page-header">
			<PageTitle focus={false}>Case overview</PageTitle>
			<nav aria-label="Staff views"><a className="text-link" href="/ops/queue">Case queue & handoffs</a></nav>
		</div>
		{error && <p className="card" role="alert">{error}</p>}
		{!items.length && !error && (!cases.data || !situations.data) && <p role="status">Loading cases and scenarios…</p>}
		{(items.length > 0 || Boolean(cases.data && situations.data)) && <>
			<div className="kpi-strip" aria-label="Workspace summary">
				<div className="kpi-card">
					<span className="kpi-label">Active cases</span>
					<strong className="kpi-value">{cases.data?.items.length ?? 0}</strong>
				</div>
				<div className="kpi-card">
					<span className="kpi-label">Imported scenarios</span>
					<strong className="kpi-value">{situations.data?.length ?? 0}</strong>
				</div>
				<div className="kpi-card">
					<span className="kpi-label">Repairs & utilities</span>
					<strong className="kpi-value">{items.filter(item => item.cluster === 'repairs').length}</strong>
				</div>
				<div className="kpi-card">
					<span className="kpi-label">Visible rows</span>
					<strong className="kpi-value">{visible.length}</strong>
				</div>
			</div>
			<section className="card cluster-panel" aria-labelledby="cluster-title">
				<div className="section-heading">
					<h2 id="cluster-title">Issue clusters</h2>
					<span>{items.length} cases and scenarios</span>
				</div>
				<div className="cluster-grid">
					{clusters.map(group => {
						const members = items.filter(item => item.cluster === group.id)
						return <section className="cluster-quadrant" data-cluster={group.id} key={group.id} aria-label={group.label}>
							<button type="button" className="cluster-filter" aria-pressed={filter === group.id}
								onClick={() => setFilter(current => current === group.id ? 'all' : group.id)}>
								<span className="cluster-symbol" aria-hidden="true">{group.shape}</span>
								<span>{group.label}</span><span className="cluster-number">{members.length}</span>
							</button>
							<div className="cluster-points">
								{members.map(item => <a key={item.id} href={item.href} className="cluster-point"
									title={item.title} aria-label={item.source === 'Scenario' ? item.id + ' ' + item.title : item.title}>
									<span aria-hidden="true">{group.shape}</span>{item.source === 'Scenario' && <small aria-hidden="true">{item.id}</small>}
								</a>)}
							</div>
						</section>
					})}
				</div>
			</section>
			<section className="card" aria-labelledby="case-table-title">
				<div className="section-heading">
					<h2 id="case-table-title">Cases and scenarios</h2>
					<label className="chart-control">Issue type<select value={filter} onChange={event => {
						const result = cluster.safeParse(event.target.value)
						setFilter(result.success ? result.data : 'all')
					}}>
						<option value="all">All issues</option>
						{clusters.map(group => <option key={group.id} value={group.id}>{group.label}</option>)}
					</select></label>
				</div>
				<div className="ops-table-scroll">
					<table className="ops-table">
						<thead><tr><th scope="col">Case</th><th scope="col">Issue type</th><th scope="col">Unit or team</th><th scope="col">Status</th><th scope="col">Next update or snapshot</th></tr></thead>
						<tbody>{visible.map(item => <tr key={item.id}>
							<th scope="row"><a href={item.href}>{item.title}</a><small>{item.source === 'Scenario' ? item.id + ' · Imported scenario' : 'Case record'}</small></th>
							<td><span className="cluster-tag" data-cluster={item.cluster}>{clusters.find(group => group.id === item.cluster)?.label}</span></td>
							<td>{item.context || '—'}</td><td><span className={'badge ' + item.status}>{item.status}</span></td>
							<td>{item.when ? formatTime(item.when) : '—'}</td>
						</tr>)}</tbody>
					</table>
				</div>
				{!visible.length && <p role="status">No records in this issue group.</p>}
			</section>
		</>}
	</>
}
