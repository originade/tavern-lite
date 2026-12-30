# Oracles 101 for Roleplayers (No Tabletop Experience Needed)

If you come from character-chat or collaborative writing tools (SillyTavern, Character.AI, forum RP), you might look at **"Oracles"** and think: *"Isn't that for dungeon-crawling dice games? I just want good character drama."*

Surprisingly, **narrative roleplayers often end up loving oracles the most** — once someone explains what they actually do in plain English.

---

## Why Use an Oracle in Roleplay? (Curing the "AI Yes-Man")

Left purely to their own weights, language models have two frustrating habits in open-ended roleplay:

1. **The Yes-Man Reflex:** If you try to sneak past a guard, bluff an ex, or search a locked desk, the AI almost always lets it work smoothly — or stalls endlessly without committing to a real consequence.
2. **Trope Convergence:** Ask an LLM to invent a surprise phone call, a secret motive, or a complication at a café, and 8 times out of 10 it reaches for the exact same safe, predictable cliché.

An **Oracle** fixes both problems **without turning your story into a math-heavy board game**. Instead of letting the AI's statistical average decide what happens next, true random number generation (OS-level RNG) injects a tiny spark of uncertainty — and then `tavern-narrator` weaves that outcome seamlessly into natural prose.

You stay in complete control: **you** decide *when* (or *if*) an oracle is rolled.

> **Huge Thanks to Tana Pigeon & Word Mill Games (*Mythic GME 2e*):**
> Tavern-Lite's oracle workflow — `1d100` Yes/No Fate checks with doubles events, dynamic Chaos Factor (`1–9`), opening Scene Checks, and two-word Meaning sparks — is directly inspired by **Tana Pigeon's *Mythic Game Master Emulator Second Edition***, published by **[Word Mill Games](https://www.wordmillgames.com)**. Huge thanks to Tana Pigeon for pioneering modern solo-RPG oracle play and for Word Mill Games' generous [CC BY-NC 4.0 community licensing policy](https://www.wordmillgames.com/license.html).
>
> *(Tavern-Lite's built-in MIT tables are original universal word lists; if you want the classic Mythic GME 2e tables, grab the free drop-in **[Mythic GME 2e Oracle Pack](https://github.com/originade/tavern-mythic-2e-pack)** — and if you enjoy oracle-driven RP, we strongly recommend picking up the full *Mythic Game Master Emulator Second Edition* book from [wordmillgames.com](https://www.wordmillgames.com)!)*

---

## The 3 Core Oracle Tools, Explained with RP Examples

When you enable **Oracles & Dice** in **⚙ Settings → Scenario Modules**, you unlock the **Oracles** drawer in the HUD (plus the `/oracle` command and the composer's `🎲 Twist` chip).

### 1. The Fate Check (Smart Yes / No + Degree)

Whenever a moment in your story could plausibly go either way, ask a **Yes/No question** and pick how likely `"Yes"` feels based on common sense (`Very Unlikely`, `Unlikely`, `50 / 50`, `Likely`, `Very Likely`, etc.).

Tavern-Lite rolls `1d100` (`1–100`) and returns one of **four** answers:

| Result | What It Means in Story Terms |
| :--- | :--- |
| **Exceptional Yes** *(very low roll)* | Yes — *and* even more than you hoped for (an extra advantage, reveal, or stroke of luck). |
| **Yes** | Yes, things go the way the question asked. |
| **No** | Not quite — introduce natural pushback, friction, or an alternative explanation. |
| **Exceptional No** *(very high roll)* | No — *and* there's an extra complication, cost, or awkward turn. |

#### Worked Slice-of-Life Example
> *Scene:* You show up unannounced at Elena's bakery after an argument the night before.
> - **Question:** *"Is Elena willing to talk privately for five minutes before opening?"*
> - **Likelihood:** `Unlikely` (she was genuinely angry last night).
> - **Roll:** `89` → **Exceptional No!**
> - **How it plays out:** Instead of the AI defaulting to instant forgiveness, `Exceptional No` gives the scene real teeth — Elena isn't alone. Her business partner is already at the front counter unloading crates, and Elena coolly hands you a customer number like any stranger in line.

> **Bonus — Doubles Trigger a Random Event (`11, 22, 33...`):**
> If the `1d100` lands on matching digits (like `22` or `44`) at or below your Tension/Chaos level, Fate attaches a **Random Event** (e.g., *NPC Action* or *Move Toward a Plot Thread*) so an unexpected side-plot collides organically with the moment!

---

### 2. Meaning Word-Pairs (Breaking AI Clichés)

What if your question isn't Yes/No — you want to know:
- *"What's the real reason Marcus asked me to meet him here?"*
- *"What unexpected detail do I find inside the envelope?"*
- *"How does Nora react instead of the obvious answer?"*

Roll an **Action + Theme / Description Word-Pair** (click `Action`, `Description`, or `Act + Desc` in the Oracles drawer). Tavern-Lite draws **two abstract words** at random. You don't force them literally into dialogue — you let them **collide with your current scene** for two seconds until an interesting idea clicks.

#### 3 Worked Examples Across Genres

| Scene Context | Rolled Pair | How You (or the Narrator) Interpret It |
| :--- | :--- | :--- |
| **Modern Drama:** Why did my roommate suddenly offer to pay my half of rent this month? | **`Conceal + Bargain`** | She didn't just get a bonus — she secretly sublet the parking spot (or promised her sister she could crash on the sofa next week) and wants you indebted before telling you. |
| **Mystery / Noir:** What's odd about the victim's office? | **`Interrupt + Comfort`** | A half-poured cup of chamomile tea is still warm beside a white-noise machine — whoever met him was someone he relaxed around, interrupted mid-routine. |
| **Fantasy:** Who is waiting at the border waystation? | **`Abandon + Duty`** | A deserter from the royal courier corps trying to sell an unopened wax-sealed dispatch for horse money. |

*(Notice how none of those three beats sound like stock AI filler — two random words forced a specific, human angle!)*

#### Slice-of-Life Friction Buttons
Not playing high stakes? The Oracles drawer also includes everyday buttons tailored specifically for grounded character RP:
- **`Hiccup`** — Minor everyday friction (a dead phone battery, spilled coffee, running into an acquaintance at the worst moment).
- **`Subtext`** — Undercurrents beneath polite conversation.
- **`Off-Screen`** — What an NPC has been dealing with in their own life while you weren't around.
- **`Small Joy`** — Grounded, quiet moments of warmth so scenes don't stay relentlessly tense.

---

### 3. Scene Checks & Chaos / Tension Factor (`1–9`)

If you want your campaign's overall momentum to breathe on its own, you can enable **Chaos Factor** (`1–9`, starting at `5`) and **Scene Checks**:

- **What Chaos Factor does:**
  - Think of `5` as normal everyday pacing.
  - When a scene ends chaotically or out of your character's control, Chaos ticks **up** (`6`, `7`...) — making Fate checks slightly more volatile and **Scene Checks** more likely to throw curveballs.
  - When your character takes control and settles things down, Chaos ticks **down** (`4`, `3`...) — giving you calmer, more predictable breathing room.
- **What a Scene Check (`1d10`) does when starting a new scene:**
  Before the Narrator writes Turn 1 of a new scene (say, *"Next morning I head to the studio to review the tapes"*), a `1d10` is compared against Chaos:
  1. **Expected** *(roll > Chaos)* — The scene opens just as you pictured it.
  2. **Altered** *(odd roll ≤ Chaos)* — Same core scene, *one concrete detail tweaked* (e.g., *Add a Character*, *Remove an Object* — the studio is open, *except* the night security tech is already rewinding the exact tape you came for).
  3. **Interrupted** *(even roll ≤ Chaos)* — Something beats you to the punch before your planned scene even starts (rolled from your active Cast & Plot Threads!).

---

## Choosing Your Comfort Level (3 Built-In Presets)

Open **Oracles → Procedure & Toggles** to pick how hands-on or hands-off you want oracles to be:

1. **`Manual` (Default when you turn Oracles on):**
   - **Zero automatic rolls.** Nothing fires behind your back. Oracles only roll when **you** click a button in the Oracles drawer, click the `🎲 Twist` composer chip, or run `/oracle`. Best for writers dipping a toe in!
2. **`One-Page` (Lightweight Surprise Mode):**
   - Keeps Chaos fixed at `5` (no Chaos tracking or Scene Checks), and automatically chains a Meaning spark whenever a Fate check rolls doubles (`11..99`).
3. **`Full` (Solo-RPG Emulator Mode):**
   - Enables Chaos Factor `1–9`, automatic Scene Checks on `/start-session` and `/scene-break`, and Random Events that pull directly from your scenario's own `cast/` NPCs and `threads/` plot leads.
   - *Pro Tip:* Flip on **Blind Scene Checks (GM Screen)** if you want auto-rolled Scene Checks hidden from your HUD log until Turn 1 is written — so an Interrupted scene genuinely surprises you as a player!

---

## Ask Your AI GM to Build Custom Oracles for Your World

Tavern-Lite's bundled core word lists are intentionally **era- and genre-agnostic** so they work just as well on an 18th-century pirate ship or a medieval border keep as they do in a modern apartment or deep-space freighter.

When you want tables packed with **your specific world's flavor**, you don't need to write a single line of YAML — just ask Antigravity in the main chat! It uses `upsert_oracle_pack` to generate validated tables inside `scenarios/<your-slug>/oracles/`, where they show up immediately in your HUD **Oracles** dropdown and become available to `tavern-narrator`:

- **Pirate / Age of Sail:** *"Create a pirate oracle pack for this scenario with tables for sea weather & squalls, shipboard crew friction, port rumors, and a combined prize-cargo + complication generator."*
- **Medieval Fantasy:** *"Make a dark-fantasy oracle pack tailored to our realm with tables for road encounters, courtly intrigue, ancient ruin omens, and noble house motives."*
- **Sci-Fi / Cyberpunk:** *"Add a custom oracle pack for derelict salvage finds, corporate rumors, and station system malfunctions."*
- **Expanding Mid-Campaign:** *"Add a `suspect_tells` table to my mystery oracle pack."*

---

## Installing Drop-In Oracle Packs (`.oraclepack.json`)

Want to swap in a community oracle pack (like the standalone CC BY-NC 4.0 **[Mythic GME 2e Oracle Pack](https://github.com/originade/tavern-mythic-2e-pack)**) or share your own custom pirate/fantasy tables with other players?
- Open **Oracles → Procedure, Bundles & Packs** in the HUD and click **Import Pack** (or **Export** to save your tables as a single `.oraclepack.json` file).
- Any drop-in pack with `priority: 10` automatically overrides default core tables (`action_pair`, `description_pair`, `event_focus`, `scene_adjustment`) and adds its own toggleable **Theme Bundle** chips with zero extra configuration.

---

## Writing or Tweaking YAML Oracle Tables Directly

Prefer to edit files yourself (or share `.yaml` oracle packs with others)? Drop any `.yaml` file into `<your-vault>/_oracles/` (shared across all stories) or `scenarios/<slug>/oracles/` (scoped to one story):

```yaml
name: blackwake-seas
description: Sea hazards, crew unrest, and port rumors for an Age of Sail campaign.
tables:
  port_rumor:
    description: What sailors are whispering along the quay.
    entries:
      - "A governor's treasure brig limped into the cove after losing her mainmast"
      - { weight: 3, value: "Naval press-gangs are sweeping the waterfront taverns tonight" }
      - "Someone is paying double silver for charts of the reef narrows"

  sea_omen:
    description: Roll 2 distinct maritime atmosphere words together.
    pair: true
    entries: [Phosphorescent, Becalmed, Blood-Red, Fogbound, Reef-Scarred, Wreckage, Glassy, Squall]
```
