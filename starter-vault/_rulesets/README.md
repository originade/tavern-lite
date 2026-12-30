# Pluggable Rulesets

Drop any `.yaml` ruleset file here (or place a `ruleset.yaml` inside `scenarios/<slug>/`) to teach the `tavern-lite` Game Engine how to resolve checks and scaffold character sheets for that system.

## Fields
- `dice_formula`: Base roll expression (e.g., `2d6`, `1d20`, `4dF`, `1d100`).
- `advantage_formula` / `disadvantage_formula`: Optional roll overrides when rolling with advantage or disadvantage.
- `default_dc`: Optional target number for pass/fail systems (like d20).
- `tiers`: Ordered list of `{ min, label, guidance }` bands for tiered resolution (like PbtA / Fate / Ironsworn).
- `default_stats`: Starter stat modifiers for newly created character sheets.
- `default_tracks`: Starter meters/tracks (`{ current, max }`, such as `energy`, `stress`, `hp`, `spell_slots`).
