# Big Berlin Hack · Arbio submission

**Deadline Sunday, 29 November 2026 at 14:00 Berlin time (CET).** One editable entry per team of up to five. Build during the hackathon, with boilerplate allowed. Use **at least four partner technologies**. Side challenges are optional and allow multiple selections. Open **Overview → Submit project → Submit your project**. [Submission form](https://hackathons.techeurope.io/dashboard/hackathons/big-berlin-hack-350-builders-from-all-over-europe?tab=overview) · [Rules and awards](https://hackathons.techeurope.io/dashboard/hackathons/big-berlin-hack-350-builders-from-all-over-europe?tab=competition) · [FAQ](https://hackathons.techeurope.io/dashboard/hackathons/big-berlin-hack-350-builders-from-all-over-europe?tab=faq)

## Form answers

**What are you building?** Paste the paragraph below.

> Henrik’s Wi-Fi goes down just before an 11 a.m. client call. He’s already restarted the router. He calls support, and Arbio Copilot opens a connectivity check and records when he confirms he’s back online. When Anna calls because her apartment has no heat or hot water and she’s there with her two-year-old, Copilot connects her to staff. While they talk, it pulls up the boiler replacement quote and the apartment’s spare heater record. After the call, staff approve the repair assignment and queue an update for Anna.

| Form field | Entry |
| --- | --- |
| Team Code | The form pre-fills the code and roster for **Orange Whisky**. |
| Which track are you competing on? | **From Guest Problem to Fixed** by Arbio. |
| Which partner technologies did you use? | **ClickHouse, Google DeepMind, Gradium, Vonage.** Resend and LiveKit sit outside the form’s partner list. |
| Which side challenges do you want to participate in? | **Best Build on ClickHouse**, **Best use of voice with Gradium**, **Best use of Gemini**. |
| GitHub repository (must be public) | [DarshanScripts/big-berlin-hack](https://github.com/DarshanScripts/big-berlin-hack) · Public visibility verified. |
| Demo video link (Loom preferred) | **Still needed.** Paste a viewable two-minute recording and open it signed out before submitting. |

## Which awards fit?

| Side challenge | What the team can show |
| --- | --- |
| **Best Build on ClickHouse** | A read-only cloud query returned **20 evidence records** for the pinned Arbio revision. Show the hosted query for this award. The situation timeline uses imported SQLite records. [Retrieval code](server/app/knowledge.py) · [Timeline](server/app/situations.py) |
| **Best use of voice with Gradium** | Record one turn through the direct Vonage–Gradium bridge. Let judges hear the spoken issue and reply, then show the matching transcript. The default LiveKit/Gemini Live route handles its own speech. [Gradium bridge](server/app/voice/gradium_adapter.py) · [Route selection](integrations/phone-agent/phone_agent/worker.py) |
| **Best use of Gemini** | The multimodal category fits the configured `gemini-3.8-live` voice model. Show a live model-backed turn. Document it alongside backend `gemini-3.8-flash` and its fallback. The award requires sprint-built core logic, clean public history and zero exposed keys. [Google model specification](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-8-live) · [Backend](server/app/intelligence.py) |
| **Most Secure Build · Aikido** | Best additional entry. No project scan report was found. Scan the submitted revision, fix findings, rescan and supply the required final screenshot showing remaining counts and categories. If the form shows no upload field after selection, confirm the evidence route in **#aikido**. [Aikido repository checks](https://help.aikido.dev/getting-started/core-functionalities/aikido-security-checks) |
| **Lock It Down with 2FA · Vonage** | Leave unchecked for this build. The portal displays the reservation code and the caller enters it. The award requires Vonage to **deliver** a second factor to the user, followed by verification and an access decision. [Current code flow](server/app/main.py) |
| **Best use of Tavily** | Leave unchecked for this build. A future fit is a staff lookup that retrieves a manufacturer’s manual and cites it when the apartment record lacks an answer. No Tavily integration was found. [Tavily Search](https://docs.tavily.com/documentation/api-reference/search) |

## What to show the judges

Arbio supplies the property and stay records. Teams supply the judgment about what happens next, who owns it and what the guest should hear. The three optional layers cover routine resolution, live staff assistance and work tracking across stays and apartments. Judges weigh usability, technical complexity, creativity and whether staff could use it on Monday. **Namanh Bui Vu**, Product Engineer, is the listed track contact. A November jury roster could not be verified. [Arbio brief](https://hackathons.techeurope.io/dashboard/hackathons/big-berlin-hack-350-builders-from-all-over-europe?tab=competition) · [Synthetic data](https://github.com/Namainchick/arbio-bbh-2026) · [Arbio’s operations priorities](https://arbio.com/en)

Show Henrik’s **Connectivity check** and his confirmation that Wi-Fi is back. Then show Anna’s staff handoff, the boiler quote and heater record, and the approved **Heating repair** update. [Read-aloud demo script](DEMO.md)

The root README currently gives only the project name and event. Before submission, add setup, APIs, frameworks and model details. Link the existing runbooks. Live two-phone takeover and Resend delivery/reply still need end-to-end evidence. Use the portal for the recorded closure. Finalists get a separate five-minute live pitch. [Server runbook](server/README.md) · [Web runbook](web/README.md) · [Submission requirements](https://hackathons.techeurope.io/dashboard/hackathons/big-berlin-hack-350-builders-from-all-over-europe?tab=competition)
