# Focus Lock, study sessions and "where did I leave off" (the PC's side)

The contract is [plans/focus-and-phone.md](plans/focus-and-phone.md) and the words are
[plans/focus-copy.md](plans/focus-copy.md). This page covers what the daemon and the mascot shell do. The
phone's side is in `android/`.

## The rules, briefly

- A session lasts 25 to 240 minutes, in 5-minute steps (quick picks are 25, 60 and 90), and needs a reason
  of at most 120 characters.
- **A session never ends early.** No tool, verb, button or setting stops one. The only way out is **Undo
  within 10 seconds** of starting, which refunds any grace spent and leaves no history. A session can be
  **extended** by 5 to 60 minutes but never shortened.
- **The grace bank** holds seconds.
  - The first tick (or change) after local midnight tops it up to at least 15 minutes, saved and sent to
    the phones like any change. Earned minutes above that carry over.
  - A grace is 1 to 5 whole minutes, never more than the bank holds. It is taken up front and only one runs
    at a time. It is deducted in full even when the session ends sooner.
  - Ending a grace early refunds its unused whole minutes.
  - Finishing a session adds its focus time (its length minus the grace used) to `earned`. Every 25 minutes
    of `earned` becomes 1 grace minute, and the remainder carries over.
- **Tamper.** The session becomes `abandoned` when Phone control is turned off, or when a phone that was
  enforcing the lock is gone for over 2 minutes. That only applies to a session that locks phone apps and
  has seen a phone with control. An abandoned session still runs to its end on the desktop but earns
  nothing.
  - Turned off means a phone's `control.ready {on: false}` after it had reported `on: true` (keyed by
    device id). It abandons the session at once, whatever other phones report. `phone_server.ON_CONTROL`
    carries it to `focus.py`.
  - If that abandonment can't be saved, it stays pending and is retried on every tick and before the
    session's end is credited. Turning control back on doesn't clear it: it is settled then too. A pending
    one isn't saved across a daemon restart.
  - The 2 minutes run from the moment the last connection of a phone with control closes
    (`phone_server.ON_DISCONNECT`), not from the next tick. They are settled on the tick and before a
    session's end is credited, so a phone that left over 2 minutes before the end abandons it even when the
    end comes first.
  - The 2-minute clock restarts when the daemon starts, so time with the daemon down doesn't count.
  - A session that ended while the daemon was down is credited quietly at the next start.
- **Time first.** Every request (grace, ending grace, extend, undo, start) first settles what the clock has
  already decided: a grace that ran out is closed and counted, and a session past its end is finished. An
  extend that arrives after the end can't revive it.
- **Session ids.** The phone's `focus.undo`, `focus.grace`, `focus.grace.end` and `focus.extend` must carry
  `session`, the `focus.state` id they were made for. Another id is refused with `that session has ended`,
  and a request without one with `the request doesn't say which session it's for`. The `auren-ctl` verbs
  and the brain's tools may leave it out.
- **Starting from a phone** needs Phone control on for that connection. Otherwise `focus.start` is refused
  with `Phone control is off on this phone: turn it on to start Focus Lock`.
- **Never locked:** the dialer, contacts, SMS, Maps, authenticators, Settings, the launcher, system UI, the
  keyboard, Auren, and any app the phone lists as `finance`. On the desktop, terminals, editors, Auren and
  the browser itself are never locked. Only matching windows are.

## Files

| Path | What |
|---|---|
| `src/auren/focus.py` | The engine: bank math, sessions, persistence, timers, tamper, the desktop gate, the spoken lines, the phone's `focus.*` handlers and `ON_CONNECT` |
| `src/auren/tools_focus.py` | The brain's tools (below) |
| `src/auren/leftoff.py` | Where-I-left-off snapshots, the summary and reopening |
| `src/auren/brain/prompt.py` | `FOCUS`: the brain's focus rules |
| `mascot/FocusOverlay.qml` | The desktop lock overlay and the undo toast; `shell.qml` instantiates it |
| `$XDG_STATE_HOME/auren/focus.json` | `{bank, earned, day, apps, desktop, session, history}` (the last 50 finished sessions) |
| `$XDG_STATE_HOME/auren/focus.json.bad-<time>` | A copy of a `focus.json` that couldn't be read (below) |
| `$XDG_STATE_HOME/auren/study.jsonl` | Study log: finished study sessions and saved recaps |
| `$XDG_STATE_HOME/auren/leftoff.jsonl` | The last 20 where-I-left-off snapshots |
| `~/Documents/Auren Notes/Study/<topic>.md` | Study recaps, appended and dated |

The daemon creates the engine in `serve()`, closes it on shutdown, and puts `focus` in `state.json`. That
is `Engine.view(pc=True)`: the `focus.state` message without `type`, plus `desktop` (the window patterns)
and `blocked` (the window the gate is covering, or null). An active session is re-armed after a restart.

**Saving.** Every change is saved to `focus.json` before it is kept in memory or sent. A change that can't
be saved is undone and the request gets an error.

**A bad `focus.json`.** Only a missing file is a first run. A file that can't be read or parsed, or that holds
a value of the wrong kind, is never reset. Numbers count as wrong unless they are finite and between 0 and
10^11 (so `1e400`, `NaN` or a negative bank are bad):

- Its bytes are copied to `focus.json.bad-<time>`, and the original is left as it is.
- The engine refuses every change and sends no `focus.state`, so no phone is told that nothing is running.
  `state.json` gets `focus: {error}` and the overlay shows nothing.
- It reads the file again every 30 s. Once the file is fixed (or moved away, for a fresh start), that state
  is used and sent.

## Tools

| Tool | What |
|---|---|
| `focus_start(minutes, reason, apps?, desktop?)` | Resolves spoken app names through the phone's `apps.list`. Without a phone it locks the remembered list and says so. With no apps given it uses the remembered list. |
| `focus_status()` | State, time left, bank, projection and tries. `say` answers "how much grace do I have". |
| `focus_grace(minutes)` | 1 to 5 minutes. This is also the answer to "stop the session". As with every focus tool, a call the daemon's loop hasn't started within 10 s is dropped and reported as changing nothing. One that has started is waited for, and if it is still running it is reported as still in progress, never as failed. |
| `focus_extend(minutes)` | 5 to 60 minutes. |
| `study_start(topic, minutes=50, apps?)` | A Focus Lock with check-ins and a recap question at the end. |
| `study_save_recap(topic, text)` | Appends to the topic's note and the study log. |
| `study_stats(days=7)` | Sessions, minutes and recaps by topic. |
| `where_did_i_leave_off()` | The latest useful snapshot and a drafted line. |
| `reopen_where_i_left_off()` | Launches the snapshot's apps that aren't open, each on its old workspace. Nothing is closed. |

## auren-ctl verbs

```
auren-ctl focus-start MIN REASON     # start (the phone and the brain are the usual ways)
auren-ctl focus-undo [ID]            # only within 10 s of starting
auren-ctl focus-grace N [ID]         # 1..5 minutes
auren-ctl focus-not-now              # the overlay's Not now: back to the last window that wasn't blocked
```

There is no stop verb. `ID` is the session's id. The overlay always passes it, so a tap that lands after
its session ended is refused with `that session has ended`.

## The desktop gate and overlay

- The engine follows Hyprland's `socket2` events (the active window and its title) and checks the active
  window against the session's patterns.
  - A plain pattern is a whole word, matched case-insensitively against the title (and the class, for
    non-browsers).
  - A `/regex/` pattern is matched against the title, and its first group is the label.
  - The defaults are YouTube, Instagram, Reddit, X/Twitter, Netflix and Prime Video.
- The gate looks as soon as it starts (a session starting, or the daemon starting with one running), so a
  blocked window that is already active is covered at once.
- A match during a session sets `blocked` with the window's monitor and its place on it, and counts a new
  try for each new window. `blocked` reaches `state.json` (and so the overlay) whether or not the try count
  can be saved, and a window that only moved or resized updates it too. The mascot shell then covers that window with `FocusOverlay.qml`, using copy
  section 5.
  - During grace the match is kept but hidden, and a window opened then isn't a try. When grace ends, the
    overlay is back over it at once, without waiting for a window event.
  - The overlay shows the window's name, the time left and the reason, the grace bank, and a grace stepper
    from 1 to the smaller of 5 and the bank (`auren-ctl focus-grace N`).
  - **Not now** (or Escape) lets go of the keyboard, then 80 ms later runs `auren-ctl focus-not-now`, so
    Hyprland can move focus. If the same window is still the blocked one 1.5 s later, the keyboard is held
    again. A different window blocked in the meantime is held at once.
  - It also shows the try count and the projection.
  - With no whole grace minute left, the overlay says when the window unlocks instead of showing the
    stepper.
- For the first 10 seconds, a toast at the top offers **Undo** (`auren-ctl focus-undo ID`).
- While the lock covers a window, the overlay holds the keyboard exclusively, so no shortcut reaches the
  window under it. Hyprland's own binds still work. It lets go as soon as the lock goes: another window
  becomes active, grace starts, or the session ends.
- Blindfold doesn't lift the lock or hide the toast: Focus Lock doesn't depend on whether Auren is
  visible. Nothing shows while the daemon is down, because nothing could lift the lock then.

**Limits.**

- The gate looks only at the *active* window. A blocked window that stays visible tiled beside the active
  one isn't covered.
- A plain word can match a page that only mentions it, such as a search for "youtube". Use a `/regex/`
  pattern to be precise.

## Speech

- Session lines (started, the 25-minute study check-ins, finished, abandoned) go through the daemon's
  `say()`. They respect the quiet rules and Blindfold, retry while Auren is busy, and drop once they go
  stale.
- They are not written to the history, because memory is frozen for this build.
- A finished study session ends with the recap question. The brain saves the answer with
  `study_save_recap`.

## Where I left off

- A snapshot is taken when a session ends, once each time the user steps away (including when the daemon
  starts with the user already away), and when the daemon stops.
  - Stepping away means the desktop going idle (`omarchy-shell idle status`) or the screen locking without
    going idle first. Both are polled every 30 s.
- It holds the open windows and the focused one, herdr's agents (when herdr is set up), the last three
  exchanges of each device from `history.jsonl` (each tagged with its `device`; the desk is `""`), and the
  session.
- An exchange that holds or speaks of a secret is left out whole. That is the phone history's filter:
  `phone_server._secretive`, the saved secrets' values, `memory_secret` and Blindfold turns.
- Reading applies `leftoff.shown`. The asker (a phone by its device id, the desk otherwise) sees only their
  own exchanges, each checked against the secret filter again. Exchanges saved before devices were kept are
  left out.
- Snapshots are saved one at a time and kept in the order they were taken.
- The summary follows copy section 8. It names a next step only when a herdr agent is blocked or done.
- **Limit:** the daemon-stop snapshot needs a clean shutdown. The daemon has no `SIGTERM` handler, so a
  `systemctl stop` ends it without one.

## Checks

- `uv run --offline pytest -q tests/test_focus.py tests/test_focus_tools.py tests/test_leftoff.py
  tests/test_focus_overlay.py`
- `test_focus_overlay.py` renders the production overlay card offscreen with `qmltestrunner`.
