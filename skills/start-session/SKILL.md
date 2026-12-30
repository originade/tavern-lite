---
name: start-session
description: Start a new numbered session document for a scenario, run an optional Mythic scene check, and invoke the fresh-context Narrator subagent to write the opening beat.
---

# Skill: `/start-session`

Open a fresh session transcript (`sessions/session-NN.md`) and kick off play cleanly.

## Workflow
1. **Identify scenario:** If not specified, call `list_scenarios`. If only one active scenario exists, use it; otherwise ask which scenario to play.
2. **Orient from the vault:** Call `get_scenario_overview` to inspect `state.yaml`, `authors-note.md`, latest chronicle, open threads, and `gm-notes/` (keep `gm-notes/` private from the user!).
3. **Quick OOC table check (optional):** If the user didn't already specify where/when to open the scene, confirm the starting time/location (or advance the clock if picking up the next morning/day via `update_world_state`).
   - If the scenario's `oracle_config.auto_scene_check` is **on**, `create_session` automatically rolls the opening 1d10 Scene Check (with auto-chained Altered/Interrupted details) and stages `pending_scene_check` for the Scene 1 Narrator—no manual roll needed (and do **not** spoil it in chat if `blind: true`).
   - If `auto_scene_check` is **off** (manual mode), optionally ask if the user wants a manual `scene_check`.
4. **Create session doc:** Call `create_session(scenario, title=...)` to create `sessions/session-NN.md`.
5. **Write the Opening Beat via Scene Narrator:** Invoke `invoke_subagent` with `TypeName="tavern-narrator"`, `Model=overview.get("narrator_model", "inherit")`, `Role="Scene 1 Narrator"`, instructing it to:
   - Compile context with `prepare_turn_packet`
   - Establish the opening moment in **2–4 crisp paragraphs** (following the style preset & `authors-note.md`)
   - Incorporate any Altered/Interrupted scene check subtly
   - Commit via `append_session_turn(role="Opening", ...)` (in parallel with any initial `update_world_state`)
   - End cleanly at the first natural moment for the player to act or speak, and keep this subagent alive (idle) so turns 2..N of Scene 1 reuse it via `send_message` for warm prefix caching.
   *(Output only `…` while waiting for the subagent.)*
6. **Bind chat, auto-rename & push to HUD:** Call `bind_chat_to_scenario(scenario=<slug>)` and `open_tavern(scenario=<slug>, tab="story")` in parallel so this conversation's Side Pane is permanently pinned to `<slug>` and displays the opening beat immediately. If `bind_chat_to_scenario` reports `auto_rename_chat: true` and `renamed: false`, run `uv run --quiet --no-project python "<script_path>" --scenario <slug>` to bind `$ANTIGRAVITY_CONVERSATION_ID` and set the chat title to the story's title.
   - **If triggered from the HUD (`[HUD]`):** Reply in chat with just a 1-line confirmation (`✓ **Session NN started** · Day HH:MM · Location · [session-NN.md](file://...)`) without duplicating the prose.
   - **If playing purely in chat:** Show the opening prose cleanly in chat, include a clickable link to the session `.md` file, and note the current in-world clock/location.
