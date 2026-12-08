# 0004: Memory, and an Auren that speaks first

Date: 2026-11-29 · Status: accepted, not built (plan: [plans/memory.md](../plans/memory.md))

Auren knows the machine (the [system profile](../system-profile.md)) but not the person. Today it
keeps a conversation only inside the warm Claude process until 80,000 tokens or "forget everything".
Codex sees four exchanges. `history.jsonl` is written but never read back, and Auren never speaks
until it is spoken to. This decision adds a memory of the user and lets Auren speak up on its own.
A single switch turns it all off and gives back today's behavior.

## The switch

`memory.enabled` (default `true`) is the master switch for everything below: memory, the
briefing, interruptions and the heartbeat.

- **Off is today's Auren, exactly.** No core in the prompt, no memory tools, no extraction, no
  briefing, interruptions, heartbeat or reminder firing. The system prompt is byte-identical to the
  one without this feature (tested). `history.jsonl` is still written, as now.
- **Off keeps the data.** The memory folder is neither read nor written, and nothing is deleted.
  Turning it back on picks up where it was. A deliberate wipe is a separate command.
- **It works any time, with no restart:** the voice phrases "turn off your memory" / "turn your
  memory on" (matched by the daemon, like `FORGET`, never sent to the brain), `auren memory off|on`,
  or the panel toggle. The daemon reloads and restarts the warm Claude process between answers
  (~1 s), because the prompt and the tool list change. A request already running finishes first.
- **Linux (Omarchy) only for now.** On macOS the setting is ignored and Auren behaves as it does
  today.

## What Auren remembers

Two tiers:

| Kind | Tier | Example |
|---|---|---|
| Who you are | fact | name, work, how you like to be spoken to |
| Preferences | fact | "Zen for work, Chrome for banking" |
| People | fact | who Priya is, how you reach her |
| Projects and goals | fact | what you're building, this week's focus |
| Open loops | fact | reminders, promises, agent jobs you're waiting on |
| Episodes | raw history | past exchanges in `history.jsonl`, searched only |

Secrets may be stored too (see below). Sensitive facts (health, money and the like) are stored only
when you say "remember": extraction's model labels them `sensitive`, and code drops a labelled one unless
the exchange it cites asked to remember. There is no word list.

## Storage

Markdown files are the source of truth, in `~/.local/state/auren/memory/`:

```
core.md              always in the prompt, at most 500 tokens
prefs.md  loops.md
people/<name>.md  projects/<name>.md
secrets.md           mode 0600
index.sqlite         SQLite FTS5 over the files and history.jsonl, rebuilt when they change
```

The files can be read and edited in nvim or Obsidian, and git can track them. A corrupt index is
deleted and rebuilt. Search is by keyword (BM25), and the brain rewords its own queries.
Embeddings are left out until real use shows keyword search missing things: the daemon already
uses ~520 MB on an 8 GB laptop.

## Getting the right memory into a request

The same pattern as the profile: a small summary always goes in, and the rest is looked up.

- **Core** (`core.md`, ≤ 500 tokens) goes with every request: who you are, top preferences, current
  focus, open loops, and anything pinned. *(PR 1: it goes in a `<memory>` block after the snapshot in
  each request's message, not the system prompt, because a warm Claude process keeps the prompt it
  started with; the memory rules stay in the system prompt.)*
- **`memory_search(words)`** returns matching facts and past exchanges. It never returns secrets.
- **`memory_secret(name)`** returns one secret, and only when the request needs it ("log into the
  router"). Secrets are never in the core and never spoken. Passwords are typed straight into the
  field. *Memory files are local, but whatever the brain reads goes to the model provider with that
  request.* That is why secrets are only fetched one at a time.
- **`memory_save`, `memory_forget`, `memory_pin`** for "remember…", "forget that…" and "always keep in
  mind…".

The tools live in the daemon's tool runtime (architecture rule 4), so Claude and Codex behave the
same.

## Getting memories in

1. **Explicit:** "remember…" saves at once.
2. **Extraction:** after 5 idle minutes, and before every fresh conversation (the 80k reset or
   "forget everything"), a separate one-off Haiku call reads the new exchanges. It updates existing
   memories instead of duplicating them, marks a contradicted fact as replaced, closes finished
   loops, and rewrites `core.md` within budget, keeping pinned items. Each automatic save is listed
   in the panel with a delete button.
3. **Imports:** `auren memory import <source>` shows a preview, then saves. It supports the
   `history.jsonl` backfill and an Obsidian vault. Claude.ai and Notion memory come later.

**Ageing.** A fact unused and unmentioned for 90 days leaves the core and stays searchable. Nothing is
deleted unless you ask.

**Phrases.** "Forget everything" keeps its meaning: reset the conversation only. "Clear your memory"
is removed from `daemon.FORGET`, because it now sounds like a wipe. "Wipe your memory about me"
deletes the memory folder. It always asks first, even on Full access. "What do you know about me"
summarises the core.

## Speaking first

All three are under the master switch.

- **Briefing.** At the first session of the day, and after more than 4 hours away, Auren gives a
  15–20 second spoken summary, also shown in the mascot bubble. It covers a greeting, loops due
  today, agent jobs that finished or failed while you were away, and problems with the machine
  (battery, update, failed services). "What's up" gives one any time.
- **Interruptions.** Auren speaks up when an agent job finishes or fails, a reminder is due, the
  battery drops under 15%, or an update is ready. It stays quiet while notifications are on do not
  disturb (mako), a window is full screen, or another app is using the mic. Anything that arrives
  then is queued and said once it's clear. A scheduler in the daemon fires reminders ("remind me
  at five").
- **Heartbeat.** While you're active, a one-off Haiku call every 30 minutes looks at the snapshot,
  the core and the loops, and decides whether anything is worth saying. It is capped at 3 remarks a
  day, follows the same quiet rules, and "not now" / "stop suggesting that" is saved as a
  preference.

**Which brain.** Extraction, the briefing and the heartbeat run as their own one-off calls, outside
the main conversation, so they never wait behind a request or fill its context. They use Claude only
(no tools, no MCP servers, an empty config), so what they send goes to one provider: on a usage limit
extraction keeps its checkpoint and tries again next time, and the heartbeat skips its turn.

## Settings

```toml
[memory]
enabled = true          # master switch: false is today's Auren
extract = true

[proactive]
briefing = true
interrupts = true
heartbeat = false       # spends the user's Claude allowance unprompted, so it is opt-in
heartbeat_minutes = 30
daily_cap = 3
```

These are generic defaults (architecture rule 1). The panel gets a Memory page with the master
switch, recent automatic saves (each with delete), the core with pin/unpin, "open folder", and the
toggles above.

## Not now

Claude.ai and Notion imports, Google Calendar and Gmail as briefing sources, embeddings, and the Mac
quiet rules are left for later.

## Consequences

- Memory goes to the model provider with each request, the same way the profile does.
  [Privacy](../privacy.md) gains the memory folder, the extraction calls and the wipe command.
- The heartbeat and extraction use part of the user's Claude allowance (~16 heartbeat calls a day
  when on).
- Auren's spoken replies stay short. The briefing is the only reply allowed to run to several
  sentences.
