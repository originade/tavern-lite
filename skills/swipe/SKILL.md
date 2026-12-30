---
name: swipe
description: Regenerate, retry, rewind, edit, or fork story turns — use on /swipe OR when the user asks in plain English to "try that reply again", "give me another take", "rewind N turns", or "branch a what-if timeline".
---

# Skill: Swipe, Rewind & Timeline Fork (`/swipe`)

Regenerate the latest Narrator reply cleanly, rewind to an earlier turn, or fork a parallel "what-if" session branch—always archiving removed turns safely to `sessions/_swipes/`.

## Workflow A: Swipe / Regenerate Last Narrator Turn
*(When the user triggers `/swipe` or asks for a fresh take on the latest reply, e.g. "try that again, make her more suspicious"):*
1. **Archive & pop the last Narrator turn:** Call `pop_last_narrator_turn(scenario="<slug>")` (archives the previous take into `sessions/_swipes/`).
2. **Regenerate via Narrator (Warm Swipe by default):**
   - **If the active scene's `tavern-narrator` is alive:** Reuse it via `send_message` starting with **`[TAVERN_WARM_SWIPE:<slug>]`**: pass any OOC direction nudge and instruct it to use the pre-injected `[TAVERN_WARM_DELTA]` and commit a fresh alternative take via parallel `commit_narrator_turn` + `send_message` in **1 LLM call**.
   - **If no scene Narrator is active:** Invoke `invoke_subagent(TypeName="tavern-narrator", Model="inherit", Role="Swipe Narrator", Prompt=...)` with the scenario slug, OOC nudge, and a 1-line note of what the archived take did so it takes a fresh angle.
   - Output only `…` while waiting.
3. **Present cleanly:** In HUD mode, do **not** call `open_tavern` (the 1.5s auto-poller updates the take and `◀ 1/N ▶` counter automatically); reply with `✓ **Swiped Turn N** · Day HH:MM · Location`. In pure-chat mode, display the new prose.

---

## Workflow B: Rewind, Edit a Turn, or Fork a "What-If" Branch
*(When the user asks in plain English to rewind N turns, delete a turn, fix a line in Turn K, or branch a parallel timeline):*
1. **Execute the matching session tool:**
   - **Rewind back N turns (or from Turn K onward):**
     `rewind_session(scenario="<slug>", turns_back=2)` *(or `from_turn_index=K`; set `delete_single=True` to remove just one turn and renumber).*
   - **Edit a specific turn in place:**
     `edit_session_turn(scenario="<slug>", turn_index=K, content="...")`
   - **Fork a parallel "what-if" session transcript from Turn K (or current turn):**
     `fork_session(scenario="<slug>", from_turn_index=K, switch_to=True)` → creates `sessions/session-NN-fork-1.md` and switches active session to it.
2. **Reset warm Narrator after rewind/fork:** If you rewound or forked the session and a `tavern-narrator` subagent is currently idle, retire it via `manage_subagents(Action="kill", ConversationIds=[...])` so the next turn compiles clean context from the rewound/forked point, and call `open_tavern(scenario="<slug>", tab="story")` to refresh the HUD view.
