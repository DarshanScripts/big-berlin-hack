# Arbio handoff

## Ownership and stack

- This repository owns the guest and staff UI, case API, data import and retrieval, and email integration.
- `web/` uses React, TypeScript, Vite, and Zod. `server/` uses Python 3.12 with uv, FastAPI, Pydantic, SQLite, ClickHouse Connect, and Resend.
- The teammate owns voice and agent infrastructure, including Vonage, Gradium, and Gemini playbooks. Integrate through the authenticated voice endpoints in the [case service runbook](server/README.md).

## Run the current app

- From the repo root, use `./start.sh --live` for Vite on port 5173 and FastAPI on port 8000. Use `./restart.sh --live` to switch modes and `./stop.sh` to stop the managed processes. Startup logs are in `var/arbio-local/`.
- The [case service runbook](server/README.md) covers data import, enrollment, OpenAPI, and provider setup. Guest and staff sessions need separate browser profiles. Keep credentials and enrollment links out of commits, logs, and screenshots.
- `/` opens guest support. `/ops` opens the four issue clusters and filterable table. Click a plot point or table row for the date and time timeline and event details. `/ops/queue` holds active cases and handoffs.
- Live mode reads the pinned Arbio challenge snapshot and persisted case data. The snapshot is synthetic source data and its scenarios are read-only. `./start.sh --fixtures` runs the separate in-memory UI demo.

## Remaining work

- The standalone [phone agent handoff](integrations/phone-agent/handoff.md) covers inbound SIP and interactive callbacks. Connect it to the authenticated case API and verify the S01 takeover, transcript, and callback flow.
- Verify hosted ClickHouse import and retrieval, plus Resend delivery and replies using team-controlled accounts. Finish shared repairs and automated follow-up scheduling.
- Use [plan.md](plan.md) for product acceptance criteria, the [web runbook](web/README.md) for frontend checks, and `server/tests/` for the case API tests.

## Available skills

- Local workflow skills: `lean-build`, `investigate-first`, `surgical-patch`.
- Addy Osmani skills: `agent-skills:frontend-ui-engineering`, `agent-skills:incremental-implementation`, `agent-skills:browser-testing-with-devtools`, `agent-skills:accessibility-engineering`.
- pstack skills: `architect`, `typescript-best-practices`, `tdd`, `no-comments`, `principle-prove-it-works`.

Use the relevant skills available in the next session and read their `SKILL.md` before applying them.
