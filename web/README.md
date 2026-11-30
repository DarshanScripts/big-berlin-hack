# Arbio support web

The React and TypeScript app contains the guest portal and the staff workspace. Vite runs the development server, and Zod validates API responses.

## Run with fixtures

Use Node.js 22.12 or later with npm. Run these commands from the repository root.

```sh
npm --prefix web ci
npm --prefix web run dev -- --mode fixtures --host 127.0.0.1 --port 5173 --strictPort
```

Open the home page at `/`, guest support at `/help`, or the Portfolio Map at `/map`. The fixtures store cases in memory and reset when Vite restarts. The fixture phone number is fictional.

- **Guest resolution.** Report an internet issue, then reply that the internet works again. The case shows the confirmation and closing update.
- **Staff handoff.** Open **Case queue & handoffs**, select the heating case, and accept the offer with live assistance enabled. Inspect the caption and private suggestion. Pause assistance and mark the unfinished repair **Waiting**.
- **Portfolio Map.** Accept the fixture handoff at `/map` to see Client and Staff captions and a cited private suggestion in the right panel. The map fixture starts with an empty property portfolio. Live mode shows the imported records.

## Connect to the case API

Start FastAPI and issue separate guest and staff enrollment links. Open the links in separate browser profiles because both roles use a session cookie on the same origin. The case service guide covers the dataset and launcher commands. [Live setup](../server/README.md#run-locally)

Vite proxies `/api` to `http://127.0.0.1:8000`. Set `ARBIO_API_URL` in the Vite process environment to change the target. In live mode, `/ops` lists imported scenarios and `/ops/queue` lists active cases.

Use the voice orb on a situation page to start staff voice chat. Wait for **Listening** before speaking. The dedicated browser worker logs to `var/arbio-local/staff-worker.log`.

For a deployment, serve `web/dist` with an HTML fallback for app routes. Route `/api` to FastAPI on the same origin and keep server-sent events streaming.

## Checks

Run from the repository root. Before running Playwright, stop any Vite server for this checkout. Playwright starts its own fixture server on port 4173 by default.

```sh
npm --prefix web run lint
npm --prefix web test
npm --prefix web run build
cd web
npx playwright install chromium
npm run e2e
```

[Vite configuration](vite.config.ts) · [Playwright configuration](playwright.config.ts) · [Project overview](../README.md)
