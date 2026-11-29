# Arbio Copilot

Guest support for short-term rentals. Guests can report a problem online or by phone. Staff see the conversation, what has already been tried, and who owns the next action in one case.

Built for Arbio's **From Guest Problem to Fixed** challenge at {Tech: Europe}'s Big Berlin Hack, 28–29 November 2026. The challenge asks teams to resolve routine guest problems, assist a person during a live conversation, and keep work assigned through resolution. [Event](https://luma.com/bbh) · [Challenge brief](https://hackathons.techeurope.io/dashboard/hackathons/big-berlin-hack-350-builders-from-all-over-europe?tab=competition) · [Arbio data pack](https://github.com/Namainchick/arbio-bbh-2026)

## Product preview

| Guest support | Staff case workspace |
| --- | --- |
| Report a problem and see its latest update. | Review the timeline, check the evidence, and assign work. |
| *Screenshot pending the UI merge.* `docs/images/guest-support.png` | *Screenshot pending the UI merge.* `docs/images/staff-case-workspace.png` |

## Quick start

Install Git and Node.js 22.12 or later with npm. The fixture demo runs locally with sample cases and needs no provider credentials.

```sh
git clone https://github.com/DarshanScripts/big-berlin-hack.git
cd big-berlin-hack
npm --prefix web ci
npm --prefix web run dev -- --mode fixtures --host 127.0.0.1 --port 5173 --strictPort
```

| View | Open |
| --- | --- |
| Guest support | [Report an issue](http://127.0.0.1:5173/) |
| Staff overview | [Issue clusters and scenario timelines](http://127.0.0.1:5173/ops) |
| Staff queue | [Active cases and handoffs](http://127.0.0.1:5173/ops/queue) |

Open the queue to try a sample handoff. Fixture changes reset when Vite restarts. For persistent cases, install Python 3.12 and uv, then follow the [live setup and enrollment guide](server/README.md#run-locally).

## How it works

- **Guest support.** Open a case tied to a reservation, use property records to answer routine questions, and keep follow-up in the same conversation.
- **Staff assistance.** Accept a handoff, review the transcript and cited evidence, then approve suggested actions. Live assistance depends on the voice route and its consent flow.
- **Case operations.** Assign work to a team at reservation, apartment, or building scope. Closure requires completed blocking work, recorded guest confirmation, and a final guest update.

```mermaid
flowchart LR
    Web["Guest and staff web app"] <-->|HTTP and staff events| API["FastAPI case service"]
    API --- SQLite[("SQLite · case state and imported timeline")]
    API -.-> CH[("ClickHouse · evidence retrieval")]
    API -.-> Gemini["Gemini · replies and suggestions"]
    Vonage["Vonage Voice"] <-->|Direct voice route| API
    API -.-> Gradium["Gradium · speech"]
    API <-->|Email and delivery events| Resend["Resend"]
```

SQLite stores case state, work items, and the imported synthetic timeline. ClickHouse supports scoped evidence retrieval when configured. Gemini supplies model-backed replies, summaries, and suggestions. The direct Vonage route uses Gradium for speech. The optional LiveKit worker adds a separate SIP route. [Data and provider setup](server/README.md#data-and-provider-configuration) · [Phone worker guide](integrations/phone-agent/handoff.md)

## Repository guide

| Path | What to find |
| --- | --- |
| [`web/`](web/README.md) | React, TypeScript, Vite, and Zod. Fixture walkthroughs, lint, build, and Playwright checks. |
| [`server/`](server/README.md) | Python, FastAPI, and Pydantic. Dataset import, SQLite, ClickHouse, OpenAPI, webhooks, and pytest. |
| [`integrations/phone-agent/`](integrations/phone-agent/handoff.md) | LiveKit SIP worker, provider configuration, and phone rehearsal. |
| [`plan.md`](plan.md) | Challenge scenarios and acceptance criteria. |

Keep environment files, provider credentials, and enrollment links out of Git. Start with the [example environment file](.env.example) when configuring providers.
