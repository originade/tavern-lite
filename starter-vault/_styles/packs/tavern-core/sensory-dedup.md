---
name: sensory-dedup
label: 3-Turn Sensory Dedup
tag: dedup
order: 50
description: Prevent recycling props, tics, or ambient details already highlighted in the prior 3 turns.
default_enabled: true
---

<dedup>
window: ban repeating props clothing tics or ambient details from prior 3 turns -> introduce one fresh concrete detail or skip straight to action
exception: revisit a recent prop or detail only when direct physical motion or interaction alters its state
traits: ban re-listing static PC traits -> show direct NPC physical or verbal reaction instead
</dedup>
