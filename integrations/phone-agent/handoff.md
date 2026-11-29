# Gradium and LiveKit phone agent handoff

This Python worker receives inbound calls and makes interactive callbacks. Vonage handles the telephone legs. LiveKit bridges SIP audio to the worker. Gradium transcribes the caller and speaks replies from Gemini 4 Carbon. An inbound call waits for the caller to speak. On a callback, the agent opens with a generated fact, then listens for questions and follow-ups.

## Run the worker

Use Python 3.12 and uv. From the repository root:

```sh
cd integrations/phone-agent
uv sync --python 3.12 --locked
cp .env.example .env
```

Fill in `.env` using the table below. Run the worker in one terminal and the phone commands in another. The worker must stay online to answer or join calls.

```sh
uv run python -m phone_agent.worker start --drain-timeout 0
```

Wait for `registered worker`. The integration reads its own `.env` first and uses the process environment for settings absent from the file. The worker connects outbound to LiveKit Cloud. The direct SIP path requires no public FastAPI endpoint or ngrok tunnel.

## What to share with the teammate

Put provider values in `integrations/phone-agent/.env`. The branch contains an [empty template](.env.example). Share values securely and keep the actual `.env`, the Vonage private key, and the callback SIP username out of Git.

| Used for | Variables |
| --- | --- |
| Worker and LiveKit route setup | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`. Use values from the same LiveKit Cloud project. |
| SIP routing | `LIVEKIT_SIP_HOST` from LiveKit Project Settings. Enter the hostname without `sip:`. `LIVEKIT_AGENT_NAME` defaults to `bbh-phone-agent`. The dispatch rule must name the same worker. |
| Voice input and output | `GRADIUM_API_KEY`. `GRADIUM_LANGUAGE=en` by default. `GRADIUM_VOICE_ID` is optional. |
| Conversation | `GOOGLE_API_KEY` with Gemini 4 Carbon access. `GEMINI_MODEL` defaults to `gemini-4-carbon`. |
| Rehearsal numbers | `VONAGE_VOICE_NUMBER` for the owned voice-capable DID, and `PHONE_AGENT_TEST_HANDSET` for the single approved rehearsal handset. Use E.164 with a leading `+` for both. |
| Vonage number setup via API | `VONAGE_API_KEY` and `VONAGE_API_SECRET`. These are the account key and account secret. Required only for `forward-inbound`. |
| Outbound callback | `VONAGE_APPLICATION_ID` for a Voice API app on the account, `VONAGE_PRIVATE_KEY_PATH` to that app's signing key, and `LIVEKIT_CALLBACK_SIP_USER`. Deliver the private key file separately and keep the path in `.env`. Relative paths are resolved from this integration directory. |

Generate a private callback SIP username for a fresh route and save the output as `LIVEKIT_CALLBACK_SIP_USER`.

```sh
uv run python -c "import secrets; print('bbh-facts-' + secrets.token_hex(16))"
```

Vonage signed webhook secrets, Resend keys, and ClickHouse credentials are used by other parts of Arbio. This worker and the inline Vonage call flow use the credentials listed above.

## Receive a call

Use a dedicated test DID. `setup-inbound` creates a LiveKit trunk restricted to `PHONE_AGENT_TEST_HANDSET` and a dispatch rule with an individual room per call. `forward-inbound` can set the Vonage number's SIP destination after verifying ownership and the LiveKit route. It stops on existing forwarding or application links that need review.

```sh
uv run python -m phone_agent.telephony setup-inbound
uv run python -m phone_agent.telephony forward-inbound
```

To configure forwarding in Vonage instead, use `sip:<VONAGE_VOICE_NUMBER>@<LIVEKIT_SIP_HOST>` as the SIP destination and keep the `+` in the number. The phone number's Vonage forwarding takes precedence over the linked Voice application's answer flow. Keep the rehearsal DID separate from the guest support line.

From the allowed handset, dial the Vonage DID. Say hello when the call connects, then ask a follow-up. The rehearsal uses a caller allowlist and skips PIN entry.

## Get an interactive callback

Use a Vonage application with Voice enabled and its RSA private key. The Voice API request includes its call flow inline.

```sh
uv run python -m phone_agent.telephony setup-callback
uv run python -m phone_agent.telephony callback
```

Answer the call from the Vonage number. Wait for the opening fact, then interrupt or ask a follow-up. Vonage bridges the answered handset into a separate LiveKit SIP route through a `connect` action. The dispatch metadata `facts-callback` tells the worker to speak first. Every later turn uses the same live Gradium and Gemini session.

The callback command places a real call to the one configured handset. It prints the Vonage call ID after acceptance. Check that ID in Vonage Voice Logs and look for the `sip-facts-` room in LiveKit if the handset remains silent. Check provider status before retrying after a timeout.

## Reuse the existing rehearsal

If you are using the existing rehearsed LiveKit project and Vonage routes, get their settings from the owner and skip the route setup commands. The existing dispatches expect `LIVEKIT_AGENT_NAME=voice-boilerplate`. Stop the previous worker for that name before starting this one. Reuse the callback application's ID, its matching private key file, and the existing callback SIP username.

## Integrate with Arbio

- Keep the case service as the owner of reservation verification, consent, case state, and human handoffs. The worker entry point is [phone_agent/worker.py](phone_agent/worker.py). The call and provisioning functions live in [phone_agent/telephony.py](phone_agent/telephony.py).
- Use the [authenticated case API contract](../../server/README.md) when adding Arbio tools. Load `VOICE_SERVICE_TOKEN` server-side for that work. Connect a verified call to its case before reading or changing case data. Map transcript events only after the app records consent. Replace the random fact opener with the agreed Arbio introduction when integrating the product flow.
- Route setup reuses matching resources and stops at conflicts. When migrating an existing rehearsal, review its LiveKit rules and update the agent name in both dispatch and worker settings. Run a single worker configuration for that name in the same project while testing.

## Checks

```sh
uv run pytest -q
uv run python -m phone_agent.telephony --help
```

The original rehearsal verified live inbound SIP and an outbound handset callback. On the callback the agent's synthesized speech preceded the first caller turn. The feature branch has local fixture checks and a worker startup check. Repeat the two handset checks using your own project and credentials after provisioning.

[LiveKit inbound trunk and dispatch](https://docs.livekit.io/telephony/accepting-calls/workflow-setup/) · [Vonage Numbers API](https://developer.vonage.com/en/api/numbers) · [Vonage SIP connect action](https://developer.vonage.com/en/voice/voice-api/ncco-reference#sip-the-sip-endpoint-to-connect-to)
