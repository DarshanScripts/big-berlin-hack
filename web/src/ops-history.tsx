import { useEffect, useState } from 'react'
import { z } from 'zod'
import { request } from './api'
import { errorText } from './hooks'
import { PageTitle } from './shared'

const counts = z.object({ repairs: z.number().int(), cleanings: z.number().int(), messages: z.number().int() })
const history = z.object({
	months: z.array(counts.extend({ month: z.string() })),
	groups: z.array(counts.extend({ unitId: z.string() })),
	reservations: z.number().int(),
})
type History = z.infer<typeof history>
const metrics = [
	{ key: 'repairs', label: 'Finished repairs' },
	{ key: 'cleanings', label: 'Finished cleanings' },
	{ key: 'messages', label: 'Messages' },
] as const

function Timeline({ rows }: { rows: History['months'] }) {
	const [metric, setMetric] = useState<(typeof metrics)[number]['key']>('repairs')
	const max = Math.max(1, ...rows.map(row => row[metric]))
	const label = metrics.find(item => item.key === metric)?.label ?? 'Count'
	return <section className="card history-card">
		<h2>Activity timeline</h2>
		<div className="history-controls" aria-label="Activity series">
			{metrics.map(item => <button key={item.key} type="button" aria-pressed={item.key === metric}
				onClick={() => setMetric(item.key)}>{item.label}</button>)}
		</div>
		<table className="history-timeline">
			<caption>{label} per month</caption>
			<thead><tr><th scope="col">Month</th><th scope="col">Count</th></tr></thead>
			<tbody>{rows.map(row => <tr key={row.month}>
				<th scope="row">{row.month}</th>
				<td><div className="history-count"><div className="history-bar" aria-hidden="true"><span style={{ width: row[metric] / max * 100 + '%' }} /></div>{row[metric]}</div></td>
			</tr>)}</tbody>
		</table>
	</section>
}

function UnitPlot({ groups }: { groups: History['groups'] }) {
	const [selected, setSelected] = useState('')
	const maxMessages = Math.max(1, ...groups.map(group => group.messages))
	const maxRepairs = Math.max(1, ...groups.map(group => group.repairs))
	const messagesPerColumn = Math.ceil((maxMessages + 1) / 6)
	const repairsPerRow = Math.ceil((maxRepairs + 1) / 5)
	const lastColumn = Math.max(1, Math.floor(maxMessages / messagesPerColumn))
	const lastRow = Math.max(1, Math.floor(maxRepairs / repairsPerRow))
	const points = new Map<string, { column: number; row: number; units: History['groups'] }>()
	for (const unit of groups) {
		const column = Math.floor(unit.messages / messagesPerColumn)
		const row = Math.floor(unit.repairs / repairsPerRow)
		const key = column + ':' + row
		const point = points.get(key)
		if (point) point.units.push(unit)
		else points.set(key, { column, row, units: [unit] })
	}
	return <section className="card history-card">
		<h2>Units by messages and repairs</h2>
		<p>Select a point to see the units in that range and their exact counts.</p>
		<p className="history-axis">Finished repairs (0 to {maxRepairs})</p>
		<div className="history-plot" role="group" aria-label="Unit plot: messages on the horizontal axis, finished repairs on the vertical axis">
			{Array.from(points, ([key, { column, row, units }]) => {
				const messages = column * messagesPerColumn
				const repairs = row * repairsPerRow
				const messagesEnd = Math.min(maxMessages, messages + messagesPerColumn - 1)
				const repairsEnd = Math.min(maxRepairs, repairs + repairsPerRow - 1)
				return <button key={key} type="button" aria-pressed={selected === key}
					aria-label={`${units.length} units, ${messages} to ${messagesEnd} messages, ${repairs} to ${repairsEnd} repairs`}
					style={{ left: 7 + 86 * column / lastColumn + '%', bottom: 8 + 84 * row / lastRow + '%' }}
					onClick={() => setSelected(key)}>{units.length}</button>
			})}
		</div>
		<p className="history-axis">Messages (0 to {maxMessages})</p>
		<ul className="records" aria-live="polite">
			{points.get(selected)?.units.map(unit => <li key={unit.unitId}>{unit.unitId} · {unit.messages} messages · {unit.repairs} repairs</li>)}
		</ul>
	</section>
}

export function OpsHistory() {
	const [data, setData] = useState<History>()
	const [error, setError] = useState('')
	useEffect(() => {
		let active = true
		request('/api/ops/history', history).then(value => { if (active) setData(value) })
			.catch(value => { if (active) setError(errorText(value)) })
		return () => { active = false }
	}, [])
	return <>
		<a className="back" href="/ops">Back to queues</a>
		<PageTitle>Arbio activity</PageTitle>
		<p>Imported Arbio challenge data. Activity reflects the dataset snapshot.</p>
		{error ? <p role="alert">{error}</p> : data ? data.months.length ? <>
			<p><strong>{data.reservations}</strong> imported reservations · <strong>{data.groups.length}</strong> units with activity</p>
			<div className="desk-grid history-grid">
				<Timeline rows={data.months} />
				<UnitPlot groups={data.groups} />
			</div>
		</> : <p>No activity has been imported for this organization.</p> : <p role="status">Loading activity…</p>}
	</>
}
