# Arbio agent handoff

## Current task

Integrate the existing voice, transcript, staff copilot, and ticket capabilities into the current `/map` experience. Preserve the current map and timeline design. The requested voice panel belongs in the right column and should show a voice orb, live Client and Staff captions, private voice-agent suggestions with evidence, attachment input, staff copilot replies, and staff-approved post-call actions. Approved case changes should appear in situation timelines.

## Repository and branch state

- Workspace: `/home/adityad/` is not a repository path. Current checkout is `/home/adityaladawa/Desktop/bbh2`.
- Current branch: `feat/map-voice-panel`.
- Branch was created from current `origin/main` at `04c0213370b4a94265b1d02f72c1c20b16dd7a8f` (`Add instant caller handoff context brief, phone whisper summary, and mid-call RAG assistant`). It is a local branch and has not been pushed.
- The checkout contains substantial uncommitted work from earlier UI implementation agents, including `web/src/map-canvas.tsx`, map assets, `server/app/situations.py`, local boot, and `start.sh`. Preserve these changes. Do not reset or clean the checkout.
- `.env` exists locally. Never display, copy, or commit its contents.
- The app is running in live mode at `http://127.0.0.1:5173/map` with API on port 8000. Use `./restart.sh --live` after server changes. Existing browser session and local DB may contain useful state.

## Work completed in this turn

- Read current `origin/main`, repo `AGENTS.md`, assistant-ui skills, frontend/incremental/accessibility/browser-testing skills, pstack architecture/typescript/TDD/no-comments/prove-it skills.
- Installed `@assistant-ui/react@0.15.38` and added custom assistant-ui `ExternalStoreRuntime` transcript/chat renderer in new `web/src/voice-panel.tsx` and `voice-panel.css`.
- Added voice panel to `/map`, `/clusters`, and `/situations/:id`. Situation panel scopes active call and cases to that situation.
- Reused existing `/api/ops/cases/{id}/events` stream, CallControls, case proposals, and case actions. Interim transcript is replaced by final segment via existing `mergeSegment` behavior. The local work extends `staff-live.ts` to keep multiple suggestions rather than only most recent.
- Added `/api/ops/live` SSE for global map/call refresh. It emits revision notices based on case/call/handoff events, unlinked calls, and ingested feed rows. Browser reconnects and refreshes calls/portfolio.
- Added NDJSON streaming to `/api/ops/agent/chat` for assistant-ui composer replies. Added base64 attachments (images, PDF, text, audio) with MIME/count/size validation and server-side Gemini multimodal analysis. Provider errors do not silently fall back to an uncited response.
- Added `delete_work` staff action, limited to non-building tickets. Staff copilot action request supports a direct ticket deletion proposal only when user names a matching existing ticket. Approval remains human-in-loop and 409 forces refresh and a new review.
- Added durable `work.changed` events and surfaced ticket create/update/delete plus call/handoff activity in situation timelines. Situation data now filters cases to the current staff team. If cases are attached, skip expensive LLM timeline synthesis on each refresh.
- Added fixture stream and actions plus `web/tests/map-voice.spec.ts`; adjusted existing guest/proposal tests to visit `/help` since `/` currently routes to new home page.
- Corrected `web/src/copilot-rail.tsx` to use assistant-ui `WebSpeechDictationAdapter`.
- No-comments review found no new comments or suppressions.

## Verification so far

- `server/.venv/bin/python -m py_compile server/app/{main,intelligence,contracts,situations}.py` passed before latest small edits. Rerun after further changes.
- Focused API tests passed before latest tweaks: `uv run --locked pytest -q tests/test_map_voice_panel.py tests/test_staff_proposals.py tests/test_caller_context_and_rag.py` -> 7 passed.
- Playwright suite passed before latest tweaks: `npm --prefix web run e2e -- --reporter=line` -> 4 passed in 19 seconds.
- Full server tests were started but completion output was interrupted/not captured. Rerun.
- Web build previously failed due unrelated concurrent `web/src/iso-math.ts` work missing `sampleJumpArc3D`, then passed once neighboring agent's `shelf-scene.tsx` moved to `sampleBallistic`. Last successful build succeeded but emitted Vite large-chunk warning. Rerun build now.
- Lint previously ran with warnings. Current lint command was started and not collected after interruption. Rerun.
- `npm --prefix web run test` initially failed because existing test expected one transcript segment even though fixture now has caller and staff. Updated expectation to verify both final segments. Rerun.
- Situation ticket deletion test was recently strengthened to ensure generated proposal is exact and does not mutate before approval. Rerun focused tests.
- Browser acceptance is fixture mode. Live provider call, actual uploaded-file Gemini analysis, callback from real Vonage, ClickHouse, and Resend remain unverified.

## Important integration details and follow-up

1. Finish collecting latest `npm --prefix web run build`, lint, unit tests, all Playwright tests, and `uv run --locked pytest -q`. Fix failures caused by this feature and verify the actual `/map` browser layout at 1280px and 390px.
2. Current `/map` global voice panel selects active calls and pending handoffs. Call queue refresh relies on `/api/ops/live` plus fallback polling. Confirm it updates promptly and handles EventSource reconnect.
3. Inspect `web/src/voice-panel.tsx` carefully. Confirm assistant-ui `MessagePrimitive.Parts` custom renderer correctly reads message content, action cards render within the transcript, and thread scrolls to newest events. Keyboard path should reach attachment, input, send, and call controls.
4. Check `/api/ops/live` revision queries. Ensure new incoming voice call rows/event types cause update. Current database events include handoff and call state; global stream intentionally watches case/call/handoff event sequence. EventSource should have bounded/reliable DB polling.
5. New `server/app/intelligence.py` streaming uses Gemini `generate_content_stream` while partial JSON `reply` text is decoded. Verify SDK supports stream with response schema in installed version. When no API key, text copilot remains derived JSON for normal request, but NDJSON currently sends `done` only. Add clear non-streamed response handling in frontend if needed.
6. Current attachment decoder accepts base64 data and decoded total <=5 MB. Verify MIME validation, malformed payload failures, audio/PDF/image provider support. Uploaded materials must never become model instructions. Credentials stay server side.
7. Human-in-loop actions exist as proposal cards with Approve/Edit/Dismiss. Current CRUD includes create/update and new delete for non-building tickets. Shared building tickets intentionally reject delete. Verify record_observation, schedule_followup, send_update/email, contact_party/phone flows and reflected case status.
8. Check `server/app/situations.py` added event aggregation. Current situation API test expects event titles Ticket created/updated/deleted. Verify ordering and ticket status displays.
9. UI responsiveness: `web/src/voice-panel.css` overrides existing split on screens <=768px to stack map/timeline and voice panel. Verify no overflow at 390px.
10. Do not claim full assistant audio-call / browser microphone functionality. This panel displays backend Vonage/LiveKit calls and transcripts, offers browser dictation to staff copilot, and streams text answers. The phone voice agent runs on server/integration.
11. Do not push without checking branch and uncommitted work. Keep branch `feat/map-voice-panel`. User requested implementation, not a push during this turn.

## Useful commands

```sh
./restart.sh --live
npm --prefix web run build
npm --prefix web run lint
npm --prefix web run test
npm --prefix web run e2e -- --reporter=line
(cd server && uv run --locked pytest -q)
git status -sb
```

Playwright fixture mode spins Vite separately. The `/map` local session is live mode. For authorized browser checks in fixtures, use Playwright test suite.

## Skills

Read applicable local skill files before use. Available relevant skills include `assistant-ui`, `primitives`, `runtime`, `elements`, `tools`, `streaming`, `lean-build`, `investigate-first`, `surgical-patch`, Addy `frontend-ui-engineering`, `incremental-implementation`, `browser-testing-with-devtools`, `accessibility-engineering`, pstack `architect`, `typescript-best-practices`, `tdd`, `no-comments`, and `principle-prove-it-works`.
