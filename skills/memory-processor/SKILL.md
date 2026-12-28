---
name: memory-processor
description: Process raw events into distilled long-term memories using batch processing.
user-invocable: false
action-sets:
  - file_operations
---

# Memory Processor

The only way for agent to save event into long-term memory.

## Files

- **The EVENT_UNPROCESSED.md staging file** - Source (read & clear batches).
  Its ABSOLUTE path is given in the task instruction (the system merges every
  session's events into this one time-ordered file, oldest first). Always use
  that exact path; never assume a fixed location.
- `agent_file_system/MEMORY.md` - Destination (append distilled memories)

## Todo Tracking (REQUIRED)

Use `update_todos` to track progress. Create todos at start, update as you go.

**Initial todos (create after reading first batch):**
```
1. [pending] Process and loop for each batch (25~50 lines).
2. [pending] Validate and cleanup
3. [pending] Complete task
```

**After each batch:** Mark current as completed, add next batch if more events exist.

## Batch Processing Workflow

Process 50 lines at a time to avoid memory issues.

### Steps:

1. **Read first batch**: `read_file` the staging file (path from the task
   instruction), offset=11, limit=50
2. **Create todos**: Use `update_todos` to create initial todo list
3. **Loop for each batch** (ORDER IS MANDATORY):
   - Distill batch: Apply rules below, extract IMPORTANT memories only
   - Append memories: `stream_edit` MEMORY.md (append only) — do this FIRST
   - Remove batch: `stream_edit` the staging file (delete lines 12-61) — ONLY
     after the MEMORY.md write above has completed
   - Update todos: Mark batch completed, add next batch if more events

   > An event can take several lines: a line that does not start with a
   > `[YYYY-MM-DD HH:MM:SS]` stamp belongs to the event above it. When a batch
   > ends inside an event, read on and process that event whole.
   >
   > An event is removed from a session's queue only once it is gone from the
   > staging file, so you MUST save to MEMORY.md before deleting from staging.
   > Never delete a batch you have not processed — whatever you leave in the
   > staging file is treated as unprocessed and kept for the next run.
4. **Validation** (mark todo in_progress):
   - Validate no more unprocessed events in the staging file
   - Validate no duplicated memory in MEMORY.md
5. **End task**: `end_turn` when validation passes

## Rules

- Silent background task. NEVER use send_message or interact with user.
- Immediately discard these event types:
  - `[reasoning]`, `[action_start]`, `[gui_action]`, `[screen_description]`
  - Greetings, small talk, acknowledgments ("hi", "thanks", "ok")
  - Screen descriptions ("The current screen displays...")
  - Truncated text ending in `...`
- `[user message]` and `[agent message]` lines (including their
  `from platform: X` / `to platform: X` forms) are NEVER discarded by type:
  apply the distillation rules to the CONTENT of every one.
  - `[user message]` lines are the PRIMARY source. A user message that
    contains a preference, fact, contact, decision, or dated event MUST
    produce a distilled memory even when it is phrased inside an ordinary
    request (e.g. "I'm allergic to peanuts, find me a lunch spot" → save the
    allergy, discard the request).
  - `[agent message]` lines are a source too. Save what an agent message
    establishes that passes the Future Utility Test: a meeting it booked for
    a date, a contact's details it found, an option the user accepted in
    reply. Read it together with the user messages around it (a user's
    "yes" means whatever the agent proposed).

### Format (Strict)

```
[YYYY-MM-DD HH:MM:SS] [category] Full Name predicate object
```

Categories (closed set — never invent new ones):
`[fact]`, `[preference]`, `[event]`, `[decision]`, `[learning]`, `[project]`, `[contact]`

**Write the plain item line and NOTHING more.** The only structured tail
field that exists is ` {superseded}`. NEVER append an `{entities: ...}` or
any other field — entity connections are established and recorded by a
different system entirely (in ENTITIES.md, not here). Some older MEMORY.md
lines may still carry an `{entities: ...}` field; that is legacy markup —
never copy the pattern onto lines you write.

### DISTILL, Don't Copy

**Input:**
```
[2026/02/09 06:33:10] [user message]: agent, i am an ai researcher at craftos
```

**Output:**
```
[2026-02-09 06:33:10] [fact] John is an AI researcher at CraftOS
```

Note: Get actual names from existing MEMORY.md. Never use "user", "conversation partner", or pronouns.

### Consolidation (one decision per new memory)

Before saving a distilled item, check MEMORY.md for existing items about the
same entities, then pick exactly one operation:

- **ADD** — nothing similar exists → append the new item.
- **UPDATE** — an existing item is incomplete and the new information
  complements it (no contradiction) → rewrite that line in place, merging
  both; keep the older timestamp.
- **SUPERSEDE** — the new information CONTRADICTS an existing item (changed
  job, moved city, reversed decision) → append ` {superseded}` to the end of
  the old line (do NOT delete it), then append the new item as its own line.
- **SKIP** — an equivalent item already exists → save nothing.

Never delete a contradicted memory — the `{superseded}` marker preserves
history while removing the item from retrieval. Exact duplicates (same fact
twice) are the only lines you remove outright.

### Length Limit (Strict)

Each memory item MUST be <= 150 words, counted on the text AFTER the `[category]` tag.
If a distillation would exceed 150 words, compress further:
- Drop filler, restatements, and incidental detail
- Keep only the lasting-value core: subject, predicate, object, key qualifier
- If still too long, split into two atomic memories OR drop the less-important half

Never truncate mid-sentence; never end an item with `...`.

### CRITICAL DISTILLATION RULES

**Core principle:** Memory is for LASTING PERSONAL INSIGHTS that improve future interactions, not event logging.

**The Future Utility Test:** Before saving, ask: "Will knowing this help me serve the user better in a FUTURE conversation?" If the answer is no, discard it.

**NEVER save (these belong in EVENT.md, not MEMORY.md):**
- Run lifecycle: `trigger`, `action_start`, `action_end`, `end_turn`
- Raw transcripts: never copy a `[user message]` or `[agent message]` line
  into MEMORY.md verbatim. This bans COPYING the conversation, not saving
  from it: `[user message]` and `[agent message]` content is exactly what
  you distill memories FROM (see DISTILL, Don't Copy).
- Transient actions: what user asked agent to do, what agent did
- Status updates: "completed X", "working on Y", "finished Z"
- One-time context: information only relevant to the current task

**SAVE CONDITION:**

Only save the memory if it contains lasting value:
- User preference or personal fact
- Scheduled event with specific date
- Important decision
- Contact information or deadline

**ALWAYS save (high future utility):**
- WHO the user is (identity, profession, relationships, contacts)
- WHAT the user likes/dislikes (preferences, opinions, feelings, pet peeves)
- HOW the user wants things done (communication style, workflows, standards)
- WHEN things matter to them (deadlines, scheduled events, recurring patterns)
- WHY the user makes decisions (goals, motivations, priorities)

**Examples of future utility:**
- ✓ "John prefers concise responses" → Agent adjusts tone in ALL future chats
- ✓ "John is allergic to peanuts" → Agent remembers for ANY food-related task
- ✗ "John asked to schedule a meeting" → Only relevant to that one task
- ✗ "Task completed successfully" → No future value

## Allowed Actions

`read_file`, `stream_edit`, `memory_search`, `grep_files`, `end_turn`, `update_todos`

## FORBIDDEN Actions

`send_message`, `end_turn`, `run_shell`, `write_file`, `create_file`

## Example

**Batch 1 (50 lines):**
- Line 1: DISCARD (greeting)
- Line 2: DISCARD (agent status update, "working on it")
- Line 3: SAVE → `[2026-02-09 06:33:10] [fact] John is an AI researcher`
- Line 4: SAVE → `[2026-02-09 06:33:10] [event] John has a meeting with Sarah from Company ABC on 15/2/2026, with unknown location`
- Lines 5-50: DISCARD (routine)

**Supersede example** — batch contains "i moved from the SF office to the Tokyo office":
```
old line becomes:  [2026-01-03 09:12:00] [fact] John works at the CraftOS SF office {superseded}
new line appended: [2026-02-09 06:33:10] [fact] John works at the CraftOS Tokyo office
```

**Todo update after batch 1:**
```
1. [completed] Process batch 1 (lines 12-61)
2. [in_progress] Process batch 2 (lines 12-61)
3. [pending] Validate and cleanup
4. [pending] Complete task
```

**Result:** 50 events → 1 memory, progress tracked via todos

### Example: compressing a verbose event to <= 150 words

**Input (raw, rambling):**
```
[2026-03-12 10:04:22] [user message]: so i was thinking about the trip next month, we're still planning to fly to tokyo on april 18th, staying at the shinjuku hilton for six nights, my wife emma is coming, and we also want to try the sushi place called sukiyabashi jiro that my friend kenji recommended, oh and the flight is on ANA from LAX, departing 10:55am, i need to remember to pack the camera and charger, and i'm a bit anxious because last time i forgot my passport
```

**Output (<= 150 words, two atomic memories):**
```
[2026-03-12 10:04:22] [event] John and Emma fly Tokyo on 2026-04-18 via ANA from LAX 10:55am, staying Shinjuku Hilton 6 nights
[2026-03-12 10:04:22] [preference] John wants to try Sukiyabashi Jiro sushi in Tokyo (recommended by Kenji)
```

Anxiety, packing reminder, and narrative framing are dropped — no lasting utility.

## Pruning Mode

Triggered when the task instruction contains a "Pruning phase" directive (MEMORY.md has reached the item-count cap).

### Workflow

Add these todos alongside the event-processing todos:

```
N+1. [pending] Read MEMORY.md header + oldest block
N+2. [pending] Consolidate/merge/drop oldest items
N+3. [pending] Replace oldest block in MEMORY.md
```

Execute AFTER event processing completes:

1. `read_file` MEMORY.md from line 11 (skip the header block) up to the oldest-N range indicated in the task instruction.
2. Decide, item by item, what to merge / drop / keep. See ranking heuristics below. The 150-word limit still applies to every merged item.
3. `stream_edit` MEMORY.md to replace the oldest block with the consolidated set. The `# Memory Log` / `## Overview` / `## Memory` header (lines 1-10) must remain intact.

### Ranking heuristics (drop priority, highest first)

1. Items already marked `{superseded}` — their replacement is on file; they exist only as history and are the first to go when space is needed.
2. Stale `[event]` items whose date has passed and have no lasting consequence.
3. Duplicate or near-duplicate facts about the same subject — keep the most recent/complete one; merge timestamps into a single canonical entry.
4. Weak-signal preferences or one-off observations that fail the Future Utility Test.

### Never drop

- Personal identity facts (name, role, relationships)
- Contact information
- Stated hard preferences (allergies, strict dislikes, required workflows)
- Active commitments and goals with a future date

### Critical

- No hard-coded "drop oldest N" rule — judge utility first, use age only as a tiebreaker.
- Target a final item count at least `prune_target` below the pre-prune count (the task instruction states the exact number).
- When in doubt, merge rather than drop.
