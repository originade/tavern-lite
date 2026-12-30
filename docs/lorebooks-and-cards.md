# Character Cards, Lorebooks & Spoiler Shields

In Tavern-Lite, you never have to fight opaque JSON character exports or proprietary database blobs. Every NPC, Player Character, location, faction, and plot thread is a **plain Markdown file** (`.md`) with lightweight YAML frontmatter at the top.

---

## 1. Where Cards Live Inside a Scenario

Each scenario folder (`<vault>/scenarios/<slug>/`) organizes world knowledge into four clean folders:

| Folder | What Goes Here | Auto-Loading Behavior |
| :--- | :--- | :--- |
| **`cast/`** | Your Player Character (`type: pc`) and NPCs (`type: npc`) | `always_include: true` cards (your PC) load every scene; NPCs load automatically when present (`present_cast`) or mentioned by name/alias/trigger. |
| **`lore/`** | Locations (`type: location`), Factions (`type: faction`), items, magic/tech rules | Loads on keyword triggers, `aliases`, or `[[wikilinks]]`. |
| **`threads/`** | Active mysteries, goals, promises, or conflicts (`status: active` / `closed`) | Active threads load when triggered so the Narrator tracks open stakes. |
| **`chronicle/`** | Session recaps and `story-so-far.md` (created by `/end-session`) | `story-so-far.md` provides rolling campaign memory when **Deep Continuity** is enabled; older session summaries trigger on specific keywords or `[recall]` FTS5 search. |

> **Zero External Apps Needed:** You can create (`+ New`), edit, search, and delete every character card, lore entry, plot thread, and `scenario.md` premise **directly inside the HUD's Lore drawer** (or click **`📄`** on any card to open it in Antigravity's built-in file editor), or just ask the OOC GM in chat (*"Add an NPC named Tessa..."*). If you also enjoy **Obsidian**, you can point Tavern-Lite at an Obsidian folder anytime under **⚙ Settings → 📁 Vault Storage & Optional Obsidian**.

---

## 2. Anatomy of a Great NPC Card

Here is what `cast/marcus-cole.md` looks like under the hood:

```markdown
---
type: npc
name: Marcus Cole
status: active
mood: tired, wryly attentive
location: Corner Bodega
relationship_to_pc: Night-shift regular; owes Leo a quiet favor
aliases:
  - Marcus
  - Cole
triggers:
  - corner bodega
  - night clerk
always_include: false
---

# Marcus Cole

## Appearance & Presence
Late 30s, faded canvas overshirt, reading glasses hooked onto his collar, perpetual thermos of chicory coffee beside the register.

## Voice & Speech Patterns
Dry, unhurried, drops subjects instead of arguing. Asks one sharp question instead of three polite ones.

## Routine
Works the 10 PM – 6 AM shift Tuesday through Saturday; walks his greyhound along the seawall after dawn.

## Current Focus
- 2026-10-14: Trying to figure out who jimmied the delivery alley lock on Tuesday night without calling the precinct.

## Relationships
- **Leo (PC):** Trusts him to pay his tab and keep his mouth shut.

## Knowledge Boundary
- Oct 12, 2026: Saw Leo duck into the bodega soaked in rain ten minutes after the pier blackout.
- Oct 13, 2026: Agreed to hold a sealed padded envelope behind the counter for Leo.

## GM Secrets
Marcus recognized the courier who dropped off the envelope — it was his estranged younger brother, Danny. He hasn't told Leo yet.
```

---

## 3. How Keyword Triggers Work (And Avoiding False Triggers)

Just like SillyTavern's World Info / Lorebooks, Tavern-Lite scans your active location, `present_cast`, and recent turns for matches:

1. **Exact Word-Boundary Matching:** Triggers match whole words/phrases case-insensitively (`"harbor watch"`, `"bodega"`), plus explicit Obsidian-style `[[marcus-cole]]` wikilinks.
2. **Mid-Scene Warm Delta Injection:** Even mid-scene (while `tavern-narrator` is warm-cached!), if you suddenly mention `"the Red Lanterns"` on Turn 7, Tavern-Lite's 1-call `PreInvocation` hook detects the new trigger and injects *only* that newly triggered lore card into Turn 7 without reloading the rest of the scene.
3. **Rule of Thumb for Triggers:**
   - **Good triggers:** Specific proper nouns, nicknames, unique places, or signature items (`"red lanterns"`, `"pier 14"`, `"silver lighter"`).
   - **Avoid ultra-generic triggers:** Words like `"door"`, `"coffee"`, `"street"`, or `"phone"` will fire in almost every scene and waste context tokens.

---

## 4. Preventing AI "Mind-Reading": Positive-Only Knowledge Boundaries

One of the biggest immersion killers in AI roleplay is **omniscient NPCs** — you hide an item in Scene 1 alone, and in Scene 2 an NPC magically drops hints about it.

Tavern-Lite prevents this in two ways:
1. **Closed-World Positive Knowledge (`## Knowledge Boundary`):**
   - An NPC knows **only** what is written on their card, what happened while they were physically in the room (`witnesses`), and common public knowledge.
   - **Never write negative knowledge bullets** like *"Marcus does not know Leo stole the key"* or *"Unaware of the affair."* Why? To an LLM, seeing the words *"stole the key"* on Marcus's card primes the "pink elephant" effect and tempts the model to hint at it! Simply **omit** facts an NPC doesn't know — omission equals complete ignorance.
2. **On-Screen vs. Off-Screen Card Scoping:**
   - NPCs physically present in the scene (`present_cast`) load their full card so the Narrator can play them accurately.
   - Off-screen NPCs who are merely *mentioned* in passing load as a **public reference stub** (stripping their private `## GM Secrets` so present characters cannot accidentally channel another character's hidden secrets!).

---

## 5. The `## GM Secrets` Spoiler Shield

Want the world to hold real mysteries *even from you* as the player?

- Any text placed under a `## GM Secrets` heading at the bottom of a Cast, Lore, or Chronicle card (or inside `gm-notes/`) is **hidden by default** in the Side Pane HUD's **Lore** drawer (`Secrets: Hidden`).
- You can ask the OOC GM in chat: *"Create a murder mystery cast of 4 suspects and hide who actually did it inside their `## GM Secrets` so I can play detective without spoiling myself!"*
- Click **`Secrets: Hidden` → `Secrets: Shown`** in the Lore drawer header anytime you want to peek behind the curtain or edit secrets directly.

---

## 6. Importing SillyTavern Character Cards (`.png` & `.json`)

Already have SillyTavern / Character Card V2 or V3 `.png` or `.json` files? Just ask in chat:

- **Start a new story from a card:** *"Import `~/Downloads/captain-vera.png` into Tavern-Lite as a new scenario (my character's name is Rafe)."*
- **Add a card as an NPC to an existing story:** *"Import `~/Downloads/marcus.png` as an NPC in my current story."*

Tavern-Lite's built-in `import_character_card` tool automatically:
1. Parses V1, V2 (`chara`), and V3 (`ccv3`) metadata from `.png` (`tEXt`/`zTXt`/`iTXt`) or `.json` files and replaces `{{char}}` / `{{user}}` macros.
2. Creates a clean `cast/<slug>.md` card and installs the `.png` directly into `assets/portraits/<slug>.png`.
3. Converts any embedded **`character_book` (World Info / Lorebook)** entries into native `lore/*.md` cards with their exact keyword `triggers`.
4. Seeds `sessions/session-01.md` with `first_mes` as Turn 1 — and loads all **`alternate_greetings`** into `sessions/_swipes/` so you can flip through every opening greeting in the HUD (`◀ 1/N ▶`) at zero token cost!
