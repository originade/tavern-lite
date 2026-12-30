---
name: oracle
description: Roll Fate checks, Scene checks, Meaning word-pairs, or dice, OR generate custom genre/setting-specific YAML oracle packs on demand whenever the user asks for random tables, surprises, or /oracle.
---

# Skill: Oracles, Dice & Custom Table Builder (`/oracle`)

Provide crisp, true-RNG solo-RPG oracle rolls **or** build tailored setting-specific oracle packs on the fly using `tavern-lite` MCP tools.

## Workflow A: Rolling Oracles & Dice
1. **Pick the right tool based on the request:**
   - **Yes/No question:** `fate_check(question="...", likelihood="fifty_fifty"|"likely"|"unlikely"|..., chaos_factor=None, scenario="<slug>")`.
   - **New scene check:** `scene_check(chaos_factor=None, scenario="<slug>")`.
   - **Meaning sparks / random tables:** `roll_oracle(table_name="meaning_pair"|"action_pair"|"description_pair"|"<custom_table>", count=1, scenario="<slug>")` (call `list_oracles(scenario="<slug>")` to check available tables).
   - **Dice or character stat check:** `roll_dice(expression="2d6+1", scenario="<slug>")` or `resolve_check(scenario="<slug>", character="<pc-slug>", stat="...", modifier=0, dc=None, advantage="none")`.
2. **Present cleanly:** Show the raw roll, thresholds, and table result transparently, then offer 2–3 grounded interpretations tailored to the current scene without railroading.

---

## Workflow B: Generating Tailored / Genre-Specific Oracle Packs (`upsert_oracle_pack`)
Whenever the user asks in plain English to **create, customize, or add oracle tables** for their setting or genre (e.g., *"Make a pirate oracle list for sea weather, mutiny rumors, and prize cargo"*, *"Create medieval court-intrigue oracles"*):

1. **Ground in the Scenario's Setting:**
   - Inspect `get_scenario_overview(scenario)` first so entries match the world's era, tone, and tech/magic level (**zero anachronisms**, never leak `## GM Secrets`).
   - Default to **scenario-scoped** (`scenario="<slug>"` → `scenarios/<slug>/oracles/<pack_slug>.yaml`); omit `scenario` (`<vault>/_oracles/<pack_slug>.yaml`) only when the user asks for a global vault-wide pack.
2. **Mix Concrete Situation Tables + `pair: true` 2-Word Sparks + Optional `combine:` Generators:**
   ```python
   upsert_oracle_pack(
       pack_slug="blackwake-pirates",
       scenario="blackwake-brig",
       description="Nautical hazards, port rumors, and shipboard sparks.",
       merge=True,
       tables={
           "sea_hazard": {
               "description": "Immediate maritime complications at sea.",
               "entries": [
                   {"weight": 3, "value": "Sudden squall shrouds the horizon and fouls the rigging"},
                   {"weight": 2, "value": "Unmarked reef forces a hard tack into shallow water"},
                   {"weight": 1, "value": "Ghostly signal lantern blinking from a drifting hull"},
               ],
           },
           "nautical_spark": {
               "description": "Two-word pirate & maritime motif spark.",
               "pair": True,
               "entries": ["Barnacle", "Mutiny", "Lantern", "Reef", "Gallows", "Compass", "Bilge", "Privateer", "Fog", "Contraband", "Quarterdeck", "Ransom"],
           },
       },
   )
   ```
3. **Confirm & offer a test roll:** Link the saved `.yaml` file, list the new table names (immediately live in the HUD **Oracles** dropdown), and offer to roll one right away!
