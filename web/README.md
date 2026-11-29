# Arbio support web

This is the React, TypeScript, and Vite scaffold for guest support and the staff workspace. Run the web app from the repository root.

```sh
npm --prefix web ci
npm --prefix web run dev
```

From the repository root, `./start.sh` starts the local app, `./stop.sh` stops it, and `./restart.sh` restarts it in the last used mode. Use `./start.sh --fixtures` for demo data or `./start.sh --live` to start FastAPI and the web app. Without a mode, startup uses live mode if the server is present. Logs are under `var/arbio-local/`.

The development server proxies same origin `/api` requests to FastAPI at `127.0.0.1:8000`. In production, serve `web/dist` with an HTML fallback for app routes. Route `/api` to FastAPI and keep SSE streaming enabled. The browser uses session cookies.

Get Help opens at `/`. Staff entry is `/ops`. Open an issued link at `/enroll?token=…` and choose the corresponding portal.

## Fixture walkthroughs

Run `npm --prefix web run dev -- --mode fixtures` to use the local API fixtures. This mode stores cases in memory and resets them when Vite restarts. The sample phone code uses a reserved fictional number.

- S09. From Get Help, report an Internet and Wi-Fi issue, then send “Internet is working again.” The case records confirmation and shows a closing update.
- S01. In the staff queue, open Heating repair. Enable live assistance, accept the offer, and wait for the final caption and cited suggestion. Pause Assist, record the technician finding, then move the heating repair to Waiting. The case stays Open.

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
