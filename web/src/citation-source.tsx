import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { request, opsCasePath } from './api'
import type { OpsCase } from './contracts'
import { citationDocumentSchema } from './ops-data'
import type { CitationDocument } from './ops-data'
import './citation-source.css'

type Citation = {
	sourceType?: string
	label: string
	excerpt?: string
	occurredAt?: string | null
	document?: CitationDocument | null
	evidence?: { caseId: string; id: string }
}

export function EvidenceCitationSource({ caseId, id, records = [] }: {
	caseId: string; id: string; records?: OpsCase['evidence']
}) {
	const record = records.find(item => item.evidenceId === id)
	return <CitationSource citation={{ label: record?.sourceRecordId ?? id, excerpt: record?.excerpt, evidence: { caseId, id } }} />
}

function markedText({ text, passages }: CitationDocument) {
	const ranges = passages.flatMap(passage => {
		const start = passage ? text.indexOf(passage) : -1
		return start < 0 ? [] : [{ start, end: start + passage.length }]
	}).sort((a, b) => a.start - b.start || b.end - a.end)
	const parts = []
	let cursor = 0
	for (const { start, end } of ranges) {
		if (end <= cursor) continue
		if (start > cursor) parts.push(text.slice(cursor, start))
		parts.push(<mark key={Math.max(start, cursor)}>{text.slice(Math.max(start, cursor), end)}</mark>)
		cursor = end
	}
	parts.push(text.slice(cursor))
	return parts
}

export function CitationSource({ citation, className = '' }: { citation: Citation; className?: string }) {
	const titleId = useId()
	const dialog = useRef<HTMLDialogElement>(null)
	const body = useRef<HTMLDivElement>(null)
	const generation = useRef(0)
	const [document, setDocument] = useState<CitationDocument>()
	const [loading, setLoading] = useState(false)
	const [failed, setFailed] = useState(false)

	async function open() {
		const version = ++generation.current
		setFailed(false)
		const excerpt = citation.excerpt ?? ''
		const fallback = excerpt ? { text: excerpt, passages: [excerpt], excerptOnly: true } : undefined
		setDocument(citation.document ?? fallback)
		setLoading(Boolean(citation.evidence))
		dialog.current?.showModal()
		if (!citation.evidence) return
		try {
			const { caseId, id } = citation.evidence
			const source = await request(opsCasePath(caseId) + '/evidence/' + encodeURIComponent(id) + '/source', citationDocumentSchema)
			if (version === generation.current) setDocument(source)
		} catch {
			if (version === generation.current) setFailed(true)
		} finally {
			if (version === generation.current) setLoading(false)
		}
	}

	useEffect(() => {
		const viewport = body.current
		const match = viewport?.querySelector('mark')
		if (!viewport || !match || loading) return
		const frame = requestAnimationFrame(() => {
			const top = match.getBoundingClientRect().top - viewport.getBoundingClientRect().top + viewport.scrollTop
			viewport.scrollTo({
				top: Math.max(0, top - viewport.clientHeight / 3),
				behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
			})
		})
		return () => cancelAnimationFrame(frame)
	}, [document, loading])

	return <>
		<button type="button" className={`citation-source-link ${className}`} onClick={() => void open()}>{citation.label}</button>
		<dialog className="citation-dialog" ref={dialog} aria-labelledby={titleId}
			onClose={() => { generation.current++; if (body.current) body.current.scrollTop = 0 }}>
			<header className="citation-dialog-header">
				<h2 id={titleId}>{citation.label}</h2>
				<form method="dialog"><button type="submit" autoFocus>Close</button></form>
			</header>
			<div className="citation-dialog-body" ref={body} tabIndex={0} aria-label="Source content">
				{loading ? <p role="status">Loading source…</p> : <>
					{failed && <p role="status">Could not load the full source.</p>}
					{document?.excerptOnly && <p className="citation-source-note">Only the retrieved excerpt is available.</p>}
					{document && !document.excerptOnly && !document.passages.length && <p className="citation-source-note">The cited excerpt could not be located in this record.</p>}
					{document ? <div className="citation-document">{markedText(document)}</div>
						: !failed && <p>No source text is available.</p>}
				</>}
			</div>
		</dialog>
	</>
}

function citationChannel(source: Citation) {
	const kind = (source.sourceType ?? '').toLowerCase()
	if (kind === 'gmail' || kind.includes('email') || source.label.startsWith('Gmail')) return { name: 'Gmail', icon: 'gmail' }
	if (kind.includes('booking')) return { name: 'Booking', icon: 'booking' }
	if (kind.includes('airbnb')) return { name: 'Airbnb', icon: 'airbnb' }
	if (/unit|property|building|smart_lock|equipment/.test(kind)) return { name: 'Building', icon: 'building' }
	if (/transcript|call|phone/.test(kind)) return { name: 'Call', icon: 'call' }
	if (/repair|work_ticket/.test(kind)) return { name: 'Repair', icon: 'repair' }
	if (kind.includes('reservation')) return { name: 'Stay', icon: 'calendar' }
	if (/knowledge|clickhouse/.test(kind)) return { name: 'Knowledge', icon: 'transcript' }
	if (kind.includes('message')) return { name: 'Messages', icon: 'chat' }
	return { name: 'Case file', icon: 'transcript' }
}

function TrailIcon({ icon }: { icon: string }) {
	return icon === 'building'
		? <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">
			<path d="M4 21h16M6 21V4h12v17M10 8h.01M14 8h.01M10 12h.01M14 12h.01M10 21v-5h4v5" />
		</svg>
		: <span className="citation-trail-icon" aria-hidden="true" style={{ maskImage: `url("/icons/${icon}.svg")` }} />
}

type TrailRecord = { citation: Citation; root?: CitationDocument; unavailable?: boolean }

const traceDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

function sourceTime(citation: Citation) {
	const time = citation.occurredAt ? Date.parse(citation.occurredAt) : NaN
	return Number.isFinite(time) ? time : Infinity
}

export function CitationTrail({ citations, summary }: { citations: Citation[]; summary: ReactNode }) {
	const dialog = useRef<HTMLDialogElement>(null)
	const generation = useRef(0)
	const title = useId()
	const [isOpen, setIsOpen] = useState(false)
	const [selected, setSelected] = useState<ReturnType<typeof citationChannel>>()
	const [records, setRecords] = useState<TrailRecord[]>([])
	const groups = new Map<string, { channel: ReturnType<typeof citationChannel>; sources: Citation[] }>()
	for (const citation of citations) {
		const channel = citationChannel(citation)
		const group = groups.get(channel.name)
		if (group) group.sources.push(citation)
		else groups.set(channel.name, { channel, sources: [citation] })
	}

	async function open(sources: Citation[], channel?: ReturnType<typeof citationChannel>) {
		const version = ++generation.current
		setSelected(channel)
		setIsOpen(true)
		setRecords(sources.map(citation => ({ citation, root: citation.document ?? undefined })))
		dialog.current?.showModal()
		await Promise.all(sources.map(async (citation, index) => {
			if (citation.document || !citation.evidence) return
			const { caseId, id } = citation.evidence
			try {
				const root = await request(opsCasePath(caseId) + '/evidence/' + encodeURIComponent(id) + '/source', citationDocumentSchema)
				if (version === generation.current) setRecords(current => current.map((entry, i) => i === index ? { citation, root } : entry))
			} catch {
				if (version === generation.current) setRecords(current => current.map((entry, i) => i === index ? { citation, unavailable: true } : entry))
			}
		}))
	}

	return <div className="citation-chips" aria-label="Sources">
		{[...groups.values()].map(({ channel, sources }) => <button
			type="button" className="citation-chip" key={channel.name}
			aria-label={`Open ${channel.name} source trail`}
			onClick={() => void open(sources, channel)}>
			<TrailIcon icon={channel.icon} /><span>{channel.name}</span>
		</button>)}
		<button type="button" className="citation-chip citation-trace-button" aria-haspopup="dialog"
			onClick={() => void open([...citations].sort((a, b) => {
				const first = sourceTime(a)
				const second = sourceTime(b)
				return first === second ? 0 : first - second
			}))}>Trace</button>
		<dialog className="citation-dialog citation-trail-dialog" ref={dialog} aria-labelledby={title}
			onClose={() => { generation.current++; setIsOpen(false); dialog.current?.querySelector('.citation-dialog-body')?.scrollTo(0, 0) }}>
			<header className="citation-dialog-header">
				<h2 id={title}>{selected ? `${selected.name} source trail` : 'Source trace'}</h2>
				<form method="dialog"><button type="submit" autoFocus>Close</button></form>
			</header>
			<div className="citation-dialog-body" tabIndex={0} aria-label="Source records">
				{isOpen && !selected && <section className="citation-trace-summary" aria-label="Summary">
					<h3>Summary</h3>
					<div>{summary}</div>
				</section>}
				<ol className="citation-trail-records">
					{records.map(({ citation, root, unavailable }, index) => <li key={index}>
						<span className="citation-trail-node"><TrailIcon icon={citationChannel(citation).icon} /></span>
						<div className="citation-trail-record">
							<strong>{citation.label}</strong>
							{!selected && <div className="citation-trace-date">
								{Number.isFinite(sourceTime(citation))
									? <time dateTime={citation.occurredAt ?? undefined}>{traceDate.format(sourceTime(citation))}</time>
									: 'Undated'}
							</div>}
							{(root?.excerptOnly || unavailable && citation.excerpt) && <p className="citation-source-note">Retrieved excerpt</p>}
							{root || citation.excerpt ? <div className="citation-document">{root?.text ?? citation.excerpt}</div>
								: <p className="citation-source-note" role="status">
									{unavailable || !citation.evidence ? 'Source text unavailable.' : 'Loading source…'}
								</p>}
						</div>
					</li>)}
				</ol>
			</div>
		</dialog>
	</div>
}
