import { useEffect, useRef } from 'react'
import type { GuestCase } from './contracts'
import { formatTime } from './hooks'

export function PageTitle({ children, focus = true }: { children: string; focus?: boolean }) {
	const heading = useRef<HTMLHeadingElement>(null)
	useEffect(() => { if (focus) heading.current?.focus({ preventScroll: true }) }, [focus])
	return <h1 tabIndex={-1} ref={heading}>{children}</h1>
}

export function CaseFacts({ item }: { item: GuestCase }) {
	return <dl className="facts" aria-live="polite">
		<div><dt>Status</dt><dd><span className={'badge ' + item.status}>{item.status.charAt(0).toUpperCase() + item.status.slice(1)}</span></dd></div>
		<div><dt>Responsible team</dt><dd>{item.ownerTeam}</dd></div>
		<div><dt>Next update</dt><dd>{item.nextUpdateAt ? formatTime(item.nextUpdateAt) : item.status === 'closed' ? 'Case complete' : 'To be scheduled'}</dd></div>
	</dl>
}

export function Conversation({ messages }: { messages: GuestCase['messages'] }) {
	return <div aria-label="Case conversation" role="log">
		<ol className="messages">
			{messages.map(message => {
				const guest = message.direction === 'inbound' || message.direction === 'guest'
				return <li key={message.messageId} className={guest ? 'guest-message' : 'support-message'}>
					<div className="message-meta">
						<strong>{guest ? 'Guest' : message.channel === 'phone' ? 'Arbio Voice Assistant' : 'Arbio Support'}</strong>
						{message.channel === 'phone' && <span className="muted">Phone call</span>}
						<time dateTime={message.occurredAt}>{formatTime(message.occurredAt)}</time>
					</div>
					<p>{message.text}</p>
				</li>
			})}
		</ol>
	</div>
}
