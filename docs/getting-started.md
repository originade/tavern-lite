# Getting Started: Your First 10 Minutes in Tavern-Lite

Tavern-Lite brings SillyTavern-style character cards, keyword lorebooks, swipes, and Author's Notes directly into **Antigravity** — backed by plain Markdown files you actually own.

If you're used to character chat apps (SillyTavern, Backyard, Claude Projects), this guide walks through how Tavern-Lite works and how to start your first story in two minutes.

---

## 1. The Core Idea: "Split-Brain" Roleplay

In a normal AI chat, the moment you pause to talk Out-of-Character (*"Wait, let's brainstorm a twist"* or *"Remind me what happened two chapters ago"*), all of that meta-chatter pollutes your story transcript and breaks the AI's narrative voice.

Tavern-Lite splits those two jobs cleanly:

1. **Main Chat = Your Out-of-Character (OOC) Co-GM & Worldbuilder**
   - Talk casually here! Brainstorm plot hooks, ask what your character remembers, tweak NPC cards, or say *"Add a cozy rainy-day bookstore down the street."*
   - The main chat **never** writes in-character story turns on its own unless you're playing without the HUD.
2. **Side Pane HUD + `tavern-narrator` = Your Isolated Story Writer**
   - When you send a move, Tavern-Lite dispatches an isolated per-scene **`tavern-narrator`** subagent that sees **only** your active style preset, triggered lorebook cards, Author's Note, and recent story turns.
   - Better yet: `tavern-narrator` stays warm in memory for the rest of the scene, reusing **prompt prefix caching** so turns 2, 3, 4... resolve in **1 fast LLM call**.

---

## 2. Creating Your First Scenario (Barebones Mode)

Every new scenario defaults to **Barebones** mode — just **Story**, **Cast & Lorebook**, **Author's Note**, and **Craft Packs**. No dice, no stat sheets, and no progress clocks unless you decide to flip them on later.

### Step A: Run `/new-scenario` (or just ask in plain English)
In a fresh Antigravity conversation, type:
```text
/new-scenario
```
*(Or describe your premise right away: `/new-scenario A neo-noir detective drama in a flooded coastal city. I'm playing Leo, a burned-out private eye, and my ex-partner Vera now runs Harbor Internal Affairs.`)*

The OOC GM will create a self-contained folder under `scenarios/<your-slug>/` with:
- `scenario.md` — Premise, tone, style preset, and active modules (`features: [craft]`).
- `authors-note.md` — High-priority writing instructions injected right before every turn.
- `cast/` — Markdown cards for your Player Character (`type: pc`) and starting NPCs (`type: npc`).
- `lore/` — Markdown cards for key places, factions, or items with keyword triggers.

### Step B: Start Session 1 (`/start-session`)
Run:
```text
/start-session
```
Tavern-Lite creates `sessions/session-01.md`, generates a 2–4 paragraph opening scene beat, and pops open the **Tavern-Lite Side Pane HUD**.

---

## 3. Playing Turns in the Side Pane HUD

Once the HUD is open on the right side of Antigravity:

- **Write your move:** Type what your character says or does in the bottom composer (`Cmd/Ctrl + Enter` to send).
  - *Tip:* Write freely in 1st person (`I slide the envelope across the booth...`), 2nd person (`You slide...`), or quotes — `tavern-narrator` will never hijack your character's speech or choices.
- **One-turn OOC Nudges:** Want a specific beat on *just this next reply* without editing your permanent Author's Note? Type a quick direction into the **OOC Nudge** field (e.g., *"Have Vera notice the mud on my boots, don't let her change the subject"*) before hitting **Send** or **Swipe**.
- **Swiping (`Swipe` / `↻`):** Didn't love how a turn landed? Click **Swipe** (or `↻` on the latest Narrator card). The previous reply isn't deleted — it's archived safely into `sessions/_swipes/`, and you can flip back and forth between takes anytime (`◀ 1/2 ▶`) at **zero token cost**.
- **Inline Editing, Rewinding & Forking:**
  - Hover any turn card to **Edit** a line in place, **Delete / Rewind** to an earlier point (backed up to `_swipes/`), or **Fork** (`⑂`) the transcript into a parallel timeline (`session-01-fork-1.md`) to explore a *"what if?"* branch!

---

## 4. Steering Voice & Pacing (`Director` Drawer)

Click **Director** in the HUD header anytime to adjust how the AI writes:
- **Author's Note:** Placed at the highest-attention spot of every prompt. Great for immediate scene tone (*"Keep dialogue sharp and subtext-heavy; it's 2 AM and both characters are exhausted"*).
- **Style Preset & Craft Packs:** Switch between 2nd-person present (`slice-of-life-default`), fast banter (`cozy-dialogue`), or 3rd-person past (`cinematic-third`), and toggle individual anti-cliché / NPC-agency craft rules.
- **Live Scene Anchor:** Pin temporary physical facts for the current scene (*"Leo's left arm is bandaged"*, *"Rain is leaking through the skylight"*) so the Narrator never forgets spatial blocking mid-scene.

---

## 5. Assigning Chats, Dialogue Colors & Extra Modules (`⚙ Settings`)

Click the **`⚙` (Settings)** gear icon in the HUD header to configure your workspace and per-story options:

- **Chat & Story Link + Auto-Rename:** Assign any Antigravity chat to a specific story (via **`📌 Link`** next to the story selector or **⚙ Settings → Chat & Story Link**) so reopening that chat automatically opens its assigned story in the Side Pane — and optionally **auto-renames the chat** to match the active story title.
- **Character Chat Colors:** Pick from 10 theme-aware dialogue swatches or any custom hex color for each character's spoken lines, with a live colored dialogue preview.

Playing a short 1-on-1 scene? **Barebones** is all you need. When your story grows into a longer campaign, open **⚙ Settings → Scenario Modules** and toggle on only what helps:

- **Deep Continuity:** Turn this on for multi-scene or multi-session stories. You get `/scene-break` (compresses a finished 40-turn scene into a clean summary so context stays fast and cheap), Progress Clocks, an in-world Calendar, and a silent background Clerk that updates NPC memories automatically. → *[Read the Continuity Guide](continuity-and-clocks.md)*
- **Oracles & Dice:** Turn this on when you want genuine surprises and want to stop the AI from always agreeing with your plans. → *[Read Oracles 101 for Roleplayers](oracles-for-rpers.md)*
- **Rulesets & Sheets:** Turn this on if you want health/stress tracks, inventory, and stat rolls (`2d6` PbtA or `d20`). → *[Read Sheets & Visuals](rulesets-and-visuals.md)*
- **Location Backdrops:** Turn this on for 16:9 scene banners and character portraits generated with `/portrait`. → *[Read Sheets & Visuals](rulesets-and-visuals.md)*
