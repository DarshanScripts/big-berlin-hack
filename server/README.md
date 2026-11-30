# Arbio case service

The FastAPI service manages enrollment, cases, work, outreach, and the staff event stream. SQLite stores case state and the imported Arbio dataset. The app uses ClickHouse for evidence retrieval when configured.

## Run locally

Install Git, Node.js 22.12 or later with npm, Python 3.12, and uv. Clone the synthetic challenge dataset into `var/arbio-pack` once. If the clone already exists, start with the checkout command. Run from the repository root, then leave the API running in that terminal.

```sh
git clone https://github.com/Namainchick/arbio-bbh-2026.git var/arbio-pack
git -C var/arbio-pack checkout --detach a7b21339410208ae14a84d1667c0942bbfe449f5
cd server
uv sync --locked
uv run --locked python -m app.import_pack
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, start the web app from the repository root.

```sh
npm --prefix web ci
npm --prefix web run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

In a third terminal, issue guest and staff links for the imported dataset. Open the links in separate browser profiles because both roles use a cookie on the same origin. Keep the generated links private.

```sh
cd server
uv run --locked python -m app.enroll guest --reservation rsv-3eeb36b503f1
uv run --locked python -m app.enroll staff --org 7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f
```

Guests open `/help`. Staff open `/map` for the portfolio and incoming calls, `/situations/:id` for a situation timeline, or `/ops/queue` for cases and handoffs. The staff overview at `/ops` lists imported scenarios. If you run the web app on a different origin, set `APP_ORIGIN` for the API and enrollment commands to that origin.

The repository also has managed launchers. From the root, use `start.cmd --live` on Windows or `./start.sh --live` on Linux. Use the corresponding `stop` script to stop the managed processes. Logs are in `var/arbio-local/`. Windows live mode can start ngrok and update Vonage webhooks when configured.

## Data and provider configuration

Use the [root environment template](../.env.example) to configure providers in a repository-root `.env`. Keep credentials and private keys outside Git. Use a dedicated database and team-controlled contacts for provider tests.

| Component | Role and configuration |
| --- | --- |
| SQLite | The import writes sanitized records to SQLite. By default, `DATABASE_PATH` points to `var/cases.sqlite3`. SQLite also stores cases, work, outreach state, and audit events. |
| ClickHouse | Set `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, `CLICKHOUSE_DATABASE`, `CLICKHOUSE_USER`, and `CLICKHOUSE_PASSWORD`. From `server/`, run `uv run --locked python -m app.import_pack --clickhouse` to publish revisioned records to ClickHouse. The overview and scenario timelines read SQLite. Voice evidence falls back to case evidence when scoped search is unavailable. |
| Gemini | Set `GOOGLE_API_KEY` and the model variables in the template for model-backed replies, summaries, and suggestions. Set `GEMINI_EMBEDDING_MODEL` before publishing if you want the importer to create searchable embeddings. |
| Vonage and Gradium | Use a voice-capable number linked to its Voice application. Set Vonage credentials, the private key path, and the webhook signature secret. Set `GRADIUM_API_KEY` for speech on the direct voice route. Configure signed POST callbacks at `/webhooks/vonage/answer` and `/webhooks/vonage/events` on your public HTTPS base URL. The optional SIP route has its own [phone worker setup](../integrations/phone-agent/handoff.md). |
| Resend | Set the sending key in `RESEND_API_KEY`. Set `RESEND_RECEIVING_API_KEY` to a full-access key for reply retrieval. When empty, retrieval uses the sending key. Set `EMAIL_FROM` and `EMAIL_REPLY_DOMAIN` to your verified sender and receiving domain. |

For a real transfer, include `--phone` in the staff enrollment command. From `server/`, use `uv run --locked python -m app.contacts RESERVATION guest --email ADDRESS` to register a controlled guest inbox. Give each approved contractor a distinct contact ID. The import grants no outreach permission to contacts in the source data. [Contact command](app/contacts.py)

For automatic ticket notifications, register the team's email on the reservation under `it-staff`, `room-staff`, or `finance-staff`.

### Verify email delivery and replies

1. Point Resend to the public HTTPS `/webhooks/resend` endpoint. Subscribe to `email.delivered`, `email.bounced`, `email.failed`, and `email.received`.
2. Set `RESEND_WEBHOOK_SECRET` to the signing secret. Update the callback URL whenever the public endpoint changes.
3. Send an update to a team-controlled inbox. Check that the case records delivery. Reply from that inbox and check that the reply appears in the conversation.

To close a case through the portal, finish all blocking work, record a `guest_confirmation` observation, then send a guest update. If you close by email, the case waits for confirmed delivery.

## Shared voice contract

Voice services use `Authorization: Bearer <token>` with the server-side `VOICE_SERVICE_TOKEN`. FastAPI provides an interactive reference and a machine-readable contract. [API reference](http://127.0.0.1:8000/docs) · [OpenAPI JSON](http://127.0.0.1:8000/openapi.json) · [Sample payloads](examples/)

| Voice operation | Endpoint |
| --- | --- |
| Consume a guest code once | `POST /api/internal/voice/phone-code/consume`, body `{code}`; returns organization, reservation and optional case IDs |
| Open a case for the verified reservation | `POST /api/internal/voice/cases`, body `{orgId,reservationId,requestId,issueType,text,replyInCall?}`. Set `replyInCall` when the voice service will speak and record the reply itself. |
| Record another finalized caller turn | `POST /api/internal/voice/cases/{caseId}/turns`, body `{orgId,reservationId,requestId,text}`. Use one request ID per turn. |
| Fetch case and current version | `GET /api/internal/voice/cases/{caseId}?orgId=...` |
| Retrieve and attach scoped evidence | `POST /api/internal/voice/cases/{caseId}/evidence`, body `{orgId,query}`; returns the version to use for a reply |
| Publish approved guest reply | `POST /api/internal/voice/cases/{caseId}/reply`, body `{orgId,requestId,expectedVersion,text,channel?}`. Use `channel: "phone"` for a spoken reply. |
| Publish call state, transcript or suggestion | `POST /api/internal/voice/events`, body `{orgId,event}`; see `StaffEvent` schemas in OpenAPI |
| Claim the next job | `POST /api/internal/voice/jobs/claim` returns a job or null |
| Resolve a verified number | `GET /api/internal/voice/staff/{staffId}/phone?orgId=...` or `GET /api/internal/voice/cases/{caseId}/contacts/{contactId}?orgId=...` |
| Publish outbound phone progress | `POST /api/internal/voice/jobs/{jobId}/progress`, body `{orgId,requestId,status,providerId?}` |
| Finish a claimed job | `POST /api/internal/voice/jobs/{jobId}/finish`, body `{status}` where status is `done`, `failed`, or `needs_review` |

Use a stable event ID for persisted events. Interim transcripts stay in memory and omit the resumable event ID. Publish call state with the version returned by the accept or pause operation. After a restart, reconcile claimed phone jobs against the provider before retrying them.

## Checks

Clone the pinned dataset as described above, then run from the repository root.

```sh
cd server
uv run --locked pytest -q
```

[API tests](tests/) · [Web app guide](../web/README.md) · [Project overview](../README.md)
