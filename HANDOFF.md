# Arbio Developer & Agent Handoff (`develop`)

> For the standalone LiveKit, Gradium, and Gemini phone rehearsal, see [Phone agent handoff](integrations/phone-agent/handoff.md). It covers credentials, inbound calls, interactive callbacks, and the case API integration seam.

Hand this file directly to an AI coding agent or teammate picking up from the `develop` branch.

## 1. Current State & Branch

- **Branch**: `develop` (synced with `feat/voice-ui-integration`)
- **Pinned dataset**: `var/arbio-pack` at `Namainchick/arbio-bbh-2026` commit `a7b21339410208ae14a84d1667c0942bbfe449f5` (synthetic, read-only source data).
- **Stack**:
  - **Frontend (`web/`)**: React, TypeScript, Vite, Zod, `oxlint`, Playwright.
  - **Backend (`server/`)**: Python 3.12 (`uv`), FastAPI, Pydantic v2, SQLite (WAL), hosted ClickHouse (`clickhouse-connect`), Gemini (`google-genai`, `gemini-4-hydrogen` with `ThinkingLevel.LOW` + `gemini-embedding-2`), Gradium (`gradium` 16 kHz PCM STT/TTS), Vonage Voice API (NCCO + `WSBridgeV2` WebSockets), Resend + Svix webhooks.
- **Security rule**: Never commit `.env`, `.env.txt`, `.secrets/`, `var/`, API keys, or enrollment tokens. Keep all provider credentials in local `.env` and `.secrets/`.

## 2. Architecture & Key Files

### Backend (`server/app/`)
- `store.py`: Pydantic `Settings` (`.env`), SQLite schema (`cases`, `events`, `jobs`, `source_records`, `intel_cache`, `knowledge_vectors`, `cases_contacts`, `staff_phones`, `credentials`, `codes`, `media_tokens`), transaction helpers, idempotent `replay()`.
- `import_pack.py`: Complete 11-file ontology importer (`properties`, `units` incl. `operationalInfo.notes`, `reservations` + dynamic paid double-booking `conflict` detection, `conversations` w/ channels, `cleaning_and_repairs` incl. `not_started` jobs, `emails.json` dynamically resolved to units via property/street/wing/floor/unitNumber with zero hardcoded IDs, `smart_locks.json` devices + access codes, `people.json`, `knowledge.json`, `situations.json`). Supports `--clickhouse`.
- `knowledge.py`: Hosted ClickHouse `publish()` and `search()` backed by a persistent SQLite `knowledge_vectors` mirror + in-memory unit-normalized vector cache (`warm_cache()` at startup, non-blocking background refresh, `< 1 ms` RAM cosine search, avoids 15s ClickHouse Cloud cold-wake stalls) + pooled keep-alive `httpx.Client` with 512-entry LRU embedding cache.
- `intelligence.py`: Singleton `genai.Client`, `gemini-4-hydrogen` with `ThinkingLevel.LOW`, `synthesize_timeline_intelligence()` (SHA-256 cached in `intel_cache`), `score_priority_urgency()`, `classify_cluster()`, and `answer_employee_rag()` (priority + query-term ranked citations so `conflict`/`gmail`/`smart_lock`/`repair` are never crowded out by generic appliances).
- `situations.py`: `warm_all_apartments()` startup pre-renderer (all 14 apartments cached in `intel_cache` with `source: llm`, serving `/api/ops/situations/{id}` in ~15–20 ms), dynamic live feed ingestion (`POST /api/ops/feeds/ingest`), and unified timeline assembly.
- `main.py`: Case API, SSE stream (`/api/ops/cases/{id}/events`), Layer 1–3 actions (`create_work` with unit/building scope sync across sibling cases, `update_work`, `contact_party`, `send_update`, `record_observation`, `request_lookup`, `schedule_followup`, `take_over`), `POST /api/ops/agent/chat`, `GET /api/ops/metrics`, `POST /webhooks/resend` (Svix verification + JSON parse), and internal voice endpoints (`/api/internal/voice/*`).
- `outreach.py`: Background worker (`outreach.worker()`) executing durable `outbound_email` (Resend with `Idempotency-Key`), `process_followups()` (durable `schedule_followup` jobs), `apply_resolution()` (gated closure: blocking work done + `guest_confirmation` + delivered closing communication), and `receive()` (DMARC-verified redacted inbound email replies).
- `voice/vonage.py`: Vonage RS256 App JWT (`build_vonage_app_jwt`), HS256 webhook verification with `leeway=30` (handles clock skew), single-use `media_tokens`, dual `dtmf` + `speech` NCCO prompts (`timeOut: 10`), and outbound calls (`VonageVoiceClient`).
- `voice/service.py`: Full call state machine (`intake` → `autonomous` → `handoff_pending` → `staff_assist` / `staff_only` → `ended`), `WSBridgeV2` WebSocket handler (echoes `Sec-Websocket-Protocol: WSBRIDGE`, verifies signed JWT from either HTTP headers or Vonage's first `websocket:connected` JSON frame), dual-stream audio bridging, automatic mid-call zero-typing RAG + `Auto RAG info text` notification, `Press 2` decline-transcription (`staff_only` with 0 transcripts), `Press 0` unverified caller, and staff no-answer callback.
- `voice/gradium_adapter.py`: Live `pcm_16000` TTS streaming (640-byte Vonage frames) and word-by-word STT utterance buffering (live interim captions + silence-flushed final turns).
- `local_boot.py`: CLI helper used by Windows launcher scripts (`sync-vonage <ngrok_url>` updates `.env` + Vonage Voice app webhooks via API; `issue-links` generates zero-click Staff + Guest auto-enrollment URLs).

### Frontend (`web/src/`)
- `styles.css`: Intense dotted-grid background, zero background/surface gradients, Google Material 3 flat surfaces, Arbio `#ddf299` accent, `"Neue Haas Grotesk Display Pro"`, locked `100dvh` (`900px`) desktop cockpit.
- `ops-board.tsx`: Page 1 (`/ops`) — 2D **Priority × Urgency Plot** with deterministic collision repulsion beside compact scrollable Cases & Scenarios table.
- `case-timeline.tsx`: Page 2 — Time × Date plot with completion-state CNN layered stacked shortcut cards (red = urgent, yellow = assigned, green = latest completed, gray = earlier completed) + channel icons, Linear Subway Plot with status-colored circular rings + auto-scroll, and Material 3 Complete-Context Popup Modal (`Ask RAG Copilot about this`).
- `copilot-rail.tsx`: Full-height right-hand Arbio Copilot rail — auto-scroll, live brief/voice handoff/transcripts/private suggestions, ClickHouse + Gemini RAG chat with citations, `+` quick-action menu (`New ticket + ETA` with unit/building scope, `Email / Gmail log`), and `~` browser Web Speech API voice input.
- `ops-situation.tsx`, `staff.tsx`, `staff-actions.tsx`, `staff-call.tsx`, `staff-live.tsx`: Situation cockpit, live case workspace, `Schedule follow-up` & case actions, call handoff controls, and zero-click `?role=...&auto=1` enrollment handler (StrictMode double-submit safe).

### Launcher Scripts
- Windows: `start.cmd --live`, `restart.cmd --live`, `stop.cmd` (powered by `scripts/arbio-local.ps1` + `server/app/local_boot.py`). Automatically starts/reuses `ngrok`, syncs `.env` + Vonage webhooks, imports DB if missing, starts FastAPI (`:8000`) + Vite (`:5173`), and opens auto-signed-in **Staff (`/ops`)** and **Guest (`/`)** in separate browsers/profiles (`--no-browser` for headless runs).
- macOS/Linux: `./start.sh --live`, `./restart.sh --live`, `./stop.sh`.

## 3. Verified Test Suite (100% Green on `develop`)

Run these to verify after any change:

```bat
:: Backend (15 tests: case API, intelligence, Layers 1-3 E2E, voice integration, deep acceptance/security/failure modes)
cd server
uv run pytest -v

:: Frontend (0 lint warnings/errors, TypeScript + Vite build, contract tests, Playwright E2E)
cd ..\web
npm run lint
npm run build
node --experimental-strip-types --test tests/contracts.test.ts
set PLAYWRIGHT_PORT=4174
npm run e2e
```

## 4. Remaining Work / Next Tasks

All core Layers 1, 2, and 3, 11-file ontology ingestion, latency optimizations, automated acceptance tests, and UI are complete and verified. Remaining items for final live demo / production readiness:

1. **Live two-phone Vonage + Gradium rehearsal (S09 + S01)**:
   - Run `restart.cmd --live` (auto-syncs `ngrok` + Vonage webhooks and opens Staff + Guest sessions).
   - Verify live Layer 1 autonomous call (keypad or spoken 6-digit code → `1`/`yes` → spoken issue → AI spoken reply → ticket + ETA → Resend email + outbound Vonage contractor call → gated closure).
   - Verify live Layer 2 two-phone handoff (urgent trigger → Accept Call on Staff → press/say `1` on Staff phone → two-way audio + live captions + zero-typing RAG + `Auto RAG info text` + `Pause Assist`).
   - Verify live Layer 3 shared building repair across two open guest cases (`rsv-3eeb36b503f1` + `rsv-02979f46a940`), scheduled follow-up surviving restart, and `/api/ops/metrics`.
2. **Verified Resend domain for live inbound email replies (optional for demo)**:
   - Outbound Resend works with sandbox `onboarding@resend.dev` (delivers to the Resend account owner's email).
   - To demo live *inbound email replies* (`POST /webhooks/resend` `email.received` with DMARC pass), configure a verified sending + receiving domain in Resend, update `EMAIL_FROM` / `EMAIL_REPLY_DOMAIN` in `.env`, and point Resend's webhook to `https://<ngrok-url>/webhooks/resend`.
3. **Final merge & hygiene**:
   - Remove any local untracked `.env.txt` scratch file outside Git.
   - Merge `develop` → `main` once live phone/email rehearsal is signed off.

## 5. Critical Invariants & Gotchas (Do Not Break)

- **Vonage `WSBridgeV2`**: Sends `Sec-Websocket-Protocol: WSBRIDGE` with *no* HTTP `Authorization` header on Upgrade; signed `Authorization` arrives in the first JSON text frame (`websocket:connected`). Keep `vonage_media` supporting both HTTP headers (tests) and first-frame JSON auth (live Vonage).
- **Svix v1.x (`POST /webhooks/resend`)**: `Webhook.verify(raw, headers)` returns `None` and raises on failure — always parse `json.loads(raw.decode("utf-8"))` after `verify()`.
- **ClickHouse Cloud cold wake**: Takes ~15s after idle; keep `knowledge.py`'s SQLite `knowledge_vectors` mirror + non-blocking background refresh intact.
- **PowerShell 5.1**: Strips double quotes from inline `python -c` strings; keep CLI helpers in `server/app/local_boot.py`.
- **Test invariants**:
  - `test_case_api.py` requires `{e["kind"] for e in s01["events"]} == {"message", "repair", "reservation"}` and `timestamp <= snapshotAt`.
  - `web/tests/staff.spec.ts` asserts specific headings/labels (`Issue clusters`, `Case workspace`, `Pending call offer`, `Case timeline`, `Follow-up & verification`, `Allow live assistance`, `Accept Call`, `Call transcript`, `Private suggestion`, `Pause Assist`, `scrollWidth <= 1280`).
  - `web/tests/guest.spec.ts` asserts `390px` mobile width (`scrollWidth <= 390`) and keyboard Tab order (`Skip to content` → `Report an issue`).
  - Keep `styles.css` free of background/surface color gradients (dotted grid + flat Material 3 + `#ddf299` accent only).
