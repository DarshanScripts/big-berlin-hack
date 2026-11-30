# Arbio Copilot demo cue sheet

**You play both guests. Your teammate plays staff and controls the Portfolio Map.** Read the guest and staff lines. The AI lines give the expected meaning. Its wording can vary.

Before each call, open [Get Help](http://127.0.0.1:5173/help) in the correct guest profile. Select **Call Support**, dial the displayed number, and enter the code off camera. Follow the caller consent prompt. Your teammate opens [Portfolio Map](http://127.0.0.1:5173/map) with the staff handset ready.

## Call 1 · Henrik at Kanalblick 1.2

| Who | Line or action |
| --- | --- |
| **You · Henrik** | “My Wi-Fi is down and I have a client call at eleven. It’s a FRITZ!Box, and I’ve already restarted it.” |
| **AI agent · expected** | “I’ve logged the Wi-Fi issue. The apartment has a FRITZ!Box, and you’ve already tried restarting it.” |
| **Teammate · show** | In Henrik’s case, show **Connectivity check** under **Work items**. Cut forward to the recovery in Arbio’s scenario. |
| **You · Henrik** | “The Wi-Fi is back. I can join my calls again.” |
| **AI agent · expected** | “Thanks for confirming the Wi-Fi is back.” |
| **Teammate · show** | Show Henrik’s confirmation in the conversation. The current build leaves the ticket **Open**, so end this section on the recorded recovery. |

## Call 2 · Anna at Lindenhof Loft 31

| Who | Line or action |
| --- | --- |
| **You · Anna** | “I’m in Lindenhof Loft 31. We have no heating or hot water. The boiler is showing F.28 again, and we’re here with our two-year-old. Can I speak with someone?” |
| **AI agent · expected** | “I’ll connect you with a team member. Please stay on the line.” |
| **Teammate · click** | In **Voice agent**, enable **Allow live assistance if caller consents**, select **Accept Call**, and answer the staff handset. Follow the pickup prompt. |
| **Teammate · staff** | “Hi Anna, I’m here. I can see the heating and hot water are both out.” |
| **You · Anna** | “Has this happened before? Is there already a quote to replace the boiler?” |
| **AI Copilot · private, expected** | Show the prior boiler history and replacement quote in the staff panel. |
| **Teammate · staff** | “Yes, there’s a replacement quote on file. I’ll check the earliest time a technician can come.” |
| **You · Anna** | “The heater in the hallway cupboard isn’t enough for the bedroom. Is there a second one?” |
| **AI Copilot · private, expected** | The apartment record lists one electric heater in the hallway cupboard. |
| **Teammate · staff** | “I can see one heater on record. I’ll check whether we can bring another and send you an update.” |
| **Teammate · show** | Wait for the final **Client** and **Staff** captions, then end the call. If the private suggestion is slow, show the records in [S01](http://127.0.0.1:5173/situations/S01). |

After the handoff, your teammate does the talking. Copilot’s suggestions appear on the staff screen.

## After Anna hangs up

| Who | Line or action |
| --- | --- |
| **Teammate · type into Ask staff copilot** | “Update Anna’s existing Heating repair ticket for Lindenhof Loft 31. Assign it to ROOM STAFF. Ask for the earliest technician visit and whether a second heater can be delivered.” |
| **AI Copilot · expected** | A ticket draft for **ROOM STAFF**, ready for staff approval. |
| **Teammate · click** | Select **Yes · Approve**. If a draft doesn’t appear, use **Update work: Heating repair** in Anna’s case. |
| **Teammate · paste into Send update → Email** | “Hi Anna, we’re checking the earliest technician visit and whether we can bring another heater. We’ll update you once we have a confirmed time.” |
| **Teammate · say** | “The repair is assigned, and the recap is queued.” Say “The recap was delivered” when **Communications** shows **Delivered**. Use **Guest portal** for the recap if email is unavailable. |

[Arbio’s S01 and S09 scenarios](https://github.com/Namainchick/arbio-bbh-2026/blob/main/SITUATIONS.md)
