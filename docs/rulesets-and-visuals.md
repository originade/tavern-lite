# Character Sheets, Rulesets & Gemini Visuals

Both **Rulesets & Sheets** and **Visuals / Location Backdrops** are completely optional modules. You can play pure freeform prose without ever touching a stat check, or flip them on when you want game-like stakes and visual atmosphere.

---

## Part 1: Optional Rulesets & Character Sheets (`rpg` Module)

Enable **Rulesets & Sheets** in **⚙ Settings → Scenario Modules** (or pick the **Solo-RPG** preset) to unlock character sheets, tracks (Health, Stress, Supplies, etc.), inventory, conditions, and deterministic dice checks inside the **Clocks & Sheets** drawer. Want a custom system (like `1d100` sanity/investigation, `3d6`, or a custom PbtA hack)? Just ask in chat: *"Build a custom ruleset for our scenario with..."* (`upsert_ruleset`).

### 3 Bundled YAML Rulesets (`_rulesets/`)

| Ruleset | Core Dice Mechanic | Best For |
| :--- | :--- | :--- |
| **`slice-of-life-lite`** | `2d6 + stat` (`10+` clean success, `7–9` success with minor awkwardness/cost, `6-` complication) | Grounded modern drama, mystery, school/work life (stats like *Composure*, *Charm*, *Sharp*, *Grit*; tracks like *Energy* & *Stress*). |
| **`pbta-narrative`** | Powered-by-the-Apocalypse `2d6 + stat` (`10+` Strong Hit, `7–9` Weak Hit, `6-` Miss) | Narrative adventure, urban fantasy, heist, or pulp fiction where partial successes (`7–9`) drive the best complications. |
| **`d20-solo`** | Classic `1d20 + stat` vs. Difficulty Class (`DC 10/15/20`, with Advantage `2d20kh1` / Disadvantage `2d20kl1` and Natural 20 / Natural 1 crits) | Dungeon crawls, LitRPG, sci-fi salvage, and tactical solo campaigns. |

### How Checks Work in Play
- **Deterministic RNG:** Neither the GM nor `tavern-narrator` ever "fakes" dice numbers in prose. Calling `resolve_check` (or clicking a stat button on your Character Sheet in the HUD) rolls OS-level cryptographic RNG, logs the result to your scenario's roll log, and lets the Narrator narrate the outcome honestly.
- **Custom Rulesets:** Copy any `.yaml` file in `<vault>/_rulesets/` to define your own stats, Resource tracks, default inventory, and outcome tiers!

---

## Part 2: Portraits, Backdrops & Inline Turn Illustrations (`/portrait`)

Tavern-Lite uses Antigravity's built-in Gemini **`image-generator`** subagent alongside the cross-platform `install_visual_asset` tool (works identically on **Windows, macOS, and Linux** — no external image tools required).

### 1. Setting Your Scenario's Visual Style
Add `visual_style:` to `scenarios/<slug>/scenario.md` frontmatter (or just tell the GM in chat: *"Set this scenario's visual style to anime"* or *"watercolor"*):
- `painterly` *(default)* — Detailed digital illustration with warm lighting and expressive brushwork
- `anime` — Crisp 2D anime / visual-novel art
- `webtoon` / `comic` — Graphic-novel ink linework with atmospheric painted lighting
- `watercolor` — Storybook ink-and-watercolor wash
- `photoreal` — Cinematic 50mm photography
- *Or any custom description!* (e.g. `visual_style: "dark 1980s retro sci-fi gouache concept art"`)

### 2. Three Kinds of Visuals You Can Generate

1. **Character Portraits (`3:4`):**
   - Open any character in the **Lore** drawer and click **`✨ Portrait`** (or run `/portrait <character-name>`).
   - Reads observable traits from `cast/<slug>.md` (**never** leaking `## GM Secrets`!) and caches the portrait in `scenarios/<slug>/assets/portraits/`.
2. **Reusable Location Backdrops (`16:9`):**
   - Enable **Location Backdrops** in **⚙ Settings → Scenario Modules**, then click **`⋯ → ✨ Backdrop`** (or `/portrait --backdrop`).
   - Generates a character-free `16:9` scene banner matched to the location's lore card, cached in `assets/backdrops/` so every future visit to that location displays its banner automatically.
3. **Inline Turn Illustrations (`📷` on any Story Turn):**
   - Click **`📷`** in the top-right action bar of any Narrator turn card (or ask in chat: *"Illustrate Turn 6"*).
   - Tavern-Lite passes your cached character portraits as **facial/identity references only** while locking each character's *current* scene outfit, expression, props, and lighting from the turn prose — displaying the `16:9` illustration right beneath that turn card (without cluttering your `.md` session file!).
