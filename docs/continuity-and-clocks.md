# Deep Continuity, Progress Clocks & The Background Clerk

Most AI roleplay setups fall apart around Turn 40: either the context window bloats with thousands of lines of old dialogue (making turns slow, expensive, and repetitive), or older turns get truncated and NPCs abruptly suffer amnesia.

Enabling **Deep Continuity** (`⚙ Settings → Scenario Modules → Deep Continuity`, or the **Living World** preset) solves long-campaign memory using four lightweight tools.

---

## 1. Scene Breaks & Witness-Scoped Digests (`/scene-break`)

Think of a **Session** (`sessions/session-01.md`) like an episode of a show, and a **Scene** like one continuous location/time beat inside that episode.

When a 30-turn conversation at the diner wraps up and your character heads home for the night:
1. Click **Scene Break** in the composer (or run `/scene-break` in chat).
2. Tavern-Lite condenses those 30 turns into a crisp, explicitly dated **Scene Digest** (5–8 durable bullet points) stamped with **`witnesses`** (the exact character slugs who were physically present).
3. It retires the old scene's `tavern-narrator` subagent and resets the active transcript window.

**Why this feels magical in play:**
- Scene 2 starts lightning-fast with a fresh KV prefix cache instead of dragging 30 turns of diner small talk along.
- Because the digest records `witnesses: [leo, marcus]`, Marcus remembers every promise made at the diner — while Vera (who wasn't in `witnesses`) has zero omniscient knowledge of it!

---

## 2. Progress Clocks & In-World Calendar (`Clocks` Drawer)

Borrowed from narrative tabletop games like *Blades in the Dark*, a **Progress Clock** is a simple 4-, 6-, or 8-segment circle (`2/6`) that tracks an approaching off-screen event, slow-burn shift, or background threat.

### Great Ways RPers Use Clocks
- **Slow-Burn Pacing:** `Vera Trusts Leo Again (0/6)` — stops the AI from rushing an emotional arc in a single conversation!
- **Tension & Investigation Heat:** `Harbor Watch Patrol Closes In (3/4)` — every noisy mistake ticks it `+1`; at `4/4`, the consequence triggers on-screen.
- **Projects & Deadlines:** `Decode the Encrypted Drive (2/8)` or ` Gala Night Preparations (4/6)`.

Alongside Clocks, the **Upcoming Calendar** stores explicitly dated future events (`2026-10-16 20:00 — Dinner at Vera's apartment`). As the in-world clock reaches that date, Tavern-Lite highlights `[TODAY]` / `[TOMORROW]` events automatically so promised plans are never forgotten.

---

## 3. The Silent Background Clerk (`tavern-clerk`)

Updating character cards by hand every few turns is tedious — and making `tavern-narrator` update five YAML/Markdown files on every turn would slow down your story replies.

Instead, every ~5 turns (and on `/scene-break`), Tavern-Lite quietly dispatches **`tavern-clerk`** on a fast lightweight model (`flash`) **asynchronously in the background** while you read:
- It audits **only on-screen witnesses** (`enforce_witness: true` prevents it from touching off-screen characters).
- If an NPC learned a concrete new fact, shifted mood, or changed their immediate goal, the Clerk adds one dated positive bullet to `## Knowledge Boundary` or updates `## Current Focus`.
- If a clock or calendar plan changed in canon, it ticks it automatically — adding **zero latency** to your story turns.

---

## 4. The Cold Clue Ledger (Gradual Suspicion Instead of Instant Psychic NPCs)

Suppose your character sneaks back into an apartment at 3 AM with mud on their coat and gives a plausible cover story to a sleepy roommate.
- A bad AI makes the roommate *instantly suspicious* on incident #1.
- Ignoring it completely means the roommate *never* notices even after 5 sketchy excuses.

Tavern-Lite's **Cold Clue Ledger** (`gm-notes/clue-ledger.yaml`, viewable inside **Director → Cold Clue Ledger**) tracks isolated bystander near-misses **completely hidden from `tavern-narrator`**:
- Incident 1 logs neutrally (`1/3`): *"Oct 14: Saw Leo return at 03:10 with wet mud on his cuffs; Leo said his cab broke down on Bayview."* Because it's still cold (`1/3`), the Narrator doesn't even see it — zero forced suspicion!
- Only when repeated near-misses cross that NPC's threshold (`3/3`) does the connected pattern promote onto the NPC's card, letting them put two and two together naturally!

---

## 5. End-of-Session Rollover & Temporal Decay (`/end-session`)

When you wrap up an evening of play, run **`/end-session`**:
1. Writes a spoiler-shielded episode recap (`chronicle/session-NN-summary.md`).
2. Updates **`chronicle/story-so-far.md`** using **3-tier temporal compression** (recent days keep specific dated bullets; last month compresses into concise period summaries; older history distills into permanent canon milestones) — so a 40-session campaign stays sharp without ever overflowing context.
3. Compacts verbose NPC `Knowledge Boundary` lists, prunes passed calendar dates, and optionally rolls a quiet off-screen world pulse for `/plan`.
