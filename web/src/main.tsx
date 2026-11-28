import { createRoot } from 'react-dom/client'
import { GuestPage } from './guest'
import { Enrollment, StaffPage } from './staff'
import './styles.css'

const path = location.pathname.replace(/\/$/, '') || '/'
const staff = path === '/ops' || path.startsWith('/ops/')

const root = document.getElementById('root')
if (!root) throw new Error('Missing application root')

createRoot(root).render(
	<>
		<a className="skip" href="#content">Skip to content</a>
		<header className="masthead">
			<div className="masthead-inner">
				<div className="masthead-brand">
					<span className="brand-node" aria-hidden="true">
						<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
							<circle cx="6" cy="12" r="3" />
							<circle cx="18" cy="6" r="3" />
							<circle cx="18" cy="18" r="3" />
							<path d="M9 12h3a3 3 0 0 0 3-3V6" />
							<path d="M12 12a3 3 0 0 1 3 3v3" />
						</svg>
					</span>
					<span className="brand">arbio.</span>
					<span className="masthead-divider" aria-hidden="true" />
					<span className="masthead-scope">{staff ? 'Staff workspace' : 'Guest portal'}</span>
				</div>
				<div className="masthead-meta">
					{import.meta.env.MODE === 'fixtures'
						? <span className="badge mode-badge">Demo data</span>
						: <span className="live-pill"><span className="live-dot" aria-hidden="true" />{staff ? 'Live workspace' : '24/7 Support'}</span>}
				</div>
			</div>
		</header>
		<main id="content" tabIndex={-1} className={staff ? 'staff' : 'guest'}>
			{staff ? <StaffPage path={path} /> : path === '/enroll' ? <Enrollment /> : <GuestPage path={path} />}
		</main>
	</>,
)
