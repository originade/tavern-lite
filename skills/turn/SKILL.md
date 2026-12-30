---
name: turn
description: Process one roleplay turn whenever the user writes an in-character action/dialogue move in chat or triggers /turn, using the per-scene cached SillyTavern-style Narrator subagent.
---

# Skill: Roleplay Turn (`/turn`)

Execute a single, high-craft narrative turn in an isolated Narrator subagent—reusing the **active scene's warm Narrator** via `send_message` for fast 1-call prefix caching, and resetting only on `/scene-break`, `/start-session`, or `rewind_session`/`fork_session`.

## Workflow
1. **Identify scenario & handle non-turn HUD tags:**
   - If unclear, call `list_scenarios` and `get_scenario_overview`.
   - **Chat-Link Shortcut (`[HUD] [BIND_STORY:<slug>]`):** Skip the Narrator completely—call `bind_chat_to_scenario(scenario="<slug>")` + `open_tavern(scenario="<slug>")` in parallel, run `uv run --quiet --no-project python "<script_path>" --scenario <slug>` if `renamed` is `false` and `auto_rename_chat` is `true`, and reply with `✓ Linked this chat to **<Story Title>**`.
2. **Capture the Player's move:**
   - **Case A (Move written directly in chat, with or without `/turn`):** Append it first via `append_session_turn(scenario="<slug>", role="Player", content="...", git_commit=False)`.
   - **Case B (HUD move, e.g. `/turn (<slug>) [HUD]`):** The player's move is already saved to the active session doc. Do **NOT** read explicit session prose into main chat—let the Narrator read the tail directly.
   - **OOC Nudge:** Pass any 1-turn OOC pacing/tone nudge directly in your message to the Narrator.
3. **Dispatch to the Per-Scene Narrator (Warm Cache First):**
   - **Life-Sim Travel & Phone Text Routing (only when `lifesim` is enabled):**
     - **Off-screen Phone Texts (`[HUD] [TEXT_REPLY:<slug>:<npc_slug>]`):** Do **NOT** wake `tavern-narrator`; invoke **`tavern-texter`** (`Model="flash"`, `TypeName="tavern-texter"`) to reply via `append_npc_text`.
     - **Room-to-room hop (`[OOC: Room hop to ...]`):** Keep the active `tavern-narrator` warm via `send_message` (`[TAVERN_WARM_TURN:<slug>]`).
     - **Major venue / lot travel (`[OOC: Scene transition — arrived at ...]`):** Retire any old venue's `tavern-narrator` and spawn a fresh `tavern-narrator`.
   - **If a `tavern-narrator` subagent is already active for the current scene:**
     Send a compact delta via `send_message` starting with **`[TAVERN_WARM_TURN:<slug>]`** (this triggers Tavern-Lite's `PreInvocation` hook to inject `[TAVERN_WARM_DELTA]` automatically before Call #1): instruct it to use the pre-injected `[TAVERN_WARM_DELTA]`, draft 2–4 crisp paragraphs, and call **`commit_narrator_turn` AND `send_message` (compact neutral metadata `Turn / Clock / State / ClerkDue`) IN PARALLEL in 1 LLM call**.
   - **If no Narrator exists yet for this scene** (fresh chat, or right after `/scene-break` / `rewind_session` / `fork_session`):
     Call `invoke_subagent(TypeName="tavern-narrator", Model=overview.get("narrator_model", "inherit"), Role="Scene Narrator", Prompt=...)`, passing `scenario`, active `session_file`, any OOC nudge, and whether to return metadata-only (HUD mode) or full prose (pure-chat mode). Remember its `conversationId` for turns 2..N.
4. **Stop calling tools and wait** for the Narrator's reply. Output only a minimal `…` marker while waiting (never empty output).
5. **Present cleanly & trigger async `flash` Clerk when due:**
   - **Zero-overhead HUD refresh:** On routine warm `[HUD]` turns when the Side Pane is already open, **do NOT call `open_tavern`**—its 1.5s auto-poller refreshes automatically.
   - **Async Background Clerk (`flash`, 1-call):** If `ClerkDue: yes`, dispatch `tavern-clerk` (`Model="flash"`, tagged `[TAVERN_CLERK_SYNC:<slug>]`) asynchronously in the background without blocking.
   - **HUD Mode:** Output only a 1-line confirmation: `✓ **Turn N** · Day HH:MM · Location · [session-NN.md](file://...)`.
   - **Pure-Chat Mode (no HUD):** Display the Narrator's prose cleanly followed by a compact 1-line clock/location footer.
   - Leave the Scene Narrator **idle** between turns of the same scene to preserve its KV prefix cache.
