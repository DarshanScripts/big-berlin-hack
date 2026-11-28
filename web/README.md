# Arbio support web

This is the React, TypeScript, and Vite scaffold for the reservation portal and staff workspace. Run the web app from the repository root.

```sh
npm --prefix web ci
npm --prefix web run dev
```

From the repository root, `./start.sh` starts the local app, `./stop.sh` stops it, and `./restart.sh` restarts it in the last used mode. Use `./start.sh --fixtures` for demo data or `./start.sh --live` to start FastAPI and the web app. Without a mode, startup uses live mode if the server is present. Logs are under `var/arbio-local/`.

The development server proxies same origin `/api` requests to FastAPI at `127.0.0.1:8000`. In production, serve `web/dist` with an HTML fallback for app routes. Route `/api` to FastAPI and keep SSE streaming enabled. The browser uses session cookies.

Guest entry is `/`. Staff entry is `/ops`. Open an issued link at `/enroll?token=…` and choose the corresponding portal.

## Fixture walkthroughs

Run `npm --prefix web run dev -- --mode fixtures` to use the local API fixtures. This mode stores cases in memory and resets them when Vite restarts. The sample phone code uses a reserved fictional number.

- S09. In the guest portal, open Get Help, report an Internet and Wi-Fi issue, then send “Internet is working again.” The case records confirmation and shows a closing update.
- S01. In the staff queue, open Heating repair. Enable live assistance, accept the offer, and wait for the final caption and cited suggestion. Pause Assist, record the technician finding, then move the heating repair to Waiting. The case stays Open.

```sh
npm --prefix web run test
npm --prefix web run build
cd web
npx playwright install chromium
npm run e2e
```

## Backend handoff

The UI uses the HTTP routes, action payloads, and SSE event names in `plan.md`. `src/contracts.ts` defines provisional response schemas. `fixtures/scenarios.ts` contains the provisional shared examples until the backend publishes OpenAPI and scrubbed fixtures.

Confirm these parts of the wire format with the backend owner:

- `POST /api/guest/cases` accepted `issueType` literals and `GET /api/guest/cases/{caseId}` message direction values.
- `GET /api/ops/cases` summary fields and `GET /api/ops/cases/{caseId}` representations for `attempts[].summary`, `workItems[].blocking`, and `activeCall` brief and evidence IDs.
- `GET /api/ops/calls` visibility of claimed and unbound calls, and how it and `call.state` expose ringing, connected, failed, and callback status. The fixture uses `state` and optional `terminalReason`.
- SSE cursor expiry signaling. The client handles a `reset` event or a terminal stream response by fetching a snapshot and reopening without the expired cursor.
- Enrollment role hint and how verified contact IDs are surfaced for `contact_party`. Until then, staff choose their portal and enter the verified contact ID supplied by their team.

Live acceptance needs the backend running with enrolled scenario sessions, a Vonage application with team controlled caller and staff phones, and configured Resend and ClickHouse. Keep credentials in the server environment.
