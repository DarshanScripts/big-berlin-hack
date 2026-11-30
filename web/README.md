# Arbio support web

This is the React, TypeScript, and Vite scaffold for guest support and the staff workspace. Run the web app from the repository root.

```sh
npm --prefix web ci
npm --prefix web run dev
```

From the repository root, run `./start.sh --fixtures` for demo data or `./start.sh --live` for FastAPI and the web app. On Windows, use `.\start.cmd` with the same flags. The matching `stop` and `restart` scripts manage the local processes. Logs are under `var/arbio-local/`.

The development server proxies same origin `/api` requests to FastAPI at `127.0.0.1:8000`. In production, serve `web/dist` with an HTML fallback for app routes. Route `/api` to FastAPI and keep SSE streaming enabled. The browser uses session cookies.

The home page opens at `/`. Guest support is at `/help`. Staff can open the Portfolio Map at `/map`, situation timelines at `/situations/:id`, and the case queue at `/ops/queue`. Open an issued link at `/enroll?token=…` to enroll as a guest or staff member.

## Fixture walkthroughs

Run `npm --prefix web run dev -- --mode fixtures` to use the local API fixtures. This mode stores cases in memory and resets them when Vite restarts. The sample phone code uses a reserved fictional number.

- S09. From Get Help, report an Internet and Wi-Fi issue, then send “Internet is working again.” The case records confirmation and shows a closing update.
- S01. In the staff queue, open Heating repair. Enable live assistance, accept the offer, and wait for the final caption and cited suggestion. Pause Assist, record the technician finding, then move the heating repair to Waiting. The case stays Open.
- Portfolio Map. Open `/map` and accept the fixture handoff to see Client and Staff captions and a cited private suggestion in the right panel. The map fixture starts with an empty property portfolio. Live mode shows the imported records.

```sh
npm --prefix web run test
npm --prefix web run build
cd web
npx playwright install chromium
npm run e2e
```

## Backend handoff

Use the [case service runbook](../server/README.md) for dataset import, enrollment, and live mode. The staff overview at `/ops` groups real records from the imported challenge dataset into four issue types. Open a dot or table row to inspect its date and time timeline. The staff call and work controls remain available for active cases.

FastAPI serves the current OpenAPI contract. See the case service runbook for the voice integration endpoints and provider requirements.

In live mode, open a situation as staff and press the voice orb once. Wait for **Listening**, then speak and pause for the reply. Press the orb again to end the conversation. The startup script registers a dedicated browser worker named `<LIVEKIT_AGENT_NAME>-staff`. Its log is `var/arbio-local/staff-worker.log`.
