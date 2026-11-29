# Arbio case service

The case service owns enrollment, case state, evidence, work, communications and the staff event stream. It imports the challenge snapshot at `a7b21339410208ae14a84d1667c0942bbfe449f5`. Arbio describes the dataset as synthetic. The staff overview groups imported situations by issue type and links to their timestamped reservations, conversations, and repairs.

## Local run

The local launcher uses `http://127.0.0.1:5173` as the browser origin. Set `APP_ORIGIN` in the shell when starting behind a different origin. See the [root environment template](../.env.example) for provider settings. Use separate credentials and a separate database for deployment. From the repository root:

```sh
mkdir -p var
test -d var/arbio-pack/.git || git clone https://github.com/Namainchick/arbio-bbh-2026.git var/arbio-pack
git -C var/arbio-pack checkout --detach a7b21339410208ae14a84d1667c0942bbfe449f5
(cd server && uv sync --locked && uv run python -m app.import_pack)
./restart.sh --live
```

Issue separate enrollment links for guest and staff. Open links in separate browser profiles because the session cookie is shared on one origin. Select Support desk on staff enrollment. The staff overview at `/ops` shows the 14 imported scenarios and any active cases. Open a plot point or table row for its timeline. **Case queue & handoffs** opens the queue as guests submit reports.

```sh
(cd server && APP_ORIGIN=http://127.0.0.1:5173 uv run python -m app.enroll guest --reservation rsv-3eeb36b503f1)
(cd server && APP_ORIGIN=http://127.0.0.1:5173 uv run python -m app.enroll staff --org 7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f)
```

Add `--phone` when issuing staff enrollment for a real transfer. Use `python -m app.contacts RESERVATION guest --email ADDRESS` to register a team-controlled guest email for outreach. Use a distinct contact ID for each approved contractor. The importer never registers addresses or phone numbers from the source pack as outreach destinations.

The import stores sanitized operational records in SQLite. The opt-in `python -m app.import_pack --clickhouse` also writes revision-keyed history to the configured ClickHouse database and generates Gemini embeddings when configured. Run against a database designated for this project. The scenario plot and historical timelines read the SQLite snapshot. The voice evidence endpoint uses scoped ClickHouse search when available and falls back to case evidence otherwise.

## Shared voice contract

Share a strong `VOICE_SERVICE_TOKEN` with the teammate over an approved secret channel. Voice requests use `Authorization: Bearer <token>`. The browser never receives this token. FastAPI serves OpenAPI at `/openapi.json` and a browser view at `/docs`. See `examples/` for scrubbed payloads.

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

Use a stable event ID for persisted events. Interim transcript segments omit the resumable event ID and are held only in memory. Publish new state with the call version returned by the accept or pause job. On restart, reconcile any previously claimed phone job against the provider before retrying a call.

For local closure, staff record a `guest_confirmation` observation, finish all blocking work, then send the guest a portal update. Email closure also requires verified delivery. Provider tests require team-controlled contacts, a live voice service, trusted callbacks, and configured ClickHouse and Resend accounts.

1. Set `RESEND_API_KEY` to the sending key. Set `RESEND_RECEIVING_API_KEY` to a full-access key for reply retrieval. If the receiving key is empty, the server uses `RESEND_API_KEY` for retrieval as well.
2. Set `EMAIL_FROM` to a verified sender address and `EMAIL_REPLY_DOMAIN` to a domain configured for receiving in Resend.
3. Point the Resend webhook at the public HTTPS `/webhooks/resend` endpoint and subscribe to `email.delivered`, `email.bounced`, `email.failed`, and `email.received`. Set `RESEND_WEBHOOK_SECRET` to that endpoint's signing secret. Update the endpoint URL whenever the public tunnel address changes.
4. Send to a team-controlled guest address and verify the case records delivery. Reply from that address and verify the reply appears in the guest conversation.
