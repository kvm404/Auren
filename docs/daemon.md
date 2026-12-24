# Daemon: talking to Auren

**Press Super+A, speak, press Super+A again** (Super+Shift+A starts a fresh conversation the same way). Auren listens with the ears, thinks with the brain (and its tools), and answers with the voice.

| Part | What | Code |
|---|---|---|
| Keys | In `~/.config/hypr/bindings.lua`: Super+A runs `auren-ctl talk` (start listening; again: stop and send), Super+Shift+A runs `auren-ctl talk-fresh` (the same, but the brain restarts with an empty conversation while you speak). The key toggles listening; it does not need to be held. If you forget the second press, it sends by itself when you go quiet (see Auto-send below); it also stops after 2 minutes (`MAX_LISTEN`), since the speech service bills per second | `auren-ctl` (`src/auren/ctl.py`) |
| Auto-send | When no new words come in (counted from the live transcript, so a fan or music doesn't count as talking; words that only the final transcript adds were said before the silence, so they don't count; and since those last words of a sentence come late, for 2.5 s after the last new word a mic that still sounds like speech counts too). **Off (the default):** after 3 s of quiet the bubble (or the OSD, without the mascot) says "Press Super+A to send"; talking again takes it away; after 12 s it sends by itself. **On:** it sends after `listen.autosend_after` seconds (default 5, 1 to 15), with no reminder. Saying nothing at all stops listening after 12 s ("Didn't catch that"). A talk key pressed within 2 s of a send by itself (counted from when the send is done) is ignored, so pressing to send just too late neither starts a new listen nor stops the answer; after "nothing said" a press is a new try. If the quiet watch itself fails, the listen is stopped and the error shown, since the watch also enforces the 2-minute limit. `auren-ctl autosend on\|off\|toggle`, `auren-ctl autosend after 5`, or the panel's Voice page; shown in `state.json` as `autosend`, `autosendAfter`, and `remind` while the reminder is up | `Daemon._watch_quiet()`, `daemon.after_quiet()`, `Listening.quiet_seconds` |
| Ears | AssemblyAI streaming, STT 3.7 Realtime Agent, push-to-talk settings from decision 0002. The connection is open during a listening session. The text is returned as soon as the final turn arrives after sending (~0.4 s) | `src/auren/ears.py` |
| Vocabulary | 100 terms: user words, core names (herdr, Codex, Claude, Omarchy…), detected bookmark names, web apps, recent projects, apps | `ears.vocabulary()`, `src/auren/data/vocab.txt` |
| Your own words | `auren vocab add <word>` / `remove <word>` / `list` (also the bar panel's Vocabulary page) keep them in `~/.config/auren/vocab.txt`, ahead of the built-in list. A word the built-in list or yours already has is refused (case and spacing ignored), and so is one past the limit: 100 less the number of built-in words (`vocab.capacity()`, so it follows the built-in list), shown in the panel as "N of M". The daemon is told to `reload`, so a new word is used from the next press, with no restart | `src/auren/vocab.py`, `Daemon._reload()` |
| Brain | `Brain`: Claude Haiku through Claude Code kept warm; Codex backup on a usage limit. One request at a time; later ones wait. Only the brain the mode uses runs: in `codex` mode no main Claude brain process is started; the full-access send judge may still start Claude separately, and switching modes starts or stops it between answers | `src/auren/brain/`, `Brain.warm()` |
| Models | `brain.claude_model` (Claude Code's `--model`, default `haiku`), `brain.codex_model` (default `gpt-6-luna`) and `brain.codex_effort` (default `low`) in `config.toml`. A new Claude model restarts its process (fresh conversation); Codex's apply from the next request. `auren chat --model` overrides Claude's for that chat | `Brain.set_claude()`, `Brain.set_codex()` |
| Voice | Gradium's Phonon 31m through `ptts`, on the CPU: Everly, speed 1.0 (decision 0001). Sentence by sentence, each streamed into `pw-cat` in chunks as it is decoded, so the first words play ~0.1 s after synthesis starts | `src/auren/voice.py` |
| Interrupting | Pressing Super+A while Auren is speaking stops the voice and starts listening. While it thinks or works, Super+A (or Super+Shift+A) stops it instead, keeping the conversation ([safety.md](safety.md#stopping)) | `Daemon.command()` |
| Hold to talk | An option next to the toggle, for a key of your own: `auren-ctl start` on its press and `auren-ctl stop` on its release (see below). While the key is down nothing sends by itself (no reminder, no auto-send), so a pause to think is fine; letting go sends. A tap shorter than 0.35 s is ignored, and the 2-minute cap still ends a listen whose release never arrived. Pressed while Auren works, it starts a listen that queues behind the answer (the toggle key stops the answer instead) | `Daemon.press(hold=True)`, `Listening.hold` |
| When something fails | The user is told what happened and what to do next; the raw error goes to the log. A microphone or speech connection that fails ends the listen at once, and a transcript that lost its end is not sent. A brain error is said in plain words, with a note if something had already been done. A brain or voice that fails to start shows as an error, and a reply that can't be played is shown as text | `ears.why_failed()`, `Listening.cut_short`, `brain.explain()`, `Daemon.say()` |
| Spoken progress | While a request takes longer than 2 s, Auren says what it is doing ("Opening WhatsApp.", "Messaging Sam."), at most every 6 s and 3 times per request, never the same line twice in a row. The lines are built from the tool calls (the phrases the bubble already shows), never written by the model, so they can say what is being done but not that it worked; the reply says that. Quick reads (page reads, system state, looking at the screen), key presses and a "yes" are not said. What isn't said yet when the reply is ready is dropped, and the reply waits for a line that is playing. Not said while you are talking, after a stop, for the phone (it reads text), or with the voice off. The bar panel's Voice page has a Spoken progress switch; `auren-ctl progress on\|off` and `voice.progress` in `config.toml` are the same setting. The lines are in `history.jsonl` as `progress` | `progress.Progress`, `live.spoken_step()`, `Daemon._progress()` |
| Voice choice | `auren-ctl voice-name Hugh [sample]` (any case; also the bar panel and a phone's `voice.set`, the same setting): Everly (the default), Juniper, Hugh or Trevor, the list in `voice.VOICES`. Saved in `~/.config/auren/config.toml`, says the sample (or "Hi, this is Hugh.") when idle. Picking a mascot in the panel uses this to switch to its voice and say hello. A Supertonic name left in `config.toml` (`F2`, `M3`, …) becomes Everly once, with a log line | `Daemon.set_voice_name()`, `Voice.set_voice()` |
| Claude's effort | `auren-ctl effort low\|medium\|high\|xhigh\|max` (also the panel's Brain page). Claude Code's `--effort` is fixed when its process starts, so this restarts the brain (warm, ~1 s), which starts a fresh conversation; it waits for an answer in progress. Saved in `config.toml`, shown in `state.json` as `effort`. Low is decision 0003's default | `Brain.set_claude()`, `Daemon._set_claude()` |
| Codex's effort | `auren-ctl codex-effort minimal\|low\|medium\|high\|xhigh` (also the panel's Brain page while Codex answers). Codex starts a process per request, so it applies from the next one: nothing restarts. Saved in `config.toml` as `brain.codex_effort`, shown in `state.json` as `codexEffort`. Low is the default | `Brain.set_codex()` |
| Approval level | `auren-ctl safety ask\|task\|free\|never` (also the panel's Brain page, or `safety.level` in `config.toml`): how much it asks before risky actions, see [safety.md](safety.md#approval-levels). Takes effect at once and ends what an earlier yes covered; shown in `state.json` as `safety` | `Daemon.command()`, `Runtime.set_level()` |
| Answering | A plain yes or no right after it asked is read by the daemon itself and runs what was asked without the brain; anything more goes to the brain. `auren-ctl yes\|no` (and the bubble's buttons) answer whatever the bubble shows ([safety.md](safety.md#who-reads-the-answer)) | `Daemon.respond()`, `Daemon._answer()` |
| Exact commands | A few whole sentences are done by the daemon itself, without the brain: volume and brightness (up, down, by N, to N, max), mute and unmute, and pause, resume, play (these continue what is paused), and next, skip or previous with "song" or "track" (a bare "next" goes to the brain). Only the exact sentence counts, after dropping "hey Auren", "can you" and "please", with digits for an amount and no marks beyond , . ? ! %: "volume down and play jazz", "mute the call", "pause the video", "play music", "play some music" or "set the volume to -35%" go to the brain. Mute and unmute look at the state first and say so when it already is. If it can't be done the brain gets the request, with a note that the shortcut failed and may have changed something (so it checks before repeating it) unless the failure was that no player is open. "Dance", "dance again", "another dance" or "show me your moves" goes to the mascot, or says that it isn't on screen; said any other way, the brain has the `dance` tool. Text shared from the phone never takes it | `quick.match()`, `quick.is_dance()`, `Daemon._quick()` |
| Voice tuning | `auren-ctl tts speed 1.1 volume 0.8 pause 0.2` (any of them, in any order) or `tts reset`. Ranges: speed 0.8–1.25 (Phonon's `duration_delta`, 2 × (1 − speed); past these ends the pace barely changes), volume 0.1–1 (scales the samples, so it's relative to the system volume), pause 0–1 s of silence between sentences. Saved in `config.toml`, shown in `state.json` as `tts`; the panel's Voice page sets them | `voice.tuning()`, `Voice.tune()`, `Daemon._tts()` |
| Feedback | The mascot ([mascot.md](mascot.md)). Omarchy's OSD shows short statuses with an icon each. Each action (clicking, dragging, typing, opening an app...; not quick reads, screenshots, or what shows its own feedback such as volume) always shows there, even with the mascot's bubble up. The other statuses (listening, thinking, didn't catch that, stopped) show only when the mascot isn't on screen (not running, hidden, or its bubble off). Replies (with the voice off) and errors come as notifications, to read in full. Auren closes its own OSD note before a screenshot, so the brain doesn't see it | `src/auren/notice.py`, `live.notice_kind()` |
| State | `$XDG_RUNTIME_DIR/auren/state.json`: `{state: starting, idle, listening, thinking, working, speaking, error or off; detail (live transcript, activity phrase or the sentence being spoken); since; pid; brain; mode; voice, voiceName, voices, tts; autosend, autosendAfter; transcript, tool, mouse, remind, reply, awaiting + question + until}`, for the mascot and the bar plugin. `$XDG_RUNTIME_DIR/auren/level`: mic/voice loudness 0..1 | `src/auren/live.py` |
| Logs | `~/.local/state/auren/daemon.log` (a tool that fails is logged with its arguments, typed or sent text only as its length; an approved action that fails with its question; an unexpected error with its traceback); every exchange in `~/.local/state/auren/history.jsonl` (transcript, reply, tools, timings including how long each tool call took, which brain) | |

## Fresh conversation

The brain keeps one conversation going, and starts a fresh one by itself past ~80k tokens. Saying just
"start fresh", "new conversation", "forget everything" (also "forget all that", "clear your memory",
"reset the conversation") or running `auren-ctl forget` starts a fresh one now. It doesn't go to the
brain: the daemon matches the phrase (`daemon.FORGET`), restarts the Claude process (warm, ~1 s; not in codex mode) and
clears the Codex backup's recent exchanges. History, routines and settings stay. Tested: a word taught
before "start fresh" was unknown after it.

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
auren-ctl dance                     # the mascot dances (same as saying "dance")
auren-ctl tts speed 1.1 pause 0.2   # how the voice speaks; tts reset for the defaults
auren-ctl effort high               # Claude thinks harder (and slower); starts a fresh conversation
auren-ctl codex-effort medium       # the same for Codex, from its next answer
auren-ctl safety task               # ask once per task; ask | task | free
auren-ctl autosend on               # send when you stop talking; autosend after 3 sets the wait
auren-ctl yes                       # answer what it is asking (no: drop it)
```

## Hold to talk

Super+A toggles. For a key you would rather hold, bind its press to `auren-ctl start` and its release to
`auren-ctl stop`. Omarchy's `o.bind_hold` does both halves (and still sends the release when other keys were
pressed during the hold). Right Ctrl suits this: most keyboards have it and Omarchy leaves it unbound. In
`~/.config/hypr/bindings.lua`:

```lua
o.bind_hold("CTRL + Control_R", "Auren: talk (hold)", "~/.local/share/auren/bin/auren-ctl start",
            "Auren: send (release)", "~/.local/share/auren/bin/auren-ctl stop",
            { long_press = true, non_consuming = true, ignore_mods = true })
```

Listening starts once Right Ctrl has been held on its own for the key repeat delay (`input.repeat_delay`), and
another key pressed before then cancels it, so Right Ctrl shortcuts still work. Speak once the mascot shows it is
listening: a release within 0.35 s of that counts as a tap, and nothing is sent.

A key with no other job can do without the three options and start at once. For a Copilot key, unbind
Omarchy's menu from it (`hl.unbind("SUPER + SHIFT + code:201")`) and bind `SUPER + SHIFT + code:201`.

The other keys (Super+A, Super+Shift+A) keep working as before.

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

- Telling the user when a background job (a Codex agent in herdr) finishes.
- A wake word; dictation mode.
