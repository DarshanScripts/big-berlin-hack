import { createRoot } from 'react-dom/client'
import { ClusterCanvasPage } from './cluster-canvas'
import { GuestPage } from './guest'
import { HomeV3Page } from './home-v3'
import { MapCanvasPage } from './map-canvas'
import { SituationCanvasPage } from './situation-canvas'
import { Enrollment, StaffPage } from './staff'
import './styles.css'

const path = location.pathname.replace(/\/$/, '') || '/'
const staff = path === '/ops' || path.startsWith('/ops/')
const home = path === '/'
const mapCanvas = path === '/map' || path === '/buildings'
const clusterCanvas = path === '/clusters' || path === '/priority'
const situationCanvasMatch = path.match(/^\/situations(?:\/([^/]+))?$/)

const root = document.getElementById('root')
if (!root) throw new Error('Missing application root')

createRoot(root).render(
	home ? (
		<main id="content" tabIndex={-1} className="hv3-main">
			<HomeV3Page />
		</main>
	) : mapCanvas ? (
		<main id="content" tabIndex={-1} className="sit-canvas-main">
			<MapCanvasPage />
		</main>
	) : clusterCanvas ? (
		<main id="content" tabIndex={-1} className="sit-canvas-main">
			<ClusterCanvasPage />
		</main>
	) : situationCanvasMatch ? (
		<main id="content" tabIndex={-1} className="sit-canvas-main">
			<SituationCanvasPage situationId={decodeURIComponent(situationCanvasMatch[1] ?? 'S09')} />
		</main>
	) : !staff && path !== '/enroll' ? (
		<div className="gv3-shell">
			<a className="skip" href="#content">Skip to content</a>
			<header className="gv3-header">
				<span className="gv3-brand">arbio.</span>
				<span className="gv3-status">
					<span className="gv3-status-dot" aria-hidden="true" />
					{import.meta.env.MODE === 'fixtures' ? 'Demo data' : '24/7 Support'}
				</span>
			</header>
			<main id="content" tabIndex={-1} className="gv3-main">
				<GuestPage path={path} />
			</main>
		</div>
	) : (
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
				{staff ? <StaffPage path={path} /> : <Enrollment />}
			</main>
		</>
	),
)
