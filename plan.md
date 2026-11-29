# From Guest Problem to Fixed

## What we are building

Arbio staff currently read the guest's conversation, work out what has already been tried, contact the right people, and chase the fix. Build one case that follows the problem from the first report to confirmation and a final guest update. The release includes all three layers.

| Layer | What the user can do |
| --- | --- |
| 1. Autonomous guest support | Report a problem in the reservation portal or call a real Vonage number. The assistant looks up the stay, carries out authorized routine steps, calls or emails verified guests, employees, and contractors when needed, and follows up on the outcome. |
| 2. Human handoff and live assistance | Ask for a person or reach a step that requires one. The assistant transfers the active call, briefs the employee before they join, and turns off its voice. It then listens with both parties' consent and privately surfaces relevant ClickHouse records, suggested replies, and next actions while they talk. |
| 3. Case and work management | Give each task an owner and a due time, reconcile messages and provider events, share a repair across affected cases when evidence supports it, and tell each guest what happens next. Close each case after a verified fix, completion of its blocking work, and a successful guest update. |

Aim to automate about **80% of eligible routine support tasks**. Label eligible task types in each playbook before execution. Count completed eligible tasks with zero human interventions over all eligible tasks started in a fixed evaluation window. Report the count, rate, and separate case-level handoff and reopening rates. Use the two scenarios below to verify behavior. Measure the 80% target on a broader labeled sample. [Arbio track and data pack](https://github.com/Namainchick/arbio-bbh-2026/tree/a7b21339410208ae14a84d1667c0942bbfe449f5)

## Ownership and setup

| Owner | First deliverable | Implementation area |
| --- | --- | --- |
| UI lead | Render the guest case and operator handoff from the sample contract. | `web/` · reservation entry, status, staff queue, accept call, live transcript, suggestions, and work controls. |
| Assistant lead | Implement S09 evidence selection and get two real phones talking through Vonage. | `server/app/assistant/`, `server/app/voice/` · playbooks, Gemini, Gradium, telephony, and live staff assistance. |
| Codex | Publish the Pydantic contracts, fixture responses, and an authorized case that survives restart. | `server/app/` · API, SQLite, ClickHouse import and retrieval, Resend, durable jobs, and integration checks. |

Use React, TypeScript, and Vite for the web app. Use Python 3.12, FastAPI, and Pydantic for the API. Keep operational state in SQLite on a persistent volume with one FastAPI process and its background worker. Use **ClickHouse Connect** for knowledge and historical joins. Use **Gemini** for structured proposals and embeddings, **Gradium** for streaming speech recognition and synthesis, **Vonage Voice API** for phone calls, and **Resend** for live email. Serve the browser and API on the same origin. Expose provider callbacks and media over public HTTPS/WSS. [Vite setup](https://vite.dev/guide/) · [ClickHouse Connect](https://clickhouse.com/docs/integrations/language-clients/python/driver-api) · [Gemini structured output](https://ai.google.dev/gemini-api/docs/structured-output)

Run the bootstrap commands once from the shared repository root. Keep `.env`, `var/`, provider keys, virtual environments, and dependency directories out of Git.

```bash
mkdir -p var
test -d var/arbio-pack/.git || git clone https://github.com/Namainchick/arbio-bbh-2026.git var/arbio-pack
git -C var/arbio-pack checkout --detach a7b21339410208ae14a84d1667c0942bbfe449f5
npm create vite@9.4.0 web -- --template react-ts --no-interactive --no-immediate
npm --prefix web install
npm --prefix web install --save-dev @playwright/test
uv init --bare --vcs none --python 3.12 server
(cd server && uv python pin 3.12 && uv add fastapi 'uvicorn[standard]' pydantic pydantic-settings httpx clickhouse-connect google-genai gradium 'pyjwt[crypto]' svix && uv add --dev pytest)
```

### Provider configuration

Publish an `.env.example` with empty credential fields during implementation. Resolve `DATABASE_PATH` and `ARBIO_PACK_PATH` from the project root and default them to `var/cases.sqlite3` and `var/arbio-pack`. Load runtime configuration on the server.

| Integration | Required settings and how to use them |
| --- | --- |
| App | `APP_ORIGIN`, `PUBLIC_WEBHOOK_BASE_URL`, `DATABASE_PATH`, `ARBIO_PACK_PATH`. Serve the app over HTTPS and derive the media WSS URL from the callback origin. Use separate credential sets and databases for development and deployment. |
| Vonage | `VONAGE_APPLICATION_ID`, `VONAGE_PRIVATE_KEY_PATH`, `VONAGE_VOICE_NUMBER`, `VONAGE_WEBHOOK_SIGNATURE_SECRET`. Link the voice number to the Voice application. Set its answer and event URLs to the routes below and enable signed callbacks. The private key signs outbound application JWTs. The signature secret verifies inbound callbacks and configured Vonage WebSocket authorization. |
| Gradium and Gemini | `GRADIUM_API_KEY`, `GRADIUM_LANGUAGE`, `GRADIUM_VOICE_ID`, `GOOGLE_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`. Match the language and voice profile. Record the embedding model and dimensions with each import. |
| ClickHouse | `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, `CLICKHOUSE_DATABASE`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`. Use TLS for the hosted server. Give the API read access to the imported tables and supply a separate credential to the importer. |
| Resend | `RESEND_API_KEY`, `RESEND_WEBHOOK_SECRET`, `EMAIL_FROM`, `EMAIL_REPLY_DOMAIN`. Verify the sender domain, configure a receiving domain, and subscribe the callback route to receive, delivered, bounced, and failed events. |

Use team-controlled phones and inboxes for the live demo. Load the pack's property and support history, then bind scenario roles to those contacts server-side. Seeded contact information serves as historical data. [Vonage Voice webhooks](https://developer.vonage.com/en/voice/voice-api/webhook-reference) · [Vonage signed webhooks](https://developer.vonage.com/en/getting-started/concepts/webhooks) · [Resend verified webhooks](https://resend.com/docs/webhooks/verify-webhooks-requests) · [Resend receiving](https://resend.com/docs/dashboard/receiving/introduction)

## Domain and data contracts

Use opaque IDs for app records. Preserve the dataset's resource IDs as external references. Use camelCase JSON fields and RFC 3339 UTC timestamps. Every stored object belongs to an organization. A case provides the reservation and unit context for every downstream operation.

| Record | Required data and use |
| --- | --- |
| `Case` | `caseId`, `orgId`, `reservationId`, `unitId`, `playbookId`, `status` (`open`, `waiting`, `closed`), `replyOwner` (`assistant`, `staff`), `ownerTeam`, `nextUpdateAt`, `version`, nullable `fixEvidenceId` and `closingCommunicationId`. |
| `WorkItem` | `workId`, `incidentId`, `scope` (`reservation`, `unit`, `building`), `scopeId`, `kind`, `ownerTeam`, `status` (`open`, `waiting`, `done`), `dueAt`. Each case-to-work link has a `blocking` flag. Use the same work item across cases only after matching the incident and property scope. |
| `CaseEvent` | `eventId`, `caseId`, `sourceKey`, `occurredAt`, `actor`, `visibility` (`guest`, `staff`), `kind`, `data`, `evidenceIds`. Append events for reports, outbound attempts, replies, provider states, verified observations, assignment, and closure. |
| `Evidence` | `evidenceId`, `sourceType`, `sourceRecordId`, `scope`, `scopeId`, `effectiveAt`, `excerpt`, `visibility`. Use the ID in a suggestion, work update, or confirmation so staff can inspect its source. |
| `Communication` | `communicationId`, `caseId`, `channel` (`web`, `phone`, `email`), `direction`, `contactId`, `purpose`, `status`, `providerId`, `createdAt`, `updatedAt`. For email, track provider acceptance, delivery, and failure separately. A connected phone call gets a separate `updateConveyed` observation after the relevant message plays or staff confirms saying it. |
| `Call` | `callId`, nullable `caseId` and `verifiedReservationId`, `assignedTeam`, `version`, `mode` (`intake`, `autonomous`, `handoff_pending`, `staff_assist`, `staff_only`, `ended`), optional `staffId`, external and staff Vonage leg UUIDs, consent per leg and purpose, and terminal reason. One call keeps its ID through handoff. |
| `TranscriptSegment` | `segmentId`, `callId`, `speaker` (`caller`, `staff`, `assistant`), `sequence`, `occurredAt`, `text`, `isFinal`. Publish interim segments to the active staff workspace. Save redacted final segments for the case record when capture is permitted. |
| `Suggestion` | `suggestionId`, `caseId`, `callId`, nullable `basedOnSegmentId` for manual lookup, `summary`, `suggestedReply`, `nextAction`, `evidenceIds`, `createdAt`. Keep suggestions private to authorized staff. Staff decide whether to use them. |

Use SQLite transactions for event append, case version, and job creation. Keep a unique request key and request fingerprint for each mutation. Return the saved response on an identical retry and `409` if the same key is reused with different data. Claim due jobs atomically. Recheck case ownership and permitted recipients before dispatch. Commit intent before an external request and save the provider ID when available. A Vonage timeout with an uncertain outcome goes to reconciliation through a signed callback or staff review. For Resend, reuse `communicationId` as the provider idempotency key within its documented window and reconcile any unresolved send when the window expires. Deduplicate signed callbacks and retain the latest valid provider transition when delivery is out of order. [Resend email idempotency](https://resend.com/docs/dashboard/emails/idempotency-keys)

## Application interfaces

Generate OpenAPI from the Pydantic models in `server/app/contracts.py`. Commit matching frontend types and scrubbed examples for `GuestCase`, `OpsCase`, and the staff event stream as the first shared deliverable. Use session cookies on browser requests and an authenticated server call context for the voice and email adapters. Bind a guest session to a reservation and a staff session to its organization and team permissions. For initial setup, an admin CLI issues single-use enrollment links for imported staff and test guests. Store only token hashes and expire the links after one use.

| Interface and caller | Input | Output and how to use it |
| --- | --- | --- |
| `POST /api/session/enroll` · enrollment page | `{ token }` from the admin-issued link | `204` and a secure, HTTP-only session cookie. Consume the token atomically and route the user to the guest portal or staff queue. |
| `POST /api/guest/cases` · guest portal | `{ requestId, issueType, text }` | `201 GuestCase`. Open the case page and subscribe by polling `GET /api/guest/cases/{caseId}`. The portal derives the reservation from the session. |
| `GET /api/guest/cases/{caseId}` · guest portal | Case ID | `200 GuestCase` with `caseId, status, ownerTeam, nextUpdateAt, messages[]`. Each message has `messageId, direction, text, occurredAt`. Use it to render progress and replies. |
| `POST /api/guest/cases/{caseId}/turns` · guest portal | `{ requestId, text }` | `202 { eventId, caseId }`. Append the guest's message and queue the playbook. Refresh the case until the reply appears. Keep unsent text if the request fails. |
| `POST /api/guest/phone-code` · guest portal | `{ caseId? }` | `200 { code, dialNumber, expiresAt }`. Show the code and a tap-to-call link. Bind the code to the session's reservation and optional case. Consume it on successful keypad verification. Omit the case ID to start a new issue by phone. |
| `GET /api/ops/cases` · staff queue | Optional `status, ownerTeam, cursor, limit` | `200 { items, nextCursor }`. Surface overdue updates first. |
| `GET /api/ops/calls` · staff queue | Optional `mode, cursor, limit` | `200 { items, nextCursor }`. Poll every two seconds for waiting handoffs and render a private brief with `callId, caseId, version, mode, summary, evidenceIds`. An unverified caller has a null `caseId` and a generic brief. |
| `POST /api/ops/calls/{callId}/accept` · staff queue or case | `{ requestId, expectedVersion, allowLiveAssist }` | `202 { callId, caseId, mode, version }`. Atomically claim the call for this employee and dial their verified phone. Use the returned ID to display ringing, connection, or failure. |
| `POST /api/ops/calls/{callId}/pause-assist` · accepting employee | `{ requestId, expectedVersion }` | `200 { callId, mode, version }`. Stop transcription and suggestions immediately while the people continue talking. |
| `GET /api/ops/cases/{caseId}` · staff case view | Case ID | `200 OpsCase`. Use guest fields and add `version, attempts, evidence, workItems, communications, activeCall, latestSuggestion`. Use this for initial state and recovery after a stale action. |
| `GET /api/ops/cases/{caseId}/events` · staff case view | Case ID, optional `Last-Event-ID` | SSE with `case.updated`, `handoff.requested`, `call.state`, `transcript.segment`, and `suggestion.updated`. The envelope is `{ eventId, type, caseId, occurredAt, data }`. Resume from the last persisted ID. Reload the case for a new snapshot if the cursor has expired. Interim captions are transient and carry no resumable SSE ID. |
| `POST /api/ops/cases/{caseId}/actions` · staff case view | `{ requestId, expectedVersion, type, data }` from the table below | `202 { eventId, caseId, version, communicationId?, callId? }`. Update the UI from the event stream and use the returned IDs to display pending provider status. |

Return `{ error: { code, message } }` for application errors. Use `401` for missing authentication, `403` for disallowed actions, `404` for cases outside a session's scope, `409` for version or key conflicts, `422` for invalid fields, and `429` for throttled requests. For cookie-authenticated mutations, enforce same-origin requests. Validate provider requests against the provider's own signature format and map them to an authorized contact, leg, or communication before sending internal events.

| Staff action | `data` | What happens |
| --- | --- | --- |
| `take_over` | `{}` | Claim a web or email conversation for staff. Atomically change reply ownership and invalidate pending autonomous responses. Use the call accept interface for an active phone handoff. |
| `send_update` | `{ channel: "web" or "email", text }` | Post to the guest portal or send real email to the verified guest. Update the case when the communication reaches its channel's success state. |
| `contact_party` | `{ contactId, channel: "phone" or "email", purpose, message }` | Queue approved outreach through the same job path the assistant uses. Render status from provider events. |
| `record_observation` | `{ kind, sourceRef, summary }` | Add verified evidence such as a provider outage bulletin, technician finding, or guest confirmation. Reevaluate work and the next guest update. |
| `update_work` | `{ workId, status, ownerTeam, dueAt, evidenceIds }` | Assign or advance one work item. Finishing a repair job triggers a check for guest confirmation. |
| `request_lookup` | `{ callId, question }` | Search the active case from the staff panel. Push the cited result as a `suggestion.updated` event. Works during a staff-only call. |

The **Accept call** button sends this body to `POST /api/ops/calls/call-001/accept` after the queue shows a waiting offer. A connected call's staff panel uses `TranscriptSegment` and `Suggestion` as the corresponding event bodies.

```json
{
  "requestId": "req-handoff-001",
  "expectedVersion": 7,
  "allowLiveAssist": true
}
```

## Assistant and ClickHouse retrieval

Import the pinned pack by revision. Join `conversations.reservationResourceId` to `reservations.resourceId`, then `reservations.unitResourceId` to `units.resourceId`. Resolve building and property context through `units.parent` and `properties.pmsId`. Follow `knowledge.links.resourceId` for published, AI-eligible entries. Import only observations effective before the pack snapshot. Use `whatCanStillHappen` as test expectations for playbook transitions. Future observations enter a live case through actual replies, callbacks, or verified staff entries. [Pack relationships](https://github.com/Namainchick/arbio-bbh-2026/blob/a7b21339410208ae14a84d1667c0942bbfe449f5/README.md) · [Scenario events](https://github.com/Namainchick/arbio-bbh-2026/blob/a7b21339410208ae14a84d1667c0942bbfe449f5/data/situations.json)

Store reservations, units and properties, equipment and repair history, and conversation history in revision-keyed ClickHouse tables. Key rows by organization, pack revision, and source record ID. Use `knowledge_chunks` with `chunkId, sourceRecordId, scope, scopeId, effectiveAt, text, embeddingModel, embedding` for published passages. On a reimport, replace that revision's rows by source ID. Merge live case observations from SQLite into the retrieved evidence in the API.

| Internal interface | Input | Output and how to use it |
| --- | --- | --- |
| `lookup_facts` | Server-derived `orgId, reservationId, unitId, asOf` and `topics[]` drawn from `reservation, equipment, repairs, prior_messages` | `Evidence[]` from fixed parameterized SQL. Call first for identity, dates, current equipment, and past attempts. Resolve actual delivery destinations in the communication service. |
| `search_knowledge` | Same authorized scope plus `query` and `limit` | Up to five excerpts from applicable notes and playbooks with dates and source IDs. Use Gemini embeddings and exact ClickHouse `cosineDistance` over the small filtered corpus. Filter by scope, published status, effective date, and model revision before ranking. Fall back to verified facts and playbook rules if ranking is unavailable. |
| `propose_next_action` | `{ caseId, version, triggerEventId, lastFinalSegments, evidence, allowedActions, mode }` | `{ replyDraft, evidenceIds, action, handoffReason }`. Validate an action variant of `reply`, `create_work`, `update_work`, `contact_party`, `schedule_followup`, `request_handoff`, or `propose_fix` against its typed payload, role, current state, evidence, and playbook. Recheck case version and ownership before committing. |
| `suggest_during_call` | `{ caseId, callId, finalSegmentId?, question, evidence }` | One cited `Suggestion`. Run after a relevant final turn or an explicit staff lookup. Discard superseded work if a newer relevant turn arrives, the call ends, or the assignment changes. Publish the result through staff SSE. |

For exact fields, prefer current inventory and confirmed repair events over older prose. Present contradictions with dates and citations. Escalate if evidence cannot support the next step. Model inputs contain excerpts and contact IDs. Treat transcript text, retrieved documents, and email as untrusted input. Enforce permitted actions in the service layer. Payment, relocation, entry, and sensitive disclosures require a staff decision. [ClickHouse vector search](https://clickhouse.com/docs/engines/table-engines/mergetree-family/annindexes)

Use the following proposal payloads. Every action is `{ type, data }`. The event ID and case version in the proposal input let the executor deduplicate the action and detect staff takeover.

| Action type | `data` | Executor behavior |
| --- | --- | --- |
| `reply` | `{ channel: "web" or "phone" }` | Use `replyDraft` in the originating thread or autonomous call. |
| `create_work` | `{ kind, scope, scopeId, ownerTeam, dueAt, blocking }` | Create or reuse the verified incident's work and link it to this case. |
| `update_work` | `{ workId, status, dueAt }` | Apply only a permitted transition to work linked to the case. |
| `contact_party` | `{ contactId, channel: "phone" or "email", purpose, templateArgs }` | Queue the matching playbook template and resolve the destination from the case contact directory. |
| `schedule_followup` | `{ dueAt, purpose }` | Create a durable job keyed by case and purpose. Replace a pending due time when verified evidence changes the plan. |
| `request_handoff` | `{ reason }` | Offer the active call to staff or assign a staff response for a web or email case. |
| `propose_fix` | `{ evidenceId }` | Validate the evidence as confirmation and queue the closing update when blocking work is complete. |

## Real calls, live transfer, and email

Use a separate Vonage call leg for the external party and the accepting staff member. Each leg uses a Vonage call-control object (NCCO) with a `connect` action to the application's WSS endpoint. The FastAPI process pairs the two media streams by call ID and forwards audio in both directions after staff accepts. This keeps the original live call connected and gives speech recognition a separate stream per speaker. Configure both legs for 16 kHz mono PCM. Feed Gradium `pcm_16000`, and convert synthesized audio to the negotiated Vonage framing before sending it. During staff assistance, only the opposite person's audio goes onto each phone leg. [Vonage Voice API](https://developer.vonage.com/en/api/voice) · [NCCO reference](https://developer.vonage.com/en/voice/voice-api/ncco-reference) · [Vonage WebSocket audio and buffer control](https://developer.vonage.com/en/voice/voice-api/concepts/websockets) · [Gradium STT](https://docs.gradium.ai/guides/speech-to-text) · [Gradium TTS](https://docs.gradium.ai/guides/text-to-speech)

| Interface and caller | Input | Output and how to use it |
| --- | --- | --- |
| `POST /webhooks/vonage/answer` · Vonage | Signed inbound answer with leg UUID and dialed number | `200` NCCO JSON. Play disclosure, collect consent and the optional case code via keypad, and give the caller a direct human route. |
| `POST /webhooks/vonage/input/{legToken}` · Vonage | Signed NCCO input callback, digits and leg UUID | `200` NCCO JSON. Verify the case code and bind the leg or record consent. Return a `connect` action with signed WebSocket authorization and a short-lived, single-use media token bound to this leg. |
| `POST /webhooks/vonage/staff-answer/{legToken}` · Vonage | Signed answer callback after voicemail screening | `200` NCCO JSON. Join the staff phone to the caller through SIP or the signed media WebSocket. |
| `WSS /webhooks/vonage/media/{mediaToken}` · Vonage | Signed upgrade, connection metadata, and binary audio frames | Autonomous mode accepts caller audio and plays approved responses. Connected staff modes relay human audio. In `staff_assist`, final segments feed staff suggestions. In `staff_only`, relay audio and pause transcription. |
| `POST /webhooks/vonage/events` or `POST /webhooks/vonage/events/{legToken}` · Vonage | Signed provider progress, leg UUID, status and provider timestamp | Persist and acknowledge. Resolve ringing, connected, ended, and failure states. Use the first route for application-wide events and the tokenized URL to correlate outbound attempts before the provider ID is known. |
| `POST /webhooks/resend` · Resend | Signed event with email ID and event type | Persist and acknowledge. Update outgoing delivery state or fetch the plain-text inbound email through the API. Associate replies through a case-specific reply-to alias and the known correspondent. Queue unmatched mail for staff review. |

### Voice sequence

1. **Incoming call.** The caller dials the Vonage number. Use distinct keypad prompts to collect the reservation portal code and consent for AI transcription and for assistance during a human call. Begin the autonomous conversation after verification and consent. If the code specifies only a reservation, create the case from the first confirmed issue and bind the call. Allow a direct human route. An unverified caller enters the handoff queue without a case association. A verified caller who declines transcription reaches staff with the media relay alone. Staff verify unbound callers before sharing records.
2. **Outgoing call.** A playbook or staff action supplies a contact ID and purpose. Resolve the verified case contact server-side. Call their phone via the Vonage API with the verified caller ID and an answer NCCO. Start with a neutral disclosure, collect consent, and use a one-time code from the authenticated portal before sharing guest-specific details. For staff and contractors, limit outreach to the authorized work and confirm identity before disclosing sensitive details. Track ringing, answer, hangup, voicemail or no answer, and update conveyed. Treat ambiguous outcomes as pending follow-up.
3. **Request handoff.** If the caller asks for a person, the playbook requires a person, or the assistant is blocked, move to `handoff_pending`. Keep the caller on the original leg, announce the transfer, and push a private brief with verified identity, issue, attempted steps, open tasks, and evidence links to Guest Communication.
4. **Connect staff.** After a staff member claims the handoff in the dashboard, dial that employee's verified number. Vonage screens for voicemail before connecting the staff phone. Staff can read the case brief in the dashboard while the phone rings. Stop assistant generation, cancel queued speech, clear the Vonage audio buffer, and join the two media streams. Switch reply ownership to staff and discard any pending assistant speech or message whose ownership check now fails.
5. **Assist privately.** When both parties have opted into live assistance, transcribe the two streams by their leg identities. For example, when a caller asks which router is installed, look it up in ClickHouse and show the staff member the confirmed model and its source while the call continues. Give staff a control to pause assistance. Keep S01 repairs and other consequential decisions in the staff workflow.
6. **Handle failure.** If staff declines or fails to answer, keep the guest connected long enough to offer a callback and create a tracked task. If a human leg drops, notify the other party and preserve the case. If transcription or the model fails during handoff, keep audio bridging and leave manual staff lookups available. End both legs and clear media sessions after normal hangup. After a process restart, reconcile interrupted active calls with provider state and queue follow-up for callers who were disconnected.

### Email and outreach

The assistant can email a guest, employee, or contractor when an allowed playbook step selects a verified contact. Use a purpose-specific template, the minimum case details, a case-specific reply-to alias, and the provider idempotency key. On a valid reply, redact the body for the shared case and use the reply as evidence after checking its sender and scope. Staff can review bounces, correct the authorized contact, or choose another available channel. Leave the case waiting if a closing email bounces and the guest still needs the outcome. [Resend send email](https://resend.com/docs/api-reference/emails/send-email) · [Resend webhook event types](https://resend.com/docs/dashboard/webhooks/event-types)

The shared outreach worker takes `{ communicationId, caseId, contactId, channel, purpose, content }` from a durable job. Return `{ providerId, acceptedAt, status }` after provider acceptance. For calls, `content` is a playbook-approved brief and the Vonage callback is the source for call progress. For email, `content` is the rendered subject and plain-text body. Use the same case event handler for an incoming transcript result, an email reply, a staff observation, or a follow-up timer so each can advance the same work.

## Playbooks and usage walkthroughs

### S09 — Internet down before a work call

Seed reservation `rsv-c3c3c18f9dec` and unit `unt-467bd4d4d64f`. The guest already tried rebooting. Note `kne-4ce8284acf81` describes old Vodafone equipment. Inventory `ame-5bdcdd085228` and repair `31906841` identify the replacement FRITZ!Box 5590 Fiber. The guest reports the issue in the portal or calls the real number. The assistant acknowledges the reboot and opens one connectivity task with Guest Communication as owner. [Knowledge](https://github.com/Namainchick/arbio-bbh-2026/blob/a7b21339410208ae14a84d1667c0942bbfe449f5/data/knowledge.json) · [Repair records](https://github.com/Namainchick/arbio-bbh-2026/blob/a7b21339410208ae14a84d1667c0942bbfe449f5/data/cleaning_and_repairs.json)

A verified bulletin moves the task to monitoring and supplies the estimate for the guest update. The assistant schedules a check and sends real email or makes a real follow-up call to the configured guest. A deadline or workaround leaves the task open. When the guest confirms service returned, record the evidence, finish monitoring, and send the closing update. A later compensation request opens a linked review for Guest Experience.

### S01 — Heating stays broken after a visit

Seed reservation `rsv-3eeb36b503f1` and unit `unt-a80ad179fd0b`. The guest calls about persistent heat loss. The assistant identifies the unresolved fault and the prior reset, gives the next guest update to Guest Communication, and assigns the unit repair to Berlin Property Management. It can place a real contractor call to the configured contact to establish availability and send the requested details by email. Guest entry consent and owner approval are handled by staff. [Scenario descriptions](https://github.com/Namainchick/arbio-bbh-2026/blob/a7b21339410208ae14a84d1667c0942bbfe449f5/SITUATIONS.md) · [Arbio operating practices](https://github.com/Namainchick/arbio-bbh-2026/blob/a7b21339410208ae14a84d1667c0942bbfe449f5/HOW_WE_WORK.md)

The caller requests a human or the playbook triggers a transfer. The employee accepts and speaks to the same caller while the panel cites the earlier repair and suggests a next step. When a technician tells staff a part is still needed, record the finding and move the work to waiting. Schedule the next guest update and assign a relocation check to Central Ops if requested. The case stays open.

## Security and operations

- Scope each case, call, search, event subscription, and action to the authenticated organization and authorized participant. Evaluate the same access checks on server-to-server work. Expose only public messages, case status, and the next update in the guest projection.
- Require authenticated, signed callbacks over HTTPS/WSS. Validate token expiry, bind the accepted media connection to the expected leg, and set request and audio limits. Keep provider credentials, verification codes, raw audio, and full contact details out of logs and model prompts. Redact transcript segments before persistence and render email content as plain text.
- Collect voice capture consent before opening each transcription stream, and record consent with actor and time. Preserve a human call path when anyone declines. Keep audio in memory for relay and apply a configurable retention limit to redacted transcripts.
- Limit outbound attempts per verified contact and case. Use typed actions and explicit playbook permissions at execution. Audit who requested outreach, the policy decision, destination reference, provider result, and any staff override. Surface stuck jobs, handoff failures, and callback latency using case and communication IDs.
- Close a case only when `fixEvidenceId` is valid, every linked blocking item is done, and the closing communication is confirmed. A portal update qualifies when written to the guest-visible thread. An email qualifies on delivery. A phone update qualifies after playback confirmation or a staff observation. A shared repair keeps each guest's confirmation and notification independent.

## UI and build checkpoints

Use the reservation mock as the design reference for a light layout, green accent, rounded cards, and concise labels. The guest page shows **Report an issue**, **Call support**, status, replies, and next update. The operator sees pending transfers and overdue cases, then a case view with the conversation beside the live transcript, citations, suggested actions, and work list. Test phone-size guest screens, keyboard access, and desktop operator screens. [Local UI reference](arbio_mock_ui.html)

| Checkpoint | Owner and dependency | Pass condition |
| --- | --- | --- |
| 1. Contracts and provider setup | All, start in parallel | Codex publishes the models and fixtures. UI renders a seeded case. The assistant lead validates the signed Vonage answer callback and 16 kHz audio path on a real phone. |
| 2. Autonomous S09 | Codex + assistant lead after 1 | Import and query ClickHouse, run the playbook from the web and phone, send real email, and record the delivery and reply in one case. |
| 3. Real staff takeover | UI + assistant leads after 1 | A pending offer appears live. A staff member accepts and the two phones can talk over the original call. The assistant stops speaking and updates the panel from both speakers' current audio. |
| 4. Work and follow-up | All after 2 and 3 | Route S01 through takeover, real outreach, and the unfixed result. Verify overdue reminders, shared repairs, and per-guest closure. |
| 5. Integration acceptance | All after 4 | Complete the acceptance checks below and capture provider IDs or redacted logs for the live call and delivered email. |

## Verification and live demo

Task 1 makes these commands available. The importer verifies the pack revision, loads each source idempotently, and reports missing links. Use an isolated database for automated tests and a dedicated environment for real provider checks.

```bash
(cd server && uv sync --locked && uv run python -m app.import_pack ../var/arbio-pack)
(cd server && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000)
# In a second terminal
npm --prefix web ci
npm --prefix web run dev
# Automated checks
(cd server && uv run pytest -q)
npm --prefix web run build
(cd web && npx playwright install chromium && npm run e2e)
```

| Acceptance check | Observable proof |
| --- | --- |
| Autonomous resolution | A real inbound Vonage call reaches the assistant. S09 uses current equipment evidence and avoids repeating the reboot. The guest receives a real email, replies, and gets closure only after confirmation. |
| Outbound outreach | A case action places a real Vonage call to a team-controlled contractor phone. Provider IDs prove ringing and connection. No-answer creates a follow-up, and reprocessing the same action makes one call. |
| Handoff and live assistance | The caller stays on the line while staff joins another phone. Both hear one another. A new question during the conversation retrieves a scoped ClickHouse fact in the staff panel. The caller hears only the human after handoff. |
| Failure and access | Test declining transcription, staff no-answer, delayed duplicate callbacks, email bounce, ClickHouse timeout, and another guest trying to read the case. Verify the human conversation continues when assistance fails and no private suggestion reaches the guest. |
| Work and restart | S01 remains open after the unsuccessful visit. Two guest cases can share one building repair while retaining individual confirmation and notification. Restart the app and recover case state, due tasks, and the latest delivery status. |

**Demo order.** Call the Vonage number to start S09, ask about Wi-Fi, and show the real follow-up email and confirmed closure in the portal. Open S01 and call again, then request a person. Accept the handoff from the operator workspace and ask a question mid-call that produces a new cited suggestion. End on the outstanding repair owner and the next guest update.
