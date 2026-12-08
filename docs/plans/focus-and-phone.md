# Focus Lock and the phone features

Ten features from the feature board (2026-12-07), built together because they share one Android
accessibility service, one phone link and one protocol. This file is the contract between the Android app
and the daemon. Change it here first when either side needs something different.

| # | Feature | What the user gets |
|---|---|---|
| 1 | Focus Lock | Chosen phone apps (and distracting desktop windows) locked for 25+ minutes, the reason on the lock screen, a grace bank as the only way in |
| 2 | Send anything | "Send this to my phone", "put my phone's clipboard on the PC", files, links, text, both ways |
| 3 | Phone mirror and hands | scrcpy window of the phone on the PC (click and type with the PC's mouse and keyboard); Auren drives the phone by voice through the accessibility service |
| 4 | Alerts when away | While the PC is idle or locked, what Auren would say (agent finished, reminder, approval needed, long command done) arrives as a phone notification |
| 5 | What did I miss, and reply | Auren reads the phone's recent notifications, grouped, and replies to a message by voice |
| 6 | Study session | A Focus Lock with a topic, a check-in at each break, a recap note at the end |
| 7 | Where did I leave off | A snapshot of the work context when a session ends or the PC idles; spoken back and reopened on request |
| 8 | Find my phone | The phone rings at full volume (even on silent) until stopped |
| 9 | Photo to notes | The phone's latest photo (a whiteboard, a page) to the PC, read by Auren into a Markdown note |
| 10 | Phone as approval key | A risky action Auren asks about while the user is away is approved on the phone with a fingerprint |

## Architecture

- **The PC is the authority.** It owns the focus clock and the grace bank (`$XDG_STATE_HOME/auren/focus.json`,
  i.e. `config.STATE_DIR`). The phone enforces what the last `focus.state` says and keeps enforcing it
  while offline: it computes time left from `endsAt` with the clock offset `now - phoneNow` taken when the
  message arrived.
- **One accessibility service** (`Hands.kt`, "Phone control") does three jobs: Auren's hands
  (`control` actions), Focus Lock enforcement (foreground app changes, the lock overlay as a
  `TYPE_ACCESSIBILITY_OVERLAY` window), and keeping the link to the PC alive in the background.
- **A notification listener** (new `NotificationListenerService`) reads, replies to and dismisses
  notifications, and sets Do Not Disturb (`requestInterruptionFilter`) during a session when asked.
- **scrcpy is the mirror window**, over adb (USB or wireless debugging). Auren's own hands stay on the
  accessibility service (it works over Tailscale, without adb).
- **Desktop gate**: during a session the daemon watches Hyprland's active window; a blocked window gets the
  Quickshell lock overlay (mascot shell).
- **Seams** (already in the tree): `phone_server.handles(*types)` registers a message handler;
  `phone_server.ON_CONNECT` hooks run when a phone connects; `Hub.call(op, args, timeout)` sends
  `phone.req` and awaits `phone.res`; `tools_focus.py` and `tools_phone.py` hold new tools (imported by
  `tools.py` before the memory tools); `prompt.FOCUS` is the focus rules' slot. `focus.py` and
  `phone_features.py` are imported at the end of `phone_server.py` so their handlers register.

## Focus Lock rules

- **Length**: minimum 25 minutes. Quick picks 25, 60, 90; custom in 5-minute steps up to 240.
- **Reason**: required text, at most 120 characters, shown on every lock screen.
- **Ending**: none early. No voice command, button or setting ends a session. `focus_stop` style requests
  are refused with a kind line. The one exception: **undo within 10 seconds of starting** (a mis-tap).
- **Extend**: allowed (`focus.extend`, +5 to +60 minutes). Never shorten.
- **Grace bank**, in seconds:
  - Each day starts with at least 15 minutes: at the first look after local midnight,
    `bank = max(bank, 900)`. Earned minutes above that carry over. (Assumption: Raja said "15 minutes by
    default"; this reads it as a daily floor so a bad day can't leave him with nothing tomorrow.)
  - A use is 1 to 5 whole minutes, at most what the bank holds (rounded down to whole minutes). Deducted up
    front; `graceUntil = now + minutes*60`, never past `endsAt`. One grace at a time.
  - During grace every locked app opens. When it ends, the lock returns at once (the overlay covers the app).
  - Ending grace early (`focus.grace.end`) refunds the unused whole minutes.
  - **Earning**: when a session completes, its focus seconds (length minus grace used) go into `earned`;
    each 1500 seconds in `earned` turns into 60 seconds of bank, and the remainder carries to the next
    session.
  - **Projection**: `projection(minutes) = floor((earned + minutes*60) / 1500)` grace minutes from finishing.
    Shown on the start sheet for the chosen length, and on the lock overlay for the rest of the session.
- **Tamper**: turning off Phone control (the phone's `control.ready {on:false}`, or the phone gone for more
  than 2 minutes with no reconnect, while a session is active and the phone was enforcing) marks the
  session `abandoned`. It still runs on the desktop to its end, but earns nothing. Reported calmly.
- **Never locked** (both sides enforce; the PC drops them from `apps`): the dialer and contacts, SMS,
  Google Maps, authenticators (`com.google.android.apps.authenticator2`, `com.azure.authenticator`,
  `com.authy.authy`), the phone's Settings, the launcher, system UI, the keyboard, Auren itself, and any
  app the phone reports as a banking/payments app in `apps.list` (`category: "finance"`, best effort). The
  lock overlay always has an **Emergency call** button (opens the dialer).
- **Tries**: each time a locked app is opened the phone sends `focus.attempt`; the overlay shows the count.
- **Default apps**: the last session's app list is remembered in `focus.json` and offered next time.

`focus.json`: `{bank, earned, day, apps:[pkg], desktop:[pattern], session: {...}|null, history:[last 50
finished sessions]}`. A session: `{id, kind: "focus"|"study", reason, topic, startedAt, endsAt, apps,
desktop, graceUntil, graceUsed, tries, status: "active"|"done"|"abandoned"}`. Times are epoch seconds.
The daemon re-arms an active session after a restart.

## Protocol (WebSocket `/v1/ws`, JSON text messages)

Existing messages are unchanged. Everything below is new. `id` is a short request id, unique per phone.
Requests from the phone are answered with the usual `{type:"ack", id, status}` (`ok` or `error: <why>`).

### PC → phone

```jsonc
// After every change, to every phone, and to each phone as it connects (ON_CONNECT).
{"type": "focus.state",
 "active": true, "id": "f1a2", "kind": "focus", "reason": "Finish the DBMS assignment", "topic": "",
 "startedAt": 1765090000.0, "endsAt": 1765093600.0, "now": 1765090123.4,
 "apps": ["com.instagram.android", "com.google.android.youtube"],
 "graceUntil": 0, "undoUntil": 1765090010.0, "tries": 2, "status": "active",
 "bank": {"seconds": 900, "earned": 600, "perUse": 300, "earnEvery": 1500},
 "projection": 2,                      // grace minutes finishing this session earns
 "defaults": {"apps": ["..."], "minutes": [25, 60, 90]},
 "neverLock": ["com.android.dialer", "..."]}
// Inactive: same shape with "active": false and no session fields (bank, defaults and neverLock stay).

{"type": "phone.req", "id": "c0ffee", "op": "<op>", "args": {...}}   // answered by phone.res, below

{"type": "alert", "id": "a1", "kind": "agent|approval|reminder|command|info", "title": "...", "body": "...",
 "actions": [{"id": "approve", "label": "Approve", "biometric": true}, {"id": "deny", "label": "Deny"}],
 "ask": "<the question text, for approvals: bound like the existing answer request>", "ttl": 600}
{"type": "alert.clear", "id": "a1"}     // the PC answered it another way, or it expired
```

### Phone → PC

```jsonc
{"type": "focus.start", "id": "...", "minutes": 60, "reason": "...", "apps": ["pkg", ...], "kind": "focus", "topic": ""}
{"type": "focus.undo", "id": "..."}                         // only before undoUntil
{"type": "focus.extend", "id": "...", "minutes": 15}
{"type": "focus.grace", "id": "...", "minutes": 3}         // 1..5
{"type": "focus.grace.end", "id": "..."}                    // refund the unused whole minutes
{"type": "focus.attempt", "id": "...", "pkg": "com.instagram.android"}   // no ack needed
{"type": "phone.res", "id": "<the phone.req id>", "ok": true, ...result}  // or {"ok": false, "error": "..."}
{"type": "alert.action", "id": "<alert id>", "action": "approve", "biometric": true}
{"type": "phone.event", "event": "ring.stopped" | "notification", ...}   // optional pushes, no ack
```

The PC rejects `focus.start` under 25 minutes, without a reason, or while a session is active.

### `phone.req` ops (PC asks, phone answers `phone.res`)

| op | args | result fields (on `ok: true`) |
|---|---|---|
| `apps.list` | `{}` | `apps: [{pkg, name, category}]` launchable apps, `category` from `ApplicationInfo.category` (`"finance"` when the app says so, else its name or `""`) |
| `notifications.list` | `{sinceMinutes: 240, limit: 50}` | `items: [{key, pkg, app, title, text, when, canReply, conversation}]` newest first, ongoing/system ones left out |
| `notifications.reply` | `{key, text}` | `{}`; `error: "can't reply to this one"` when it has no RemoteInput |
| `notifications.dismiss` | `{keys: [...]}` or `{all: true}` | `dismissed: n` |
| `ring` | `{seconds: 60}` | `{}`; rings on the alarm stream at full volume, vibrates, flashes the torch, with a Stop notification; stops on Stop, unlock, or after `seconds` |
| `ring.stop` | `{}` | `{}` |
| `status` | `{}` | `battery, charging, wifi, dnd, screenOn, controlOn, listenerOn, version` |
| `clipboard.set` | `{text}` | `{}` |
| `clipboard.get` | `{}` | `text`; may briefly open a transparent activity (Android only lets the focused app read it) |
| `photos.latest` | `{count: 1, maxSide: 1600}` | `photos: [{name, takenAt, mime: "image/jpeg", data: <base64>}]`, downscaled, newest first |
| `dnd.set` | `{on: true}` | `{}` (needs notification access) |

Unknown ops answer `{ok: false, error: "unknown op <op>"}`. Each op that needs a permission the app lacks
answers `{ok: false, error: "<plain words: what to turn on, where>"}`.

## The daemon's side

- `focus.py`: the engine (bank math, sessions, persistence, timers, tamper, desktop gate via Hyprland
  `activewindow` events), its `@handles` for the focus messages, `ON_CONNECT` sending `focus.state`. It
  adds `focus` (the same object as `focus.state` minus `type`) to state.json for the shell.
- `tools_focus.py`: `focus_start(minutes, reason, apps)`, `focus_status()`, `focus_grace(minutes)` (for the
  desktop), `focus_extend(minutes)`, study tools, `where_did_i_leave_off()` and reopening. No tool ends a
  session.
- `phone_features.py` + `tools_phone.py`: notifications (`phone_notifications`, `phone_reply`), `find_phone`,
  clipboard both ways, `phone_photo_to_notes`, `phone_mirror(on)` (scrcpy), alerts while away, the approval
  key.
- Desktop lock overlay: Quickshell, in the mascot shell, reading `focus` from state.json; grace and undo
  through `auren-ctl`.
- Copy: `docs/plans/focus-copy.md` (written with Gemini) is the voice for every user-facing line.

## Where things are checked

- Python: `uv run --offline pytest -q --deselect tests/test_update.py`, `uv run --offline ruff check src tests`.
- Android: `ANDROID_HOME=~/Android/Sdk ./gradlew --offline :app:compileDebugKotlin :app:testDebugUnitTest
  :app:assembleDebug` in `android/`.
- Real phone: only after Raja connects it (accessibility, notification access, restricted settings,
  wireless debugging for scrcpy).
