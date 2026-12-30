![Tavern-Lite — Modular Roleplay & Solo-RPG Engine for Google Antigravity](docs/images/banner.jpg)

# Tavern-Lite

A modular, Markdown-native roleplay and solo-RPG engine for **Antigravity** — featuring an interactive Side Pane HUD, keyword-triggered lorebooks, an isolated per-scene Narrator with 1-call prefix caching, shareable Craft Packs, and opt-in continuity, oracle, and ruleset modules.

Every story, character card, and world state file lives in plain Markdown + YAML inside a self-contained vault managed **100% inside Antigravity** (create, browse, search, edit, and delete cards and scenarios directly in the Side Pane HUD or Antigravity's built-in editor tabs). Because everything is standard Markdown, you can also **optionally** point Tavern-Lite at an Obsidian vault or Git folder anytime.

---

## Start Barebones. Add Only What You Want.

Every new scenario in Tavern-Lite starts in **Barebones** mode — clean, distraction-free character and setting roleplay with zero dice, zero clocks, and zero extra menus.

Whenever a story calls for deeper structure, you can toggle individual modules on or off per scenario inside **⚙ Settings → Scenario Modules**:

| Layer | Status | What It Includes | Tutorial |
| :--- | :--- | :--- | :--- |
| **Core (Barebones)** | **On by default** | Side Pane Story reader & composer, isolated `tavern-narrator` subagent (1-call warm caching), swipes/edits/forks, Cast & Lorebook with keyword triggers + `## GM Secrets` spoiler shield, Author's Note, and shareable **Craft Packs** (`.tavernpack.json`). | [Getting Started](docs/getting-started.md) · [Lorebooks & Cards](docs/lorebooks-and-cards.md) · [Craft Packs & Styles](docs/craft-packs-and-styles.md) |
| **Deep Continuity** | Opt-in module | Progress Clocks, in-world Calendar, witness-scoped Scene Digests (`/scene-break`), neutral Cold Clue Ledger, background `tavern-clerk` (`flash`), and `/end-session` temporal chronicle compression. | [Continuity, Clocks & Clerk](docs/continuity-and-clocks.md) |
| **Oracles & Dice** | Opt-in module | Yes/No Fate Checks, Meaning word-pair sparks (to break AI predictability), Tension/Chaos Factor, Scene Checks, custom YAML random tables, and true-RNG dice roller. | [Oracles 101 for Roleplayers](docs/oracles-for-rpers.md) |
| **Rulesets & Sheets** | Opt-in module | Pluggable YAML rulesets (`slice-of-life-lite`, `pbta-narrative`, `d20-solo`), character sheets, tracks, inventory, and deterministic stat checks. | [Sheets, Rulesets & Visuals](docs/rulesets-and-visuals.md) |
| **Visuals & Backdrops** | Opt-in module | Spoiler-safe character portraits (`3:4`), reusable location backdrops (`16:9`), and inline turn illustrations (`16:9`) powered by Antigravity's built-in Gemini `image-generator`. | [Sheets, Rulesets & Visuals](docs/rulesets-and-visuals.md) |
| **Life-Sim Expansion** | **Dormant Add-On** *(unloaded until enabled)* | Optional living-town expansion: 2-tier visual World Map & travel, NPC schedules with Fog of War, coarse Needs, Cash/Bills/Work Shifts, Relationship meters, and In-Game Phone. Completely hidden and unloaded (0 extra MCP tools) unless enabled in **⚙ Settings → Optional Add-Ons**. | [Life-Sim Add-On Guide](docs/life-sim.md) |

---

## Requirements

- **Antigravity** (macOS, Linux, or Windows)
- **[`uv`](https://docs.astral.sh/uv/getting-started/installation/)** — automatically provisions Python 3.11+ and caches the two lightweight dependencies (`mcp`, `pyyaml`) on first launch. No manual Python virtualenvs, Node.js, Docker, or external databases required.
  - **macOS:** `brew install uv` *(or `curl -LsSf https://astral.sh/uv/install.sh | sh`)*
  - **Windows:** `winget install astral-sh.uv` *(or `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`)*
  - **Linux:** `curl -LsSf https://astral.sh/uv/install.sh | sh`
- *Optional:* `git` (automatic quiet turn/swipe snapshots inside your vault) and Obsidian (optional external Markdown viewer/editor).

## Installation & Updating

### Option A: Antigravity CLI (`agy`)
```bash
agy plugin install https://github.com/originade/tavern-lite
```
*(To update later, re-run the exact same `agy plugin install` command — or just ask the agent in chat to **"Update Tavern-Lite"**. Your stories and settings live separately in `${PLUGIN_DATA}`, so updates never overwrite your vault.)*

### Option B: Git Clone (macOS, Linux & Windows)
Clone this repository into Antigravity's global plugins folder — the same `mcp_config.json` and `hooks.json` work across **macOS, Windows, and Linux**:

**macOS / Linux:**
```bash
git clone https://github.com/originade/tavern-lite.git ~/.gemini/config/plugins/tavern-lite
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/originade/tavern-lite.git "$env:USERPROFILE\.gemini\config\plugins\tavern-lite"
```

**Updating a Git-cloned install:**
Run `git -C ~/.gemini/config/plugins/tavern-lite pull` (or `git pull` inside `%USERPROFILE%\.gemini\config\plugins\tavern-lite` on Windows). Updated skills, rules, subagents, and hooks apply on the next turn automatically; restart `tavern-lite` under **MCP Servers** (or restart Antigravity) to reload the background Python MCP process.

Antigravity discovers the plugin automatically:
1. `uv run` sets up an isolated Python 3.11+ environment with `mcp` and `pyyaml`.
2. On first run, Tavern-Lite initializes a clean vault from `starter-vault/` inside `${PLUGIN_DATA}/vault` without touching the plugin repo.

<details>
<summary>Alternative: Run with system Python (without <code>uv</code>)</summary>

If you already have Python 3.11+ with `mcp>=1.6.0` and `pyyaml>=6.0.2` installed, you can edit `mcp_config.json` (and `hooks.json`):
- **Windows:** `"command": "python"`, `"args": ["${PLUGIN_ROOT}/server.py", "--data-dir", "${PLUGIN_DATA}"]`
- **macOS / Linux:** `"command": "python3"`, `"args": ["${PLUGIN_ROOT}/server.py", "--data-dir", "${PLUGIN_DATA}"]`

</details>

---

## Quick Start (2 Minutes)

In a new Antigravity chat:

1. **Create a scenario:** Run **`/new-scenario`** (or just describe your story idea in plain English: *"Let's start a new Tavern-Lite scenario set on a rainy orbital freighter..."*). It scaffolds a clean **Barebones** scenario with your character, starting NPCs, and lore cards.
2. **Start Session 1:** Run **`/start-session`** to create `sessions/session-01.md`, generate the opening scene beat, and open the **Tavern-Lite** Side Pane HUD automatically.
3. **Play:** Type your character's dialogue and actions directly into the Side Pane composer (or run `/turn` in chat). Use the main chat anytime for Out-of-Character (OOC) brainstorming, worldbuilding, or direction!

👉 **New to Tavern-Lite?** Start with **[Your First 10 Minutes in Tavern-Lite](docs/getting-started.md)**, and if you've never used solo-RPG oracles in roleplay before, read **[Oracles 101 for Roleplayers](docs/oracles-for-rpers.md)**.

---

## Slash Commands & Natural-Language Table Talk

You can use slash commands **or** just talk to the main chat naturally like a co-writer / GM sitting across the table:

| Slash Command | What It Does |
| :--- | :--- |
| `/new-scenario` | Scaffold a new scenario (defaults to clean **Barebones** mode) |
| `/start-session` | Start the next numbered session transcript (`session-NN.md`) and write the opening beat |
| `/turn` | Send your latest move to the isolated per-scene `tavern-narrator` |
| `/swipe` | Archive the last Narrator reply to `sessions/_swipes/` and regenerate a fresh take |
| `/scene-break` | Condense a finished scene into a dated, witness-scoped digest and reset the scene Narrator |
| `/oracle` | Roll Yes/No Fate checks, Meaning word-pair sparks, Scene checks, or dice |
| `/portrait` | Generate character portraits, location backdrops, or inline turn illustrations |
| `/plan` | Brainstorm between sessions (transparent Co-Director mode or spoiler-free Surprise-Me mode) |
| `/end-session` | Summarize the session into `chronicle/`, update NPC cards, and roll long-term memory |

**Plain-English examples (zero slash commands required — works from any Antigravity chat):**
- *"Import `~/Downloads/captain-vera.png` as a new Tavern-Lite story with me playing as Rafe, and open the HUD."* *(extracts SillyTavern V2/V3 persona, `.png` portrait, embedded lorebook triggers, and alternate greetings!)*
- *"Add an NPC named **Marcus**, the night-shift clerk at the corner store who owes me a favor, and hide his real motive in his GM Secrets."*
- *"Write me a gritty 1st-person noir detective prose style, activate it on this story, and turn on **Realism Mode**."*
- *"Make a lightweight d100 horror/sanity ruleset and build a character sheet for my investigator."*
- *"Rewind 2 turns and fork a new what-if timeline branch from there."*
- *"Change Claire's dialogue color to Emerald and start a 6-segment clock called **Inspector's Suspicion**."*

---

## Vault Location & Optional External Editors (Obsidian / VS Code / Git)

Tavern-Lite requires **no external apps** — every scenario, character card, lore entry, thread, and session transcript can be created, edited, and deleted directly inside the Side Pane HUD (or opened in an Antigravity editor tab via **`📄`**).

By default, your stories live in Antigravity's persistent plugin data folder (`${PLUGIN_DATA}/vault`), separate from the plugin repository so `git pull` updates never touch your stories.

If you **optionally** want to manage or sync your vault in **Obsidian**, VS Code, iCloud, or Git, you can switch folders anytime:
1. **In the HUD (0 tokens):** Open **⚙ Settings → 📁 Vault Storage & Optional Obsidian**, paste any folder path, and click **Switch** (or **Built-In** to reset).
2. **In chat:** *"Point Tavern-Lite to my vault at `/path/to/my-vault`"* (calls `configure_vault`, saved persistently to `${PLUGIN_DATA}/config.json`).
3. **Environment variable / CLI flag:** Set `TAVERN_VAULT_PATH` or `"--vault", "/path/to/my-vault"` in `mcp_config.json`.

---

## Documentation & Feature Tutorials

- **[Getting Started: Your First 10 Minutes](docs/getting-started.md)** — Split-Brain OOC vs. Narrator workflow, Barebones play, swiping, editing, and timeline branching.
- **[Character Cards, Lorebooks & Spoiler Shields](docs/lorebooks-and-cards.md)** — Keyword triggers, aliases, `[[wikilinks]]`, closed-world NPC knowledge, and `## GM Secrets`.
- **[Oracles 101 for Roleplayers](docs/oracles-for-rpers.md)** — How Fate Checks, Meaning word-pairs, and Scene Checks cure "AI Yes-Man" predictability without railroading.
- **[Style Presets & Craft Packs](docs/craft-packs-and-styles.md)** — Tuning prose POV/length, anti-slop/agency craft rules, and sharing `.tavernpack.json` presets.
- **[Deep Continuity, Progress Clocks & Background Clerk](docs/continuity-and-clocks.md)** — Multi-session memory, Progress Clocks, Cold Clue Ledger, and temporal chronicle decay.
- **[Character Sheets, Rulesets & Gemini Visuals](docs/rulesets-and-visuals.md)** — Optional solo-RPG rulesets (`2d6` / `d20` / lite) and generating portraits, backdrops, and turn illustrations.
- **[Optional Add-On: Life-Sim Expansion](docs/life-sim.md)** — Enabling the dormant living-town add-on (Visual Map, NPC Schedules & Fog of War, Needs, Economy, and In-Game Phone).

---

## Shareable Craft & Oracle Packs

- **Craft Packs (`.tavernpack.json`):** Bundle and share prose/writing rules in **Director → Style & Craft Packs → Export / Import**.
- **Oracle Packs (`.oraclepack.json`):** Generate bespoke setting tables in chat (*"Build a pirate oracle pack for sea hazards and port rumors"*) or install community drop-in packs (including the standalone CC BY-NC 4.0 **[Mythic GME 2e Oracle Pack](https://github.com/originade/tavern-mythic-2e-pack)**) in 1 click via **Oracles → Procedure, Bundles & Packs → Import Pack**.

---

## Optional Expansion: Life-Sim Add-On

Want your slice-of-life town or hub world to run on a real clock with a 2-tier visual map, NPC daily schedules under Fog of War, off-screen text messaging, jobs/bills, and needs?

Tavern-Lite ships with an optional **Life-Sim Expansion** that stays **100% unloaded by default** (registering zero extra MCP tools and zero UI tabs until enabled). Enable it anytime in **⚙ Settings → Optional Add-Ons → Enable** (or ask in chat: *"Enable the Tavern-Lite Life-Sim add-on"*). See **[docs/life-sim.md](docs/life-sim.md)** for a full walkthrough.

---

## Credits & Attribution

- **Oracle System Inspiration (*Mythic GME 2e*):** Huge thanks to **Tana Pigeon** and **[Word Mill Games](https://www.wordmillgames.com)** for *Mythic Game Master Emulator Second Edition*, the foundational solo-RPG oracle framework that inspired Tavern-Lite's Fate Check, Chaos Factor, Scene Check, and two-word Meaning-spark design — and for their generous [CC BY-NC 4.0 community licensing policy](https://www.wordmillgames.com/license.html). *(Tavern-Lite ships with original MIT universal word lists; the official Mythic 2e tables are available separately in the free CC BY-NC 4.0 **[Mythic GME 2e Oracle Pack](https://github.com/originade/tavern-mythic-2e-pack)**).*
- **Craft Pack Modules (`tavern-core`):** Core prose/epistemic modules and opt-in adult modules (`realism-mode`, `freaky-mode`) adapted from the **Freaky Frankenstein** preset collection by **`u/dptgreg`** ([The Freaky Frankenstein Archive](https://freaky-frankenstein.notion.site/The-Freaky-Frankenstein-Archive-429ae961ae68809089eed337aa20425e)).

## License

Released under the [MIT License](LICENSE).
