---
name: scene-break
description: Condense a completed scene and transition time or location — use on /scene-break OR whenever the user says "skip ahead to tomorrow morning", "wrap up this scene and head home", or jumps scenes after long dialogue.
---

# Skill: Scene Break & Time/Location Transition (`/scene-break`)

Wrap up the current scene inside `sessions/session-NN.md` into a dated, witness-scoped Scene Digest so you can transition smoothly to a new time or place without carrying 30–50 turns of raw dialogue choreography forward.

## Workflow
1. **Locate scenario & scene range:**
   - Call `get_scenario_overview(scenario="<slug>")` and note `state.date`, `state.scene_start_turn` (default `1`), `state.scene_anchor`, `state.present_cast`, and `active_session`.
   - Read only the active scene's turns from `sessions/session-NN.md` to capture durable facts.
2. **Distill the completed scene (plain-spoken, explicitly dated, zero fluff):**
   - Strip out beat-by-beat choreography and use **explicit dates** (`Sat Apr 4, 2026`, never `today`/`tomorrow`/`yesterday`).
   - Capture only durable facts: what happened, discoveries/leverage, relationship shifts, and logistical loose ends.
3. **Update touched vault cards & Cold Clue Ledger (Closed-World Positive Knowledge):**
   - Update affected NPCs via `update_npc_state(scenario, slug, mood=..., location=..., relationship_to_pc=..., current_focus=..., add_knowledge=[...], add_gm_secret=...)`.
   - **Positive-only rule:** Record ONLY dated facts that character witnessed, heard, or deduced—**never** write negative bullets (*"unaware of X"*).
   - **Cold Clue Audit:** If an off-screen/bystander NPC witnessed an isolated unexplained detail, log it via `record_npc_clue(scenario, slug, bucket, detail, weight=1, threshold=3, note=...)` using strictly neutral literal phrasing; promote to `cast/<slug>.md` via `manage_npc_clue_bucket(..., action="promote")` only if `threshold_reached` is `true`.
4. **Record the Scene Break & retire the old Scene Narrator:**
   - Call `record_scene_break(scenario="<slug>", title="...", summary="...", witnesses=[...], pc_in_control="yes"|"no"|"mixed", new_date=..., new_day_of_week=..., new_time=..., new_location=..., new_weather=..., new_present_cast=[...])` (use `segments=[...]` if cast entered/exited mid-scene).
   - Kill any active `tavern-narrator` subagent via `manage_subagents(Action="kill", ConversationIds=[...])` so the next scene starts with a fresh-context Narrator anchored on the new Scene Digest.
5. **Refresh HUD & open next beat (if requested):**
   - Call `open_tavern(scenario="<slug>", tab="story")`.
   - Confirm concisely (`✓ Scene N condensed (Turns A–B) → New Location`) and either spawn a fresh `tavern-narrator` to write the opening beat of the new scene (if the user already described where they're going next) or ask where/when the next scene opens.
