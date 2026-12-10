# Plan: memory, and an Auren that speaks first

Status: agreed, not started. The design and its reasons are in
[decision 0004](../decisions/0004-memory.md); this page is the order of work.

## Rules for every PR

- **Off is today's Auren.** Every PR keeps `memory.enabled = false` byte-identical to Auren without this feature: same
  system prompt, same tool list, no new files written, no background calls. Each PR adds to one test
  that asserts this (`tests/test_memory_off.py`).
- **Linux only.** On macOS the code paths are skipped (`MAC` check in one place, `memory/__init__.py`),
  and `src/auren/mac/` is not touched.
- **No personal values** (architecture rule 1). Tests use a made-up memory folder in `tests/fixtures/memory/`,
  never the real one.
- **Each PR is useful on its own** and updates the docs it changes (`privacy.md`, `daemon.md`, `ipc.md`,
  `bar-plugin.md`, `roadmap.md`).

## PR 1: store, core, tools, the switch

- `src/auren/memory/`: `store.py` (the Markdown files, atomic writes, `secrets.md` at 0600), `index.py`
  (SQLite FTS5 over the files and `history.jsonl`, rebuilt by file mtimes, deleted and rebuilt if corrupt),
  `core.py` (read `core.md`, enforce the 500-token budget, pinned items first).
- `config.py`: `MEMORY_DIR = STATE_DIR / "memory"`. `settings.py`: the `[memory]` and `[proactive]` keys.
- `brain/prompt.py`: `system_prompt()` adds the core and the memory rules only when enabled. The rules say:
  search before claiming you don't know, never say secrets aloud, fetch a secret only for the task at hand.
  (As built: the rules are in the system prompt, the core in a `<memory>` block after the snapshot in each
  message, since a warm Claude keeps the system prompt it started with.)
- `tools.py` + `server.py`: `memory_search`, `memory_secret`, `memory_save`, `memory_forget`, `memory_pin`,
  offered only when enabled.
- `daemon.py`: drop "clear your memory" from `FORGET`. Add `MEMORY_TOGGLE` ("turn off/on your memory") and
  `MEMORY_WIPE` ("wipe your memory about me", always confirmed). On toggle: reload and restart the warm
  Claude process between answers.
- `cli.py`: `auren memory on|off|status|show|path`.
- Tests: off is identical; the store round-trips; the index finds facts and history and never returns
  secrets; the core budget holds; the phrases match and don't overlap with `FORGET`.

## PR 2: extraction, ageing, Memory page

- `memory/extract.py`: a one-off Haiku call (`brain/oneoff.py`, Claude only; a limit waits for next time),
  run after 5 idle minutes and before each fresh conversation. Input: new exchanges plus the current
  files. Output: a structured list of add/update/replace/close operations, applied by code, not by the
  model writing files. Ops the model labels `sensitive` are dropped unless the cited exchange had an
  explicit "remember". A checkpoint in `memory.extracted` records the last processed exchange.
- `memory/age.py`: drop facts unused for 90 days out of the core (`last_used` is updated whenever
  search returns a fact).
- `omarchy-plugin/`: a Memory page with the master switch, recent automatic saves (delete), the core
  (pin/unpin), open folder, toggles. New socket commands in `ipc.md`.
- Tests: the operation applier (dedupe, replace, close), the sensitive-topic filter, the checkpoint, ageing.

## PR 3: imports

- `auren memory import history`: backfill `history.jsonl` in batches through the extractor, with a
  preview and a confirmation before saving. It can be resumed.
- `auren memory import obsidian [vault]`: notes the user picks (folder or tag), with the same preview.
- Tests: batching and resume on a fixture history; the preview writes nothing.
- (As built: `memory/imports.py` takes its facts from one callable, `imports.extract`, which is
  `memory.extract.facts`; it keeps only additions and saves them with `memory.extract.apply`. Progress is
  in `memory.imported`, next to the memory folder.)

## PR 4: scheduler, reminders, briefing, interruptions

- `src/auren/proactive/`: `scheduler.py` (due loops from `loops.md`, kept across restarts), `quiet.py`
  (mako do-not-disturb, full-screen via `hyprctl activewindow`, mic in use by another app via PipeWire),
  `events.py` (herdr job done/failed, battery under 15%, update ready), and a queue that speaks
  when quiet ends.
- Briefing: at the first session of the day and after more than 4 hours away (idle from Hyprland), and
  "what's up" any time. It is spoken and shown in the mascot bubble. It never starts while a request is
  running or the user is talking.
- Tests: the quiet rules with faked sources; queueing; scheduler times across a restart; briefing
  triggers.

## PR 5: heartbeat

- `proactive/heartbeat.py`: every `heartbeat_minutes` while the user is active, a one-off Haiku call
  with the snapshot, core and loops, returning either nothing or one remark. It respects `daily_cap`
  and quiet rules. "Not now" / "stop suggesting that" is saved as a preference the heartbeat reads.
  Off by default.
- Tests: the cap, quiet rules, the suppression preference, skipping when both brains are limited.
- (As built: the call gets the time, the core, the open loops and the recent events, with anything holding a
  secret left out; a beat is put off without a call while Auren is busy or quiet. The suppression
  preference is left for later.)

## Later

Claude.ai and Notion memory imports, Gmail and Google Calendar as briefing sources, embeddings if keyword
search misses, and macOS (quiet rules, then the rest).

## Checking it works

- `tests/test_memory_retrieval.py`: about 30 questions over the fixture folder ("what's my sister's name",
  "which browser for banking", "what did we decide about the mascot"). It checks that the right file and
  fact come back, with no model calls.
- An optional live run (`AUREN_LIVE=1`) asks Haiku the same questions with memory on and checks the
  spoken answers.
- By hand, after each PR: turn memory off by voice mid-session and confirm the next answer behaves
  like before, then turn it back on and confirm nothing was lost.
