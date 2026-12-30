---
name: end-session
description: End-of-session rollover pipeline — use on /end-session OR whenever the user says "let's wrap up for tonight", "end this session and save a recap", or finishes a play session.
---

# Skill: End Session & Chronicle Rollover (`/end-session`)

Run a thorough end-of-session rollover so long-running campaigns stay consistent across months of in-world time and dozens of sessions without context bloat or drift.

## Workflow
1. **Load active session & retire Scene Narrator:**
   - Call `get_scenario_overview(scenario="<slug>")`, read uncondensed turns from `sessions/session-NN.md`, and kill any idle `tavern-narrator` subagent via `manage_subagents`.
2. **Write Session Chronicle (`chronicle/session-NN-summary.md`) & Roll `story-so-far.md` with Temporal Decay:**
   - Save `upsert_entry(scenario, category="chronicle", slug="session-NN-summary", title=..., body=..., frontmatter={"triggers": [...]}, gm_secrets=...)` with explicit ISO dates (`YYYY-MM-DD`, never *"yesterday"*/*"tomorrow"*).
   - Update `chronicle/story-so-far.md` (`upsert_entry(..., category="chronicle", slug="story-so-far", ...)`) using **3-tier temporal compression**:
     - `## Recent Events (Last ~2 Weeks)` — dated bullets (`Apr 4, 2026`)
     - `## Earlier This Season (1–3 Months Ago)` — compressed period bullets (`Early April 2026`)
     - `## Long-Term History & Permanent Milestones` — broad anchors & permanent canon shifts
3. **Audit, Evolve & Compact Touched Cast Cards (`cast/`):**
   - Read each touched NPC card (`get_entry(scenario, "cast/<slug>.md", include_gm_secrets=True)`).
   - Update `mood`, `location`, `relationship_to_pc`, overwrite stale `## Current Focus`, keep `## Routine` timeless, and compact `## Knowledge Boundary` to **~6–12 explicitly dated positive-only facts** (never negative *"does not know X"* bullets).
   - Audit `list_npc_clues(scenario)` and promote any bucket where `score >= threshold`.
4. **Update Lore, Threads & Calendar Hygiene (`lore/`, `threads/`, `state.yaml`):**
   - Update open threads via `update_thread(scenario, slug, resolve_leads=[...], add_leads=[...], status=...)`.
   - Prune passed `upcoming_events` (date `< state.date`) and finalize clock/location via `update_world_state`.
5. **Optional Off-Screen World Pulse & Spoiler-Safe Recap:**
   - If `oracles` is enabled, optionally roll 1–2 `npc_offscreen_life` sparks via `roll_oracle` into `gm-notes/offscreen-pulse.md`.
   - Present the **Player-Facing Recap** with clickable `file://` links to updated files and ask if they'd like to plan the next session or pause here.
