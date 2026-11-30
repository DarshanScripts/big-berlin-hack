# Arbio Copilot

Arbio Copilot connects guest support with property operations. It keeps what the guest reported, what staff found, who owns the follow-up, and what the guest was told in one case.

[Run locally](#run-locally) · [Read the phone demo script](DEMO.md)

![Arbio home page with an illustrated property portfolio and demo ticket board](docs/screenshots/home.png)

## Features

| Feature | How it works |
| --- | --- |
| Guest portal and phone support | Guests submit reports, reply in the portal, or get a one-time code to link a phone call to their reservation. The voice agent can answer routine questions from the stay, equipment, and repair records. |
| Staff handoff | Staff see the caller’s issue, what the agent already said, and what has been tried before taking over. With caller consent, the voice panel shows Client and Staff captions and private suggestions during the call. |
| Evidence and staff copilot | Staff can inspect the records cited in a suggestion and ask follow-up questions. The copilot can take supported images, PDFs, audio, and text attachments when configured. |
| Portfolio triage | Switch between a building map and a plot organized by urgency and priority. Open a situation timeline to review guest messages, calls, repairs, and approved ticket changes. |
| Tickets and follow-ups | Create or update work with an owner, scope, due time, and status. Review suggested actions before approving them. Track technician findings, schedule follow-ups, and keep unresolved work visible across shifts. |
| Guest updates and closure | Post updates in the portal or send email with a configured provider. Staff can track delivery status. The closure workflow checks for confirmation, completed blocking work, and a closing update. |

## Demo

- **Wi-Fi outage · Kanalblick 1.2.** Henrik calls before a client meeting. The voice agent opens a connectivity check and records when Henrik confirms he is back online.
- **Heating failure · Lindenhof Loft 31.** Anna calls about a recurring boiler fault. A staff member takes over while Copilot surfaces the earlier replacement quote and the location of the apartment’s electric heater. After the call, staff approve an update to the existing repair ticket and queue a recap for Anna.

![Portfolio Map in Priority view with sample apartments and an incoming staff handoff](docs/screenshots/portfolio-map.png)

| Guest support | Staff copilot |
| --- | --- |
| ![Get Help page with buttons to report an issue and call support](docs/screenshots/guest-support.png) | ![Voice panel with client and staff captions and a private suggestion citing a repair record](docs/screenshots/staff-copilot.png) |

Screenshots use local demo fixtures. The Portfolio Map shows public Arbio apartments with sample priority scores.

## Run locally

Use Node.js 22.12 or later and npm. Fixture mode includes sample cases and runs without provider credentials. Run these commands from the repository root.

```sh
npm --prefix web ci
npm --prefix web run dev -- --mode fixtures
```

Open [the home page](http://127.0.0.1:5173/), [Get Help](http://127.0.0.1:5173/help), or [Portfolio Map](http://127.0.0.1:5173/map). On the map, accept the fixture handoff to see simulated captions and a private suggestion. Staff can also open the [case queue](http://127.0.0.1:5173/ops/queue).

Real calls and email require live mode, Python 3.12 or later, uv, and configured providers. FastAPI serves the API reference at `/docs` on port `8000`. [Web runbook](web/README.md) · [Case service runbook](server/README.md) · [Phone worker setup](integrations/phone-agent/handoff.md)

If you have a local copy of the Arbio data pack, run `uv run python -m app.import_pack /path/to/pack` from `server/` to import it.

## Technology

| Component | Role |
| --- | --- |
| React, TypeScript, Vite | Guest portal, Portfolio Map, and staff workspace |
| FastAPI and SQLite | Reservations, cases, work items, and event streams |
| Vonage and LiveKit | Phone calls, staff handoff, and audio transport |
| Gradium and Gemini | Speech recognition and synthesis through Gradium. Gemini generates replies and staff suggestions from case evidence. |
| ClickHouse | Search over imported operational history when configured |
| Resend | Guest email and delivery events when configured |
