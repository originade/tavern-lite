# Oracles & Custom Table Packs

Drop any `.yaml` oracle file into `_oracles/` to make its tables available across all scenarios (or into `scenarios/<slug>/oracles/` for a single story), or ask Antigravity in chat to generate a tailored setting pack for your campaign via `upsert_oracle_pack`.

## YAML Format

```yaml
name: pirate-seas
label: Pirate Seas          # Optional display label when `bundle: true`
bundle: true                # Optional: makes this file a toggleable bundle chip in the HUD
default_enabled: false      # Optional: whether new scenarios enable this bundle by default
priority: 0                 # Optional: higher numbers (e.g. 10) override lower-priority table names
description: Sea hazards, crew unrest, and port rumors.
tables:
  port_rumor:
    description: Equal-weight or weighted entries
    entries:
      - "A dismasted brig limped into the cove before dawn"
      - { weight: 3, value: "Press-gangs are sweeping the waterfront taverns tonight" }

  sea_omen:
    description: Set `pair: true` to draw 2 distinct words at once
    pair: true
    entries: [Fogbound, Phosphorescent, Becalmed, Reef-Scarred, Blood-Red, Squall]

  prize_encounter:
    description: Combine two or more tables into a single prompt
    combine: [sea_omen, port_rumor]
```

## Drop-In Replacement Packs (`.oraclepack.json`)

Want to swap in an external oracle pack — such as the free CC BY-NC 4.0 **[Mythic GME 2e Oracle Pack](https://github.com/originade/tavern-mythic-2e-pack)** — or export your own custom tables to share?
- Use **Import / Export** inside the **Oracles** drawer in the Side Pane HUD (or call `import_oracle_pack` / `export_oracle_pack` in chat).
- Any pack with `priority: 10` automatically overrides default core table names (`action_pair`, `description_pair`, `event_focus`, `scene_adjustment`) with zero extra configuration.

## Attribution & Inspiration

Special thanks to **Tana Pigeon** and **[Word Mill Games](https://www.wordmillgames.com)** (*Mythic Game Master Emulator Second Edition*) for pioneering the Fate Chart, Chaos Factor, Scene Check, and two-word Meaning-spark framework that inspired Tavern-Lite's oracle engine, and for their generous [CC BY-NC 4.0 community licensing policy](https://www.wordmillgames.com/license.html).
