---
name: new-scenario
description: Create or import a new roleplay or solo-RPG story in Tavern-Lite — use on /new-scenario OR whenever the user asks in plain English to start a new story/campaign or import a SillyTavern character card (.png or .json).
---

# Skill: Create or Import a Scenario (`/new-scenario`)

Spin up a playable story in **1 fast batch tool call** (starting clean in **Barebones** mode by default), or import a SillyTavern `.png` / `.json` Character Card in 1 call.

## Path A: Importing a SillyTavern / V2 / V3 Character Card (`.png` or `.json`)
Whenever the user provides a `.png` or `.json` character card path (or raw card JSON):
1. **Import in 1 call:**
   ```python
   import_character_card(
       source="/path/to/card.png",          # .png (chara/ccv3), .json, or JSON string
       target_scenario=None,                # omit for new scenario; or pass existing slug to add as NPC
       scenario_title=None,                 # optional custom story title
       preset="barebones",                  # "barebones" | "living-world" | "solo-rpg"
       user_name="You",                     # or the player's chosen PC name (replaces {{user}})
       user_persona="",                     # optional PC background (creates cast/<pc>.md)
       start_session_with_greeting=True,    # seeds session-01.md Turn 1 + alternate_greetings swipes!
       import_lorebook=True,                # converts embedded character_book into lore/*.md triggers!
   )
   ```
2. **Bind chat & open HUD:** Call `bind_chat_to_scenario(scenario="<slug>")` and `open_tavern(scenario="<slug>", tab="story")` in parallel (running `uv run --quiet --no-project python "<script_path>" --scenario <slug>` if `auto_rename_chat` is `true` and `renamed` is `false`).
3. **Confirm:** Note the imported character card, portrait, lorebook count, and any `alternate_greetings` loaded into Turn 1's `◀ 1/N ▶` swipe switcher!

---

## Path B: Creating a Fresh Scenario from Scratch (1-Call Batch Bootstrap)
1. **Gather only missing essentials (don't over-interview!):**
   - If the user already gave a clear premise/setting (or said *"surprise me"* / *"just set it up"*), invent fitting starting details and scaffold immediately! Only ask a quick conversational question if core premise/PC details are genuinely wide open.
   - **Default mode is `barebones`** (`Story + Cast/Lore + Author's Note + Craft Packs`). Only use `"living-world"` (+ clocks/calendar/clerk/backdrops) or `"solo-rpg"` (+ oracles/chaos/sheets) if the user asks for those mechanics.
2. **Scaffold everything in ONE `create_scenario` batch call:**
   Do **not** make 6 separate `upsert_entry` calls—pass `entries`, `present_cast`, `authors_note_content`, and optional `start_session_title` directly inside `create_scenario`:
   ```python
   create_scenario(
       slug="rainy-orbital-dock",
       title="Rainy Orbital Dock",
       premise="...",
       preset="barebones",                  # default! ("living-world" | "solo-rpg")
       style="slice-of-life-default",       # or "cozy-dialogue" | "cinematic-third"
       enable_craft_modules=None,           # optional e.g. ["realism-mode", "freaky-mode"]
       visual_style=None,                   # optional: "painterly" | "anime" | "webtoon" | "watercolor" | "photoreal"
       start_date="2026-10-13",
       day_of_week="Tuesday",
       start_time="21:15",
       weather="steady neon drizzle",
       location="Bay 4 Repair Shop",
       present_cast=["vera-chen"],
       authors_note_content="- Pacing: Keep replies tight (2–4 paragraphs)...",
       start_session_title="Session 1",     # optional: pass right away if user wants to start playing immediately!
       entries=[
           {
               "category": "cast",
               "type": "pc",
               "slug": "alex",
               "title": "Alex",
               "always_include": True,
               "body": "# Alex\n\n## Overview & Background\n- ...",
           },
           {
               "category": "cast",
               "type": "npc",
               "slug": "vera-chen",
               "title": "Vera Chen",
               "mood": "guarded",
               "location": "Bay 4 Repair Shop",
               "relationship_to_pc": "former partner returning with a damaged drive",
               "triggers": ["Vera Chen", "Vera"],
               "aliases": ["Vera"],
               "body": (
                   "# Vera Chen\n\n"
                   "## Appearance & Presence\n- ...\n\n"
                   "## Voice & Speech Patterns\n- ...\n\n"
                   "## Routine\n- ...\n\n"
                   "## Current Focus\n- ...\n\n"
                   "## Relationships\n- ...\n\n"
                   "## Knowledge Boundary\n- Explicitly dated positive-only facts she actually knows (never write 'unaware of X')."
               ),
               "gm_secrets": "- Optional hidden GM twist (stripped from player HUD by default).",
           },
           {
               "category": "lore",
               "type": "location",
               "slug": "bay-4-repair-shop",
               "title": "Bay 4 Repair Shop",
               "triggers": ["Bay 4", "repair shop"],
               "body": "# Bay 4 Repair Shop\n\n## Sensory Snapshot\n- ...",
           },
       ],
   )
   ```
3. **Bind chat, open HUD & kick off (if requested):**
   - Call `bind_chat_to_scenario(scenario="<slug>")` and `open_tavern(scenario="<slug>")` in parallel (plus `bind_chat.py` if `renamed: false` and `auto_rename_chat: true`).
   - If the user asked to start playing right away (and `start_session_title` created `session-01.md`), invoke `tavern-narrator` to write the opening beat; otherwise summarize the spoiler-safe setup with clickable `file://` links, note that extra modules/colors live in **⚙ Settings**, and ask if they're ready to start Session 1!
