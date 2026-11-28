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
					<span className="brand">arbio.</span>
					<span className="masthead-scope">{staff ? 'Staff workspace' : 'Guest portal'}</span>
				</div>
				<div className="masthead-meta">
					{import.meta.env.MODE === 'fixtures'
						? <span className="badge mode-badge">Demo data</span>
						: <span className="live-pill"><span className="live-dot" aria-hidden="true" />{staff ? 'Live' : '24/7 Support'}</span>}
				</div>
			</div>
		</header>
		<main id="content" tabIndex={-1} className={staff ? 'staff' : 'guest'}>
			{staff ? <StaffPage path={path} /> : path === '/enroll' ? <Enrollment /> : <GuestPage path={path} />}
		</main>
	</>,
)
