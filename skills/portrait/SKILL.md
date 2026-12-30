---
name: portrait
description: Generate or regenerate 3:4 character portraits, inline 16:9 story turn illustrations, and 16:9 location backdrops for Tavern-Lite scenarios using Antigravity's built-in Gemini image-generator and cross-platform asset installation.
---

# Skill: `/portrait`

Generate `3:4` character portraits, `16:9` reusable location backdrops, and `16:9` inline turn illustrations for any Tavern-Lite scenario using Antigravity's built-in **`image-generator`** subagent, installing them cross-platform via `install_visual_asset`.

## Workflow

1. **Resolve Target & Mode:**
   - Identify the active `scenario` (via `list_scenarios` if ambiguous) and target:
     - **HUD Character Portrait** (`/portrait <char>` or `[HUD] Generate and cache a character portrait...`) → installs `3:4` image via `install_visual_asset(scenario=..., source_path=..., kind="portrait", target_slug="<char-slug>")`.
     - **HUD Location Backdrop** (`/portrait --backdrop` or `[HUD] Generate and cache a reusable location backdrop...`) → installs character-free `16:9` environment image via `install_visual_asset(..., kind="backdrop", target_slug="<suggested-slug>")`.
     - **Inline Turn Scene Illustration** (`[HUD] [POV_SNAP:<slug>:<session>:<turn>]`, clicking **`📷`** on a HUD turn card, or asking *"illustrate Turn N"*) → installs `16:9` scene image via `install_visual_asset(..., kind="scene", session_file="<session>", turn=<turn>)` so the HUD renders it inline beneath that turn's prose automatically.
     - **Standalone Snapshot** (`/portrait <char> <pose/outfit>` when not replacing the character's main HUD portrait) → renders in `<Artifact Directory Path>/` without overwriting `assets/portraits/<char-slug>.*` unless asked.
   - Read `scenarios/<slug>/scenario.md` and the character's `cast/<char-slug>.md` (or location `lore/` card + `state.yaml` weather/time). **Never** include `## GM Secrets` in visual prompts.

2. **Resolve Visual Style (`scenario.md` or User Preference):**
   - Check `scenarios/<slug>/scenario.md` frontmatter (`visual_style:`) or any `## Visual Style` section (plus user instructions):
     - **`painterly`** *(default when unspecified)*: Warm, detailed digital illustration with expressive brushwork, natural lighting, and clean character anatomy (no text, watermarks, or speech bubbles).
     - **`anime`**: Crisp 2D anime / visual-novel illustration with clean lineart and layered cel/soft-gradient shading.
     - **`webtoon` / `comic`**: Polished graphic-novel / webtoon illustration with sharp ink linework and atmospheric painted lighting.
     - **`watercolor`**: Soft storybook ink-and-watercolor wash illustration with textured paper warmth.
     - **`photoreal`**: Natural cinematic photography, 50mm lens, realistic lighting and environmental texture.
     - **Custom style string:** If `visual_style:` contains a custom description (e.g., `"retro 1990s pixel art"` or `"dark gothic oil painting"`), use that style consistently across portraits, backdrops, and scene illustrations.

3. **Prompting Guidelines by Asset Kind:**

   ### A. Character Portraits (`3:4` Aspect Ratio)
   - Draw observable details from `cast/<char-slug>.md` (`## Appearance & Presence`, age, expression, everyday wardrobe, signature props) and match the scenario's setting/era.
   - Frame a clear head-to-waist or three-quarter portrait (`3:4` vertical) against a simple, atmospheric background suited to the character so the portrait crops cleanly in both card thumbnails and the full-pane viewer.
   - Exclude all text, UI frames, nameplates, and watermarks.

   ### B. Location Backdrops (`16:9` Aspect Ratio)
   - Draw architectural, prop, weather, and time-of-day details from the location's `lore/` card and `state.yaml`.
   - Prompt a **character-free** `16:9` environmental illustration (no foreground people) so the banner works cleanly across scenes at that location.

   ### C. Inline `📷` Turn Scene Illustrations (`16:9` Aspect Ratio)
   - Read the target turn AND scan earlier turns in the active scene (from `scene_start_turn` up to `<turn>`, plus `state.yaml`) alongside each present NPC's `cast/<char-slug>.md` (observable physical description only — **never** `## GM Secrets`).
   - **Lock Contextual Continuity (Separate Identity from Reference Wardrobe):**
     - Pass up to **3 reference images** (`ImagePaths` max = 3): installed `scenarios/<slug>/assets/portraits/<char-slug>.*` for present characters (and optionally the location's `assets/backdrops/<loc>.*` or previous turn's scene image for room/lighting continuity).
     - **Do NOT copy the portrait's outfit blindly:** Extract each character's *current* outfit, hairstyle, expression, props, and lighting from the active scene prose, and explicitly instruct `image-generator`:
       > `Use Reference Image 1 strictly for <Name>'s face, hair color/texture, and build — ignore the clothing and background in Reference Image 1, and depict <Name> in their current scene attire and setting: <current outfit, pose, expression, and lighting>.`
     - In multi-character scenes, map each reference clearly by position (`ON THE LEFT (matching Reference Image 1)... ON THE RIGHT (matching Reference Image 2)...`) to prevent identity blending.
     - Frame from a grounded camera angle matching the scene's perspective and spatial blocking without forcing awkward disembodied foreground limbs unless physical contact is occurring in the turn.

   ### D. Optional Life-Sim Maps (`16:9` Label-Free Isometric Dioramas — Only When Life-Sim Map Is Active)
   - **City Map (`kind="city_map"`):** Read `get_world_map` for districts and anchor venues; prompt a high-angle `16:9` 3/4 isometric neighborhood diorama in daytime lighting with **zero text, zero street signs, zero labels, zero pins, zero UI chrome, and zero people**, install via `install_visual_asset(..., kind="city_map")`, and wire `map_image` via `upsert_location`.
   - **Local Venue Floorplan (`kind="local_map"`):** Read the venue's `rooms` list from `get_world_map`; prompt a `16:9` 3/4 isometric cutaway interior floorplan on a dark-slate (`#151821`) background matching the mapped rooms with **zero text, zero labels, zero UI, and zero people**, install via `install_visual_asset(..., kind="local_map", target_slug="<venue-id>")`, and wire `local_map_image` via `upsert_location`.

4. **Generate & Install Cross-Platform:**
   - Invoke `invoke_subagent(TypeName="image-generator", Role="Tavern Illustrator", Prompt=...)` instructing it to generate a single clean image at the requested aspect ratio (`3:4` or `16:9`) in `<Artifact Directory Path>/` (retrying only on severe rendering or text defects) and return the saved file path. Stop calling tools while waiting.
   - Call **`install_visual_asset`** (`scenario`, `source_path`, `kind`, `target_slug` / `turn` / `session_file`) to copy the image cleanly into the scenario's `assets/` cache on any OS (Windows, macOS, or Linux — no shell commands required).
   - For portraits, backdrops, or maps, call `open_tavern(scenario="<slug>", tab=...)` to refresh the HUD immediately (inline `kind="scene"` turn images appear automatically via the HUD's background poll without editing `session-NN.md`).
   - Confirm concisely with a clickable link to the installed asset file.
