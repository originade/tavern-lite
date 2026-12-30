# Style Presets & Shareable Craft Packs

Every roleplayer has different prose preferences: some want brisk, dialogue-heavy back-and-forth (`80–180` words), while others want atmospheric 3rd-person novel chapters (`250–350` words). And almost *nobody* wants stock AI clichés (*"a beat passes"*, *"shivers down your spine"*, *"So—what's it going to be, A or B?"*).

Tavern-Lite separates **how the prose looks** (**Style Presets**) from **modular writing guardrails** (**Craft Packs**) so you can mix, match, and share presets effortlessly.

---

## 1. Style Presets (`_styles/*.md`)

A **Style Preset** sets the camera POV, tense, dialogue-to-narration ratio, and turn-length target. Three clean presets ship out of the box:

| Preset | POV & Tense | Target Length | Best For |
| :--- | :--- | :--- | :--- |
| **`slice-of-life-default`** *(default)* | 2nd-person present (*"You push the door open..."*) | 2–4 paragraphs (~120–260 words) | Grounded everyday scenes, mystery, modern drama, immersive 1st/2nd-person play. |
| **`cozy-dialogue`** | 2nd-person present (~70% dialogue / 30% action) | 1–3 short paragraphs (~80–180 words) | Fast, snappy banter and rapid conversational volleys. |
| **`cinematic-third`** | Close 3rd-person past (*"Leo pushed the door open..."*) | 3–5 paragraphs (~200–350 words) | Novel-style fantasy, sci-fi, historical drama, and atmospheric storytelling. |

Switch styles anytime mid-story in **Director → Style & Craft Packs** (or create your own `.md` file inside `<vault>/_styles/`).

---

## 2. Craft Packs (`_styles/packs/<pack-slug>/`)

Inspired by modular SillyTavern presets — with core modules adapted from **`u/dptgreg`**'s [Freaky Frankenstein Archive](https://freaky-frankenstein.notion.site/The-Freaky-Frankenstein-Archive-429ae961ae68809089eed337aa20425e) — a **Craft Pack** is a folder of bite-sized `.md` rules sorted automatically by **Attention Half-Life** (`order: 10..90`), placing world/epistemic logic early and prose/syntax discipline closest to the end of the prompt where models obey them best.

### What's Inside the Default `tavern-core` Pack?

1. **`strict-epistemics` (`<omni>`, order 10):** Closed-world NPC knowledge, realistic line-of-sight/acoustics (closed doors block normal speech), zero mind-reading, and grounded character naming.
2. **`npc-agency` (`<agency>`, order 20):** NPCs pursue their own routines, moods, and boundaries; committed physical actions instead of passive agreement or hovering hands.
3. **`dialogue-voice` (`<dialogue>`, order 30):** Distinct character speech rhythms and slang; ends ~70%+ of turns on a declarative line, gesture, or silence instead of nagging multiple-choice questions.
4. **`anti-parrot` (`<parrot>`, order 40):** Stops the Narrator from repeating your action back in paragraph 1 or robotically answering every clause in checklist order.
5. **`sensory-dedup` (`<dedup>`, order 50):** Prevents recycling the same coffee mug, weather cue, or facial tic across 3 consecutive turns.
6. **`banned-cliches` (`<bans>`, order 60):** Swaps overused LLM micro-clichés (*"for a beat"*, *"breath hitches"*, *"eyes widen fractionally"*) for concrete character motion.
7. **`prose-anti-slop` (`<prose>`, order 70):** Cleans up tricolon lists of 3, *"didn't X / wasn't Y"* negative framing, hedging (*"seemed to"*, *"almost"*), and narration em-dash spam.

**Bundled Opt-In Adult Modules (Off by Default):**
- **`realism-mode` (`<realism>`, order 56 — `default_enabled: false`):** Grounded adult fiction pacing — earned slow-burn intimacy, persona fidelity, and direct physical/lexical realism without stock romance clichés.
- **`freaky-mode` (`<freaky>`, order 55 — `default_enabled: false`):** Explicit adult fiction & dark-theme craft rules — bold persona-true agency, raw lexicon, kinetic anatomy, and evolving room acoustics.
*(Both stay completely inactive unless you explicitly toggle their chip on inside **Director → Style & Craft Packs → Tavern Core**.)*

### Base Packs vs. Add-On Packs
- **`kind: base` packs** swap cleanly (turning on a new base pack replaces the previous base pack).
- **`kind: addon` packs** stack cleanly on top of your active base pack (great for genre flavor like noir, horror, Regency romance, or LitRPG!).
- You can also toggle **individual modules** on or off inside any pack right in the **Director** drawer (`craft_overrides` in `scenario.md`).

---

## 3. Writing Your Own Craft Module in 30 Seconds

Want a quick personal writing style or craft rule without editing files by hand? Just ask in chat (*"Write me a gritty 1st-person noir prose style and switch this story to it"* or *"Add a craft rule so dialogue uses period-accurate 1920s slang"* — uses `upsert_style_or_craft`), or drop any `.md` file into `<vault>/_styles/_modules/` — it appears automatically under **Custom / Loose** in the Director drawer!

```markdown
---
name: noir-atmosphere
label: Noir Metaphor & Weather
tag: noir
order: 55
description: Hardboiled sensory framing, rain/neon contrast, and clipped dialogue.
default_enabled: false
---

<noir>
lighting: anchor interiors with sharp light/shadow contrast (venetian blinds, sodium streetlights, wet asphalt)
register: keep narration dry, unsentimental, and observant; let silence carry threats
</noir>
```

---

## 4. Exporting & Importing `.tavernpack.json` Files

Built a Craft Pack you want to share on GitHub, Reddit, or Discord — or downloaded one from another player?

- **In the HUD (`Director → Style & Craft Packs`):**
  - Click **Export** to bundle your active craft modules into a single portable `.tavernpack.json` file (copy to clipboard or save to `_styles/exports/`).
  - Click **Import** to load a `.tavernpack.json` file (or paste JSON directly) into `_styles/packs/<slug>/`.
- **In Chat:** Ask Antigravity to run `export_craft_pack` or `import_craft_pack`.
