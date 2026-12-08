# Daemon: talking to Auren

**Press Super+A, speak, press Super+A again** (Super+Shift+A starts a fresh conversation the same way). Auren listens with the ears, thinks with the brain (and its tools), and answers with the voice.

| Part | What | Code |
|---|---|---|
| Keys | In `~/.config/hypr/bindings.lua`: Super+A runs `auren-ctl talk` (start listening; again: stop and send), Super+Shift+A runs `auren-ctl talk-fresh` (the same, but the brain restarts with an empty conversation while you speak). The key toggles listening; it does not need to be held. If you forget the second press, it sends by itself when you go quiet (see Auto-send below); it also stops after 2 minutes (`MAX_LISTEN`), since the speech service bills per second | `auren-ctl` (`src/auren/ctl.py`) |
| Auto-send | When no new words come in (counted from the live transcript, so a fan or music doesn't count as talking; words that only the final transcript adds were said before the silence, so they don't count; and since those last words of a sentence come late, for 2.5 s after the last new word a mic that still sounds like speech counts too). **Off (the default):** after 3 s of quiet the bubble (or the OSD, without the mascot) says "Press Super+A to send"; talking again takes it away; after 12 s it sends by itself. **On:** it sends after `listen.autosend_after` seconds (default 5, 1 to 15), with no reminder. Saying nothing at all stops listening after 12 s ("Didn't catch that"). A talk key pressed within 2 s of a send by itself (counted from when the send is done) is ignored, so pressing to send just too late neither starts a new listen nor stops the answer; after "nothing said" a press is a new try. If the quiet watch itself fails, the listen is stopped and the error shown, since the watch also enforces the 2-minute limit. `auren-ctl autosend on\|off\|toggle`, `auren-ctl autosend after 5`, or the panel's Voice page; shown in `state.json` as `autosend`, `autosendAfter`, and `remind` while the reminder is up | `Daemon._watch_quiet()`, `daemon.after_quiet()`, `Listening.quiet_seconds` |
| Ears | AssemblyAI streaming, Universal-3.5 Pro, push-to-talk settings from decision 0002. The connection is open during a listening session. The text is returned as soon as the final turn arrives after sending (~0.3 s in the original tests) | `src/auren/ears.py` |
| Vocabulary | 100 terms: user words, core names (herdr, Codex, Claude, Omarchy…), detected bookmark names, web apps, recent projects, apps | `ears.vocabulary()`, `src/auren/data/vocab.txt` |
| Your own words | `auren vocab add <word>` / `remove <word>` / `list` (also the bar panel's Vocabulary page) keep them in `~/.config/auren/vocab.txt`, ahead of the built-in list. A word the built-in list or yours already has is refused (case and spacing ignored), and so is one past the limit: 100 less the number of built-in words (`vocab.capacity()`, so it follows the built-in list), shown in the panel as "N of M". The daemon is told to `reload`, so a new word is used from the next press, with no restart | `src/auren/vocab.py`, `Daemon._reload()` |
| Brain | `Brain`: Claude Haiku through Claude Code kept warm; Codex backup on a usage limit. One request at a time; later ones wait. Only the brain the mode uses runs: in `codex` mode no main Claude brain process is started; the full-access send judge may still start Claude separately, and switching modes starts or stops it between answers | `src/auren/brain/`, `Brain.warm()` |
| Models | `brain.claude_model` (Claude Code's `--model`, default `haiku`), `brain.codex_model` (default `gpt-6-luna`) and `brain.codex_effort` (default `low`) in `config.toml`. A new Claude model restarts its process (fresh conversation); Codex's apply from the next request. `auren chat --model` overrides Claude's for that chat | `Brain.set_claude()`, `Brain.set_codex()` |
| Voice | Gradium's Phonon 31m through `ptts`, on the CPU: Everly, speed 1.0 (decision 0001). Sentence by sentence, each streamed into `pw-cat` in chunks as it is decoded, so the first words play ~0.1 s after synthesis starts | `src/auren/voice.py` |
| Interrupting | Pressing Super+A while Auren is speaking stops the voice and starts listening. While it thinks or works, Super+A (or Super+Shift+A) stops it instead, keeping the conversation ([safety.md](safety.md#stopping)) | `Daemon.command()` |
| Voice choice | `auren-ctl voice-name Hugh [sample]` (any case; also the bar panel and a phone's `voice.set`, the same setting): Everly (the default), Juniper, Hugh or Trevor, the list in `voice.VOICES`. Saved in `~/.config/auren/config.toml`, says the sample (or "Hi, this is Hugh.") when idle. Picking a mascot in the panel uses this to switch to its voice and say hello. A Supertonic name left in `config.toml` (`F2`, `M3`, …) becomes Everly once, with a log line | `Daemon.set_voice_name()`, `Voice.set_voice()` |
| Claude's effort | `auren-ctl effort low\|medium\|high\|xhigh\|max` (also the panel's Brain page). Claude Code's `--effort` is fixed when its process starts, so this restarts the brain (warm, ~1 s), which starts a fresh conversation; it waits for an answer in progress. Saved in `config.toml`, shown in `state.json` as `effort`. Low is decision 0003's default | `Brain.set_claude()`, `Daemon._set_claude()` |
| Codex's effort | `auren-ctl codex-effort minimal\|low\|medium\|high\|xhigh` (also the panel's Brain page while Codex answers). Codex starts a process per request, so it applies from the next one: nothing restarts. Saved in `config.toml` as `brain.codex_effort`, shown in `state.json` as `codexEffort`. Low is the default | `Brain.set_codex()` |
| Approval level | `auren-ctl safety ask\|task\|free\|never` (also the panel's Brain page, or `safety.level` in `config.toml`): how much it asks before risky actions, see [safety.md](safety.md#approval-levels). Takes effect at once and ends what an earlier yes covered; shown in `state.json` as `safety` | `Daemon.command()`, `Runtime.set_level()` |
| Answering | A plain yes or no right after it asked is read by the daemon itself and runs what was asked without the brain; anything more goes to the brain. `auren-ctl yes\|no` (and the bubble's buttons) answer whatever the bubble shows ([safety.md](safety.md#who-reads-the-answer)) | `Daemon.respond()`, `Daemon._answer()` |
| Voice tuning | `auren-ctl tts speed 1.1 volume 0.8 pause 0.2` (any of them, in any order) or `tts reset`. Ranges: speed 0.8–1.25 (Phonon's `duration_delta`, 2 × (1 − speed); past these ends the pace barely changes), volume 0.1–1 (scales the samples, so it's relative to the system volume), pause 0–1 s of silence between sentences. Saved in `config.toml`, shown in `state.json` as `tts`; the panel's Voice page sets them | `voice.tuning()`, `Voice.tune()`, `Daemon._tts()` |
| Feedback | The mascot ([mascot.md](mascot.md)). Omarchy's OSD shows short statuses with an icon each. Each action (clicking, dragging, typing, opening an app...; not quick reads, screenshots, or what shows its own feedback such as volume) always shows there, even with the mascot's bubble up. The other statuses (listening, thinking, didn't catch that, stopped) show only when the mascot isn't on screen (not running, hidden, or its bubble off). Replies (with the voice off) and errors come as notifications, to read in full. Auren closes its own OSD note before a screenshot, so the brain doesn't see it | `src/auren/notice.py`, `live.notice_kind()` |
| State | `$XDG_RUNTIME_DIR/auren/state.json`: `{state: starting, idle, listening, thinking, working, speaking, error or off; detail (live transcript, activity phrase or the sentence being spoken); since; pid; brain; mode; voice, voiceName, voices, tts; autosend, autosendAfter; transcript, tool, mouse, remind, reply, awaiting + question + until}`, for the mascot and the bar plugin. `$XDG_RUNTIME_DIR/auren/level`: mic/voice loudness 0..1 | `src/auren/live.py` |
| Logs | `~/.local/state/auren/daemon.log` (a tool that fails is logged with its arguments, typed or sent text only as its length; an approved action that fails with its question; an unexpected error with its traceback); every exchange in `~/.local/state/auren/history.jsonl` (transcript, reply, tools, timings, which brain) | |

## Fresh conversation

The brain keeps one conversation going, and starts a fresh one by itself past ~80k tokens. Saying just
"start fresh", "new conversation", "forget everything" (also "forget all that", "reset the conversation")
or running `auren-ctl forget` starts a fresh one now. ("Clear your memory" is one of these only with memory
off; with memory on it could mean a wipe, so it goes to the brain, which can ask.) It doesn't go to the
brain: the daemon matches the phrase (`daemon.FORGET`), restarts the Claude process (warm, ~1 s; not in codex mode) and
clears the Codex backup's recent exchanges. History, routines and settings stay. Tested: a word taught
before "start fresh" was unknown after it.

## Memory

What Auren remembers about the user (decision [0004](decisions/0004-memory.md)) lives in
`~/.local/state/auren/memory/` as Markdown: `core.md` (sent with every request, kept within about 500
tokens, pinned facts first), `prefs.md`, `loops.md`, `people/<name>.md`, `projects/<name>.md` and
`secrets.md` (mode 0600, never searched or in the prompt). A fact is one list item, with its id and dates
in an HTML comment at the end of the line. `index.sqlite` is a keyword index (SQLite FTS5, BM25) over the
files and `history.jsonl`, brought up to date before each search and rebuilt if it is corrupt (one that
is only busy is waited for, then kept). Every change to the files holds `memory.lock` (`fcntl.flock`,
next to the folder) exclusively, and a search, its index update and the core read the secrets and facts
holding it shared, so the daemon, `auren chat` and `auren ask` can save and search at once and a search
never uses a guard from before a secret was saved. The core goes in a `<memory>` block after the snapshot in
each request's message, not in the system prompt: a warm Claude process keeps the prompt it started with,
and the core changes with every save. The memory rules stay in the system prompt.

The brain gets six tools: `memory_search`, `memory_secret`, `memory_save`, `memory_forget`,
`memory_pin` and `memory_remind` (see Speaking first). Said on its own, without going to the brain:

- "turn off your memory" / "turn your memory back on" (also "memory off", "switch the memory on"):
  `memory.enabled` in `config.toml` (`daemon.MEMORY_TOGGLE`). Said or typed on its own: a question
  ("memory off?") or a quotation goes to the brain. `daemon.set_memory` does it as one step holding the
  answer lock: write `config.toml` (if that fails, nothing changes and Auren says so), set the switch,
  restart Claude and clear the Codex backup. So it waits for an answer in progress, and a request asked
  after it runs after the whole switch. Off, the prompt and the tool list are what they were without
  memory. `auren memory on|off` sends the socket command `memory on|off`, which does the same (and
  switches it itself, `memory.switch`, when the daemon isn't running); `auren memory status|show|path`
  read the files. A `reload` (`auren config set memory.enabled …`) that changes it does the same switch
  before it replies.
- The switch holds for every process: each reads `memory.enabled` from `config.toml` (again only when the
  file changed; a file with a mistake in it keeps the last value) when a request starts and at each memory
  tool call. Switching and wiping move `memory.gen` (next to the memory folder, so memory off creates
  nothing in it) on, holding `memory.lock`. The daemon before each answer, and `auren chat` before each
  message, compare `memory.state()` with what their Claude started with and start it again if it changed.
- "wipe your memory" (also "erase all of your memory", "delete your memory about me"): asks first at
  every approval level, Full access too (`daemon.MEMORY_WIPE`). Only a "yes" (`parse_answer`) as the next
  thing said deletes the memory folder; anything else, including a question about it, cancels the wipe.
  Nothing about it goes to the brain, which can't approve it. The fresh conversation comes before any
  request that was waiting.
- A memory tool holds `memory.LOCK` and `memory.lock` for its whole work, and turning memory off or
  wiping it takes the same locks and moves `memory.generation()` on: a tool call that began before (an
  interrupted answer's, another process's) does nothing and says so.

`auren memory import history [--preview] [--restart] [--batch N]` and `auren memory import obsidian
[vault] [--folder F]... [--tag T]... [--preview] [--batch N]` (`memory/imports.py`) don't involve the
daemon. They read their source in batches (20 exchanges or note pieces; a note is given to the model as an
exchange of what was said), and give each batch to `imports.extract`, which is `memory.extract.facts`.
Only its additions are kept and shown (an import reads the past, so it never updates, replaces or closes a
fact); only a "yes" saves that batch, through `memory.extract.apply(ops, gen=gen)` with the generation
taken when the command began, so nothing is saved if memory was turned off, switched or wiped since,
including during the question. Additions that hold a secret's value or look like one, or that are already
saved, are left out. The history import keeps its own place in `memory.imported` (next to the memory
folder; `--restart` starts from the beginning; a history.jsonl replaced or shortened starts again), written
only after a saved batch, never going back, and removed by a wipe; it never passes `checkpoint` to
`apply`. If no model answers (`BrainError`, `UsageLimit`), it stops with that batch unsaved. Without
`--folder` or `--tag`, the Obsidian import lists the vault's folders and tags and asks which. With memory
off (or on macOS) both refuse before reading anything.

With memory on, "clear your memory" goes to the brain, which asks whether you mean a fresh conversation
or a wipe; with memory off it is a fresh conversation, as before.

Memory is Linux only for now: on macOS the setting is ignored and it stays off; the phrases and
`auren memory on|off` say it isn't available, and a reload doesn't restart anything for it. Settings: `memory.enabled`
(default on) and `memory.extract`, plus the `proactive.*` settings below. `memory.extract` is read by a
later phase and does nothing yet.

## Speaking first

With memory on, Auren can speak without being asked (`src/auren/proactive/`). It is Linux only. It runs
only while memory is on and `proactive.briefing`, `proactive.interrupts` or `proactive.heartbeat` is on. With memory off, or on
macOS, no task starts and no file is read or written. The daemon starts the loop in `serve()`, and starts
or stops it when memory is turned on or off and when a `proactive.*` setting changes.

What it says:

- **Reminders** (`proactive.interrupts`). "Remind me at five to call Sam" goes to the brain, which calls
  `memory_remind(text, when)`. The brain works out the time from the snapshot's date and time, as
  `YYYY-MM-DDTHH:MM`, local time. The tool refuses a time that has passed, and a local time the clocks skip
  (it names the next time that exists). The reminder is an open loop in `loops.md` with a `due=` field that
  carries its UTC offset, so it is one instant: moving to another time zone doesn't move it, and a time
  that happens twice when the clocks go back is the first one unless the offset says otherwise. When it comes due, Auren says it once ("Reminder: call Sam."). The loop
  stays open. One that came due while Auren was off is said once when it is back ("A reminder from 5 pm:
  ..."). Giving it a new time makes it due again.
- **Events** (`proactive.interrupts`), polled every 45 seconds. An agent job Auren started in herdr
  finished, or a command job finished or failed. Auren compares its own `herdr-jobs.json` with what it
  last saw. A job already over when first seen says nothing, unless it started after the loop did (one that
  started and ended between two polls is told). A `herdr-jobs.json` that can't be read, or is half written,
  changes nothing, and a poll where herdr or a pane couldn't be read doesn't count, so a job that ran
  meanwhile is still told. A job's name is never in a key on disk: keys hold a hash of it. The battery is
  under 15% while
  discharging: once per discharge. An Auren update is ready: once per version.
- **The briefing** (`proactive.briefing`). It comes at the first sight of the user on a new day and when
  they are back after more than 4 hours away. It is 15 to 20 seconds, at most about 60 words. It holds a
  greeting, what is due today, jobs since the last briefing, and machine problems (battery, an update,
  failed user services). One Claude Haiku call writes it, outside the conversation, with no tools, no MCP
  servers and none of the user's Claude settings; the facts go in on stdin from a temporary file. No other
  model is tried: if Claude isn't installed, fails or is at its usage limit, if the brain is in `codex`
  mode or Codex is standing in, or if the one written holds a saved secret's value, a plain one is built
  from the same facts. Each call runs in its own process group, killed whole (even after its leader has
  exited) on Stop, at the end of the call or after 60 seconds. A briefing kept for later is checked for
  secrets again before it is said. A briefing consumes the reminders it names; the plain one names them
  all. A briefing held back by the quiet rules for 3 hours is dropped. "What's up", "brief
  me" or "give me the status", said on its own, asks for it now (`daemon.BRIEF`). Stop stops that call
  only, not a briefing the loop is writing. Without memory or with briefings off, these go to the brain as
  before.
- **The heartbeat** (`proactive.heartbeat`, off by default: it spends your Claude allowance unprompted).
  Every `proactive.heartbeat_minutes` (30), the first one that long after the daemon starts, one Claude
  Haiku call (never Codex) is shown the time, `core.md`, the open loops and the recent events,
  and answers either nothing or one short remark. Most of the time it is nothing, and Auren stays silent.
  A remark waits for quiet like anything else. At most `proactive.daily_cap` (3) remarks are heard a day,
  days starting at 4 am, and once they are heard no call is made until the next day. A beat that comes
  while Auren is busy or a quiet rule holds is put off without a call and tried again every minute. When
  the Claude call fails or is at its limit, or the brain is on Codex, it skips that beat and says nothing. A loop, an event or a line of the core that holds a saved
  secret's value is left out of the call, and a remark that holds one is dropped; a remark is checked again
  just before it is said. It is delivered like the rest: marked as it starts to be heard, and put
  back on the talk key or a quiet rule, so only a remark heard counts toward the cap. It is also dropped if memory was turned off, switched off and on, or wiped
  after it was written, or the heartbeat turned off. Turning the heartbeat or memory off during a call
  stops the call and waits for it to end. Its own module is `src/auren/proactive/heartbeat.py`.

The away signal is the screen lock. Every 45 seconds the loop checks whether the screen is locked, from
one source. On Omarchy (`omarchy-shell` installed) it is the shell's lock plugin
(`omarchy-shell lock isLocked`) alone: if that can't be read, the lock is unknown. Otherwise, under
Hyprland (`HYPRLAND_INSTANCE_SIGNATURE` set), it is the compositor (`hyprctl -j monitors`: a monitor
blocked by `LOCK` is locked, whichever locker holds it; a monitor without that field is unknown).
Elsewhere it is logind's `LockedHint` for the session (`yes` locked, `no` unlocked). Unknown counts as
quiet and as not seen. While the screen is unlocked, the user counts as there. The last time
they were seen is kept on disk, so a suspend, a shutdown or a stopped daemon all count as time away. Omarchy
locks the screen after a few idle minutes. Days start at 4 am. The day's first briefing also needs an
hour away, so working past 4 am doesn't bring one.

When it waits. Nothing is said while Auren is listening, thinking, working or speaking, while a request
is open, while the talk key is held, or while a question waits for a yes or no. It then waits 3 more
seconds. It also keeps quiet when:

- do not disturb is on (mako's `do-not-disturb` mode, or the Omarchy shell's switch);
- the window in front is fullscreen (`hyprctl activewindow -j`);
- another app is recording from the microphone (`pactl`). Auren's own recording doesn't count (it is
  marked with `auren.ears` set to the daemon's pid), nor do speaker monitors, paused streams or level
  meters;
- the screen is locked.

A check that fails counts as quiet, and is logged once. One that has failed without a break for 30
minutes is logged again and shown as `proactivePaused` ("proactive paused: screen locked failing") in
`state.json` and `auren-ctl status`, until it works again. A do-not-disturb switch that isn't installed
can't be on. The rules are asked again once a briefing is written, and the microphone and the lock are
asked side by side every second while it speaks: the first to come on stops it, without waiting for the
other. "What's up" ignores these rules and works while paused.

How it speaks. Everything waiting is said as one utterance ("Two things. ..."), reminders first, up to
four items ("And 2 more."); the rest waits for the next one. A reminder or alert that holds a saved
secret's value is said plainly ("A reminder you set is due."). It is spoken with the normal voice and
bubble, holding the answer lock like a reply, so a request asked meanwhile waits for it (so does
`auren-ctl say`). A request is never interrupted. Delivery is at most once: what is said is written to
`.proactive.json` before any audio plays, so a daemon that crashes after that, even before a word, counts
it as heard and doesn't say it again. If the talk key or a quiet rule cuts it off, or it fails before any
audio, the mark is undone before the lock is let go, and it is said later; Stop counts it as heard. "What's
up" is delivered the same way. A wipe, or memory turned off, between writing it and saying it means it
isn't said. Once its audio starts (or its bubble shows) it is kept in `history.jsonl` like a reply, with
`source: "proactive"` (a line cut off and said again appears twice). The brain is told what was said with
the next message. Each utterance has its own stop flag, so a Stop or talk key that comes before its audio
starts still stops it; turning the loop off mid-sentence stops the voice and goes back to idle. With the
voice off, Stop and the talk key end a proactive bubble at once; a reply's bubble keeps its reading time.

## Running it

It runs as a systemd user service that starts with the graphical session, with the desktop:

```bash
systemctl --user status auren          # is it running
journalctl --user -u auren -f          # watch it
systemctl --user restart auren         # after code changes
systemctl --user disable --now auren   # turn it off
```

The unit template is `systemd/auren.service`; the installer writes a configured copy into `~/.config/systemd/user/`.

Control it from a terminal:

```bash
auren-ctl status
auren-ctl ask "what time is it"    # typed request, spoken reply
auren-ctl say "hello"
auren-ctl cancel                    # stop listening, thinking, working or speaking
auren-ctl forget                    # fresh conversation (same as saying "start fresh")
auren-ctl tts speed 1.1 pause 0.2   # how the voice speaks; tts reset for the defaults
auren-ctl effort high               # Claude thinks harder (and slower); starts a fresh conversation
auren-ctl codex-effort medium       # the same for Codex, from its next answer
auren-ctl safety task               # ask once per task; ask | task | free
auren-ctl autosend on               # send when you stop talking; autosend after 3 sets the wait
auren-ctl yes                       # answer what it is asking (no: drop it)
```

## Measured (2026-10-10)

- **Start-up:** 0.9–1.0 s (voice model plus brain process).
- **Typed request to reply text:** 1.7–1.9 s for questions the live snapshot answers; ~3–5 s with tool calls.
- **Spoken reply:** the first sentence starts ~0.3 s after the text is ready.
- **Memory:** the daemon uses ~520 MB (mostly the Supertonic models), plus the Claude Code process.
  With Phonon (2026-11-19, 16-core desktop): the loaded model ~210 MB; ~760 MB once it has spoken.
  Loading it from the cache takes ~0.5 s; it synthesizes ~5x faster than real time.

Later, on a 2-core Intel i3 laptop with 8 GB of RAM, over 932 requests answered by Haiku, median time
from hearing you to the reply:

| Request | Median |
|---|---|
| A plain answer ("what time is it?") | 1.9 s |
| One action ("open Obsidian on workspace 2") | 3.8 s |
| Several steps (look, click, type) | 10.1 s |

The transcript is ready 0.4 s after the second key press.

## Settings and routines

Settings live in `~/.config/auren/config.toml`. The panel and CLI keep your comments when they change it.

```bash
auren config                          # show settings and defaults
auren config set brain.mode codex
auren config set voice.speed 1.1
auren config set integrations.browser false
auren vocab add "Your Project"
auren chat                            # a separate terminal conversation that shows tool calls
```

Put personal instructions in `~/.config/auren/instructions.md` and repeatable workflows in
`~/.config/auren/routines/*.md`. Auren detects installed apps, the default browser, coding agents,
and common project folders. Use `auren config` to override what it detects.

## Not yet

- The heartbeat taking "not now" or "stop suggesting that" as a preference.
- A wake word; dictation mode.
