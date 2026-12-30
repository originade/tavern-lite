# Optional Add-On: The Life-Sim Expansion

Want your slice-of-life neighborhood, college campus, space station, or hub town to run like a lightweight living simulation — complete with a visual map, NPC daily schedules under realistic Fog of War, off-screen text messaging, work shifts, bills, and needs?

Tavern-Lite includes an optional **Life-Sim Expansion** (`tavern_lite/sim/`).

> **Zero Clutter Philosophy:** By default, the Life-Sim Expansion is **completely dormant and unloaded**. Until you explicitly enable it, Tavern-Lite registers **zero** Life-Sim MCP tools, spawns zero extra subagents, and hides all Life-Sim menus so core roleplayers never see simulation chrome they didn't ask for.

---

## 1. How to Enable (or Disable) the Life-Sim Expansion

You can flip the expansion on in one step:

- **From the Side Pane HUD:** Open **⚙ Settings → 🧩 Optional Add-Ons** and click **Enable** next to **Life-Sim Expansion**.
- **From Chat:** Tell Antigravity: *"Enable the Tavern-Lite Life-Sim add-on"* (calls `configure_addons(lifesim=True)`).

*(Note: Once enabled in `${PLUGIN_DATA}/config.json`, start a new turn or reload MCP if your client caches tool lists on startup so the 19 `sim/` tools and `tavern-texter` subagent become active in chat.)*

After enabling the add-on globally, you still choose **which individual scenarios** use Life-Sim:
- Toggle **Life-Sim** on for a scenario in **⚙ Settings → Scenario Modules** (or pick the **`Life-Sim`** preset during `/new-scenario`).
- Non-Life-Sim scenarios in the same vault stay 100% untouched (zero `sim/` files created).

---

## 2. Modular Sub-Toggles (Pick Only the Mechanics You Want)

Inside any Life-Sim scenario (**⚙ Settings → Scenario Modules → Life-Sim Sub-Modules**, stored in `scenarios/<slug>/sim/config.yaml`), every subsystem can be turned on or off independently:

### A. `map` — 2-Tier Visual World Map & Travel Engine
- Adds a **Map** tab alongside **Story**.
- **Tier 1 (City Overworld)** & **Tier 2 (Local Venue Floorplans):** Browse districts, venues, nested rooms (`bedroom`, `kitchen`, `patio`), open/closed hours, and travel minutes.
- **Visual Isometric Dioramas + Zero-Token Pin Editor:** Generate optional label-free `16:9` isometric maps via `⋯ → ✨ City Map` / `✨ Local Map`, or let Tavern-Lite render automatic SVG room blueprints — then drag pins onto exact buildings/rooms in **`⋯ → ✎ Edit Pins`** using zero LLM tokens.
- **Smart Narrator Transitions:** Traveling across town to a new venue automatically transitions the scene and updates the clock; hopping from the kitchen to the living room inside the same building keeps your active `tavern-narrator` warm-cached!

### B. `schedules` — NPC Routines & Realistic Fog of War
- Give NPCs weekday/weekend or per-day routines plus weighted hangouts (`set_npc_schedule`) and temporary meetup overrides (`set_schedule_override`).
- **Realistic Fog of War:** Your HUD shows **Here Now** (who is physically at your current venue/room) plus public shifts and planned meetups — without giving your character omniscient GPS tracking over private off-screen locations! (Click **`👁 Peek`** on the Map tab anytime you want an OOC GM peek.)

### C. `needs` — Coarse Needs & 0-Token Recovery
- Adds a compact header chip tracking coarse customizable meters (default: **Energy**, **Mood**, **Hunger**).
- Click the Needs chip for 0-token quick recovery actions (**Eat**, **Nap**, **Sleep**, **Relax**) that advance the clock cleanly, while injecting subtle low-need cues into `tavern-narrator` only when your character is genuinely exhausted or starving.

### D. `economy` — Cash, Calendar Bills & Work Shifts
- Tracks cash balance, a bounded transaction ledger, recurring bills/rent tied to the calendar (with overdue consequence clocks), and jobs.
- Work a shift in two modes from the Cash header chip: **`⏩ Fast-Skip`** (0 LLM tokens — advances clock, earns pay, ticks needs) or **`▶ Play Shift`** (travels to your workplace and opens a live roleplay scene!).

### E. `relationships` — Dual Friendship & Romance Meters
- Optional `0–100` **Friendship** and **Romance** meters on NPC cards with named tiers, audited gently in the background by `tavern-clerk` based on actual on-screen interactions (with optional long-term neglect drift).

### F. `phone` — Slide-Over In-Game Smartphone
- Adds a **`📱 Phone`** button in the top bar with 5 built-in apps:
  1. **Contacts:** Relationship tiers and Fog-of-War-safe whereabouts.
  2. **Messages:** Text any off-screen NPC! Replies are handled by a lightweight `flash` **`tavern-texter`** subagent that reads *only* that NPC's card and thread — leaving your active scene's `tavern-narrator` KV cache 100% undisturbed, and automatically scheduling a `meetup_override` on the Map/Calendar whenever an NPC agrees to meet you somewhere!
  3. **Bank & Bills:** Pay recurring bills and check recent transactions.
  4. **Calendar:** Upcoming events, meetups, and bill due dates.
  5. **Feed:** Grounded, spoiler-safe Chirp-style social posts from local NPCs and town accounts, batched quietly in the background by `tavern-clerk`.

---

## 3. Building Your Town in Plain English

You never have to hand-write `sim/map.yaml` or `sim/schedules.yaml`. Once enabled, just talk to the OOC GM naturally:
- *"Set up 3 districts — Harborfront, Old Quarter, and Campus — with my 3-room apartment, a 24-hour diner, and Elena's bakery open 7am to 4pm."*
- *"Put Elena at the bakery weekday mornings/afternoons, and give her a weighted evening hangout between the bookstore and waterfront park."*
- *"Add $1,100 monthly rent due on the 1st and give me a part-time evening bartender shift at The Anchor."*
