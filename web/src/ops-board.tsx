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
	liveCount: number
	urgency: number
	priority: number
}

const getSituations = () => import.meta.env.MODE === 'fixtures'
	? Promise.resolve([])
	: request('/api/ops/situations', z.array(situationRow))
const getCases = () => opsApi.cases()

function fallbackCaseTitle(playbookId?: string): string {
	if (playbookId === 'S01') return 'Heating repair'
	if (playbookId === 'S09') return 'Internet connectivity'
	return 'Guest report'
}

function layoutMatrixNodes(items: BoardItem[]) {
	const pts = items.map(item => ({
		item,
		x: Math.max(9, Math.min(89, item.priority)),
		y: Math.max(11, Math.min(87, 100 - item.urgency)),
	}))
	for (let iter = 0; iter < 18; iter++) {
		for (let i = 0; i < pts.length; i++) {
			for (let j = i + 1; j < pts.length; j++) {
				const dx = pts[j].x - pts[i].x
				const dy = pts[j].y - pts[i].y
				if (Math.abs(dx) < 12 && Math.abs(dy) < 8.5) {
					const pushX = dx === 0 ? (i % 2 === 0 ? 1.8 : -1.8) : Math.sign(dx) * (12 - Math.abs(dx)) * 0.28
					const pushY = dy === 0 ? (j % 2 === 0 ? 1.4 : -1.4) : Math.sign(dy) * (8.5 - Math.abs(dy)) * 0.34
					pts[i].x = Math.max(9, Math.min(89, pts[i].x - pushX))
					pts[j].x = Math.max(9, Math.min(89, pts[j].x + pushX))
					pts[i].y = Math.max(11, Math.min(87, pts[i].y - pushY))
					pts[j].y = Math.max(11, Math.min(87, pts[j].y + pushY))
				}
			}
		}
	}
	return pts
}

export function OpsBoard() {
	const situations = usePoll(getSituations, 10000)
	const cases = usePoll(getCases, 5000)
	const [filter, setFilter] = useState<Cluster | 'all'>('all')
	const items: BoardItem[] = [
		...(cases.data?.items ?? []).map(item => ({
			id: item.caseId,
			title: item.title ?? fallbackCaseTitle(item.playbookId),
			cluster: item.cluster ?? (item.playbookId === 'S09' || item.playbookId === 'S01' ? 'repairs' as const : 'stay' as const),
			context: item.ownerTeam,
			status: item.status,
			when: item.nextUpdateAt,
			source: 'Case' as const,
			href: '/ops/cases/' + encodeURIComponent(item.caseId),
			liveCount: 1,
			urgency: item.urgencyScore ?? 84,
			priority: item.priorityScore ?? 78,
		})),
		...(situations.data ?? []).map(item => ({
			id: item.id,
			title: item.title,
			cluster: item.cluster,
			context: item.units.join(', '),
			status: (item.liveCaseCount ?? 0) > 0 ? 'Live' : 'Synced',
			when: item.snapshotAt,
			source: 'Scenario' as const,
			href: '/ops/situations/' + encodeURIComponent(item.id),
			liveCount: item.liveCaseCount ?? 0,
			urgency: item.urgencyScore ?? 50,
			priority: item.priorityScore ?? 50,
		})),
	]
	const visible = items.filter(item => filter === 'all' || item.cluster === filter)
	const error = cases.error || situations.error

	return <div className="overview-cockpit">
		<div className="cockpit-bar">
			<div className="cockpit-bar-left">
				<PageTitle focus={false}>Case overview</PageTitle>
				<div className="filter-pills" role="group" aria-label="Filter by issue cluster">
					<button type="button" className={filter === 'all' ? 'chip-btn active' : 'chip-btn'} onClick={() => setFilter('all')}>All ({items.length})</button>
					{clusters.map(group => {
						const count = items.filter(i => i.cluster === group.id).length
						return <button key={group.id} type="button" className={filter === group.id ? 'chip-btn active' : 'chip-btn'}
							data-cluster={group.id}
							onClick={() => setFilter(cur => cur === group.id ? 'all' : group.id)}>
							<span aria-hidden="true">{group.shape}</span> {group.label.split(' ')[0]} ({count})
						</button>
					})}
				</div>
			</div>
			<nav aria-label="Staff views"><a className="text-link" href="/ops/queue">Case queue & handoffs</a></nav>
		</div>

		{error && <p className="m-sheet" role="alert">{error}</p>}
		{!items.length && !error && (!cases.data || !situations.data) && <p role="status">Loading cases and feeds…</p>}

		{(items.length > 0 || Boolean(cases.data && situations.data)) && <div className="overview-split">
			<section className="m-sheet matrix-sheet" aria-labelledby="cluster-title">
				<div className="sheet-bar">
					<h2 id="cluster-title">Issue clusters · Priority & urgency</h2>
					<span className="muted">Click any node to open timeline</span>
				</div>
				<div className="priority-matrix" role="group" aria-label="Cases plotted by urgency and priority">
					<div className="matrix-axis-x" aria-hidden="true" />
					<div className="matrix-axis-y" aria-hidden="true" />
					<span className="matrix-label-y">Urgency ↑</span>
					<span className="matrix-label-x">Priority →</span>
					<span className="quad-tag q-tl">Urgent</span>
					<span className="quad-tag q-tr">Immediate</span>
					<span className="quad-tag q-bl">Routine</span>
					<span className="quad-tag q-br">Schedule</span>
					{layoutMatrixNodes(visible).map(({ item, x: left, y: top }) => {
						const shape = clusters.find(g => g.id === item.cluster)?.shape ?? '●'
						return <a key={item.id} href={item.href} className="matrix-node"
							data-cluster={item.cluster}
							data-live={item.source === 'Case' || item.liveCount > 0 ? 'true' : undefined}
							style={{ left: left + '%', top: top + '%' }}
							title={`${item.title} · Urgency ${item.urgency} / Priority ${item.priority}`}
							aria-label={item.source === 'Scenario' ? item.id + ' ' + item.title : item.title}>
							<span className="matrix-shape" aria-hidden="true">{shape}</span>
							<strong>{item.source === 'Scenario' ? item.id : item.title.split(' ').slice(0, 2).join(' ')}</strong>
						</a>
					})}
				</div>
			</section>

			<section className="m-sheet list-sheet" aria-labelledby="case-table-title">
				<div className="sheet-bar">
					<h2 id="case-table-title">Cases and scenarios</h2>
					<label className="inline-select">
						<span className="sr-only">Issue type</span>
						<select value={filter} aria-label="Issue type" onChange={event => {
							const result = cluster.safeParse(event.target.value)
							setFilter(result.success ? result.data : 'all')
						}}>
							<option value="all">All issues</option>
							{clusters.map(group => <option key={group.id} value={group.id}>{group.label}</option>)}
						</select>
					</label>
				</div>
				<div className="list-scroll">
					<table className="ops-table">
						<thead><tr><th scope="col">Case</th><th scope="col">Type</th><th scope="col">Unit / Team</th><th scope="col">Status</th></tr></thead>
						<tbody>{visible.map(item => <tr key={item.id}>
							<th scope="row">
								<a href={item.href}>{item.title}</a>
								<small>{item.source === 'Scenario' ? item.id : 'Live case'}{item.when ? ' · ' + formatTime(item.when) : ''}</small>
							</th>
							<td><span className="cluster-tag" data-cluster={item.cluster}>{clusters.find(group => group.id === item.cluster)?.label.split(' ')[0]}</span></td>
							<td className="unit-cell">{item.context || '—'}</td>
							<td><span className={'badge ' + item.status.toLowerCase()}>{item.status}</span></td>
						</tr>)}</tbody>
					</table>
				</div>
				{!visible.length && <p role="status">No records in this issue group.</p>}
			</section>
		</div>}
	</div>
}
