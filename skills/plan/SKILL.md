---
name: plan
description: Collaborative OOC GM prep between sessions — review open threads, clocks, and NPC agendas, brainstorm next-session hooks or tone shifts, and save structured prep to gm-notes/ and authors-note.md.
---

# Skill: `/plan`

Plan what might happen next between sessions—either collaboratively with the user or privately behind the GM screen.

## Workflow
1. **Review current state:** Call `get_scenario_overview` to inspect `state.yaml` (clocks, upcoming events, Chaos Factor), latest `chronicle/`, open `threads/`, and existing `gm-notes/`.
2. **Ask the user's preference (if not already clear):**
   - **Co-Director mode (transparent):** Brainstorm next session's vibe, time skip (e.g., jump to Friday evening?), featured characters, and potential beats together.
   - **Surprise-Me GM mode (spoiler-free):** The user gives just a 1-line wish (e.g., *"skip ahead to the weekend, keep it cozy with a tiny bit of social awkwardness"*) and you privately roll oracles (`npc_offscreen_life`, `everyday_hiccup`, `meaning_pair`) and write hidden prep to `gm-notes/next-session.md` without spoiling the twists!
3. **Write prep artifacts:**
   - Save concrete hooks, NPC off-screen agendas, and potential encounters to `gm-notes/next-session.md` via `upsert_entry(scenario, category="gm-notes", slug="next-session", ...)`.
   - Update `authors-note.md` via `set_authors_note` if the user wants a specific tone, focus character, or pacing tweak for the upcoming session.
   - Advance `state.yaml` (date/time/weather/location) via `update_world_state` if the user chose a time skip.
4. **Confirm ready:** Summarize the non-spoiler setup (next session start time/location + Author's Note) and invite them to run `/start-session` whenever they're ready to play.
