# Tavern-Lite RP Vault

A plain-Markdown roleplay and solo-RPG vault powered by the **`tavern-lite`** Antigravity plugin.

Everything in this vault can be created, browsed, searched, and edited **directly inside the Tavern-Lite Side Pane HUD** (and Antigravity's built-in file tabs) — no external apps required. Because every card and transcript is standard Markdown + YAML, you can also optionally open this folder in **Obsidian**, VS Code, or any text/git workflow.

## Vault Layout

- `_styles/` — Style presets (`*.md`) and shareable Craft Packs (`_styles/packs/<slug>/`).
- `_oracles/` — Universal era-agnostic oracle tables, theme bundles, and custom `.yaml` packs.
- `_rulesets/` — Optional solo-RPG ruleset definitions (`slice-of-life-lite`, `pbta-narrative`, `d20-solo`).
- `_templates/` — Markdown + YAML frontmatter templates for new scenarios, characters, lore, and sessions.
- `scenarios/<slug>/` — One self-contained folder per story:
  - `scenario.md` — Premise, tone, style preset, active modules, and guardrails.
  - `state.yaml` — In-world clock, location, present cast, progress clocks, and calendar plans.
  - `authors-note.md` — High-salience Author's Note injected before every `/turn`.
  - `cast/` — Player Character and NPC cards (`## Knowledge Boundary`, `## Voice`, optional `## GM Secrets`).
  - `lore/` — Locations, factions, items, and world concepts with keyword `triggers` & `aliases`.
  - `threads/` — Active story/relationship threads and open leads.
  - `sessions/` — Numbered Markdown transcripts (`session-01.md`, plus `sessions/_swipes/` take history).
  - `chronicle/` — Session recaps and rolling `story-so-far.md` memory.
  - `gm-notes/` — Hidden GM prep and the neutral Cold Clue Ledger.
