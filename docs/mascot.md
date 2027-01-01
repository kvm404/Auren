# Mascot

A small character floats over the desktop and shows what Auren is doing: **Auren** (a hover-bot, the
default), **Veyra** (a fox spirit) or **Neri** (a jellyfish spirit). Pick one on the bar panel's
Mascot page, or set `mascot` in `~/.config/auren/mascot.json`; it switches live.

| | |
|---|---|
| Code | `mascot/shell.qml` (windows, input, bubble), `mascot/mascots/<name>/` (the characters), `mascot/mascots/common/` (what they share) |
| Runs as | `auren-mascot.service`, a systemd user service: `qs -n -p ~/.local/share/auren/mascot` |
| Reads | `$XDG_RUNTIME_DIR/auren/state.json` (state, live transcript, activity, caption, yes/no question), `$XDG_RUNTIME_DIR/auren/level` (mic or voice loudness and the voice's mouth shape, 20-25/s) |
| Remembers | `~/.local/state/auren/mascot.json` (monitor, position, size, visibility) |
| Preferences | `~/.config/auren/mascot.json` (optional): `mascot` auren (or veyra, neri), `idleOpacity` 0.45, `fadeAfter` 12 s, `sleepAfter` 240 s, `bubble` true, `sleepAnimation` true, `matchVoice` true (read by the bar panel), `neriVoice` off (or mochi, bubble, pip), `neriVolume` 0.6 |

## The characters

![Auren, Veyra and Neri in each mood](images/mascots.png)

| | Auren | Veyra | Neri |
|---|---|---|---|
| Is | a cobalt hover-bot: dark glass visor with gold LED eyes, antenna, floating hands, thruster glow | a lavender fox spirit: big ears, glossy eyes with lashes, a gold star on her forehead, a fluffy tail | a deep-sea jellyfish: a glass bell with a gold light inside, a small face under it, five gold-tipped tentacles, two of them her hands |
| Listening | radio rings from the antenna, a hand cupped at his ear | ears perk and twitch with your voice, the star glows, rings | lifts the bell off one ear, cups a hand there and nods along; sound waves arrive |
| Thinking | hand on his chin, two sparks orbit the antenna | looks up, tail curls, sparkles twinkle | arms folded, taps her chin, looks up; lights circle her |
| Working | types on a hologram keyboard; eyes narrow to a scan | paws tapping, tail wagging fast | types line after line on a keyboard of light: keys give and glow, the odd typo gets taken back, Enter gets a big swing |
| Using the mouse | holds the pointer in his right hand | a clicking cursor by her side | drags a pointer around and clicks |
| Speaking | lip sync: the mouth is a little equalizer whose bars take each sound's shape | lip sync, little hops | lip sync: her mouth drops open for "ah", spreads for "ee", rounds for "oo" and shuts for "mm"; a new hand gesture on each loud beat, or about every second |
| Yes/no | head tilt, scratching his head, "?" | head tilt, one ear folded, "?" | weighs two lights in her hands, "?" |
| Error | red visor, X eyes, sparks | ears flat, X eyes | the bell low, wringing her hands, a peek up |
| Asleep | sinks to the ground, thruster off, dim eyes | ears droop, eyes ‿ ‿, tail wrapped down | settled under her bell, tentacles curled, eyes shut |
| Dragged | moves with the pointer | moves with the pointer | the jelly stretches from where you hold her, by the bell or by a tentacle, and the rest streams behind; let go and she wobbles back |
| Voice (if "voice follows mascot") | Trevor | Juniper | Everly |
| Colour (bar icon, panel accents) | gold `#F5B83D` (body cobalt) | lavender `#A08BF7` | periwinkle `#8C86E8` |

## What it shows

Every character shows every state (their poses are in the table above); the bubble is the same.

| Auren is | Mascot | Bubble |
|---|---|---|
| starting | wakes up | "Waking up…" |
| idle | hovers, blinks, glances around; its eyes follow the pointer while it moves (until it fades); fades after 12 s; falls asleep (z's) after 4 min | — |
| listening | rings that grow with your voice | the live transcript; after 3 s of quiet (auto-send off) "Press Super+A to send" under it |
| thinking | thinking pose | what you said |
| working | typing; holds a clicking pointer when it uses the mouse | what it's doing ("Opening WhatsApp", "Clicking Allow button") |
| speaking | moves with the voice's loudness; the mouth takes the shape of each sound | the sentence being spoken (captions) |
| waiting for a yes/no | head tilt, "?" | the question(s), a **Yes** and a **No** button (the only part of the bubble that takes clicks), and "Or Super+A, then say yes or no" |
| error | a quiet sorry: worried eyes, a small frown, drooping antenna or ears | what went wrong and what to do |
| off (daemon not running) | grey, asleep | on hover: "click to start" |

After a reply it smiles (^ ^).

## Using it

- **Drag** to move it anywhere; the place is remembered.
- **Throw** it on Linux by letting go during a fast swing. A slow release leaves it in place.
  The mascot flies across connected screens and bounces off outside edges. Grab it to stop it.
  In flight, the mascots stretch along the throw, look ahead and brace just before a wall.
  A graze gets a quick squint. On a direct hit they squash against the edge, glance back and
  wobble once. Auren squeezes his LEDs
  into `> <`, Veyra tucks her paws and Neri makes a tiny O. Bounces are silent.
  Two hard hits in one throw leave them briefly dizzy. A corner counts once.
  As the throw slows, Auren steadies his hover, Veyra dips and perks her ears, and Neri curls her tentacles.
- **Click** it to talk (same as Super+A); click again to send. While Auren thinks, works or speaks, a click stops it (the bubble says "Press Super+A to stop"). When Auren is off, a click starts it.
- **Right-click** for a poke (it hops).
- **Neri can make little sounds** (Linux only for now): when you pick her up, carry her, put her down or poke her,
  now and then while she works, and when she is done, has a question or something went wrong. They are off until you
  choose one of her three voices, Mochi, Bubble or Pip, on the panel's Mascot page, which also sets the loudness.
  She is silent while Auren listens or talks, and a request from your phone makes no sound at the desk.
- **Scroll** over it to resize.
- **"Dance"** (or "show me your moves", `auren-ctl dance`, or Dance on the panel's Mascot page): it dances for
  twenty seconds, across the screen and back to its place. Neri has a routine of her own: a groove, arms
  overhead, disco, a turn over the top, a great jump and a wink; Auren and Veyra hop and sway along. A click,
  picking it up, or anything you ask Auren ends it. On the Mac it dances on the spot.
- **Hover**: it wakes up, looks at the pointer, and shows the hint. Anywhere else on screen, its eyes
  follow the pointer while it moves (when idle or speaking).

![Auren, Veyra and Neri in flight, on impact, on the rebound, grazing a wall and after two hard hits](images/mascot-bounces.png)

Remote control (for the bar plugin):

```bash
qs -p ~/.local/share/auren/mascot ipc call -- mascot toggle   # show, hide, poke, dance, reset, state, size 1.2, cry hello
systemctl --user restart auren-mascot
```

## How it's built

- **Quickshell** (QML), the same toolkit as the Omarchy shell, run as its own small instance so a
  mascot bug can't affect the bar. It's a layer-shell surface on the overlay layer: on every
  workspace, never takes keyboard focus, not in the window list.
- **Input mask** = the body's mouse area outside a held gesture, so clicks around it reach the windows below. The bubble is a
  second layer surface that normally passes clicks through, with an input region for Yes/No buttons while a confirmation is open.
- **Dragging:** hold the left button to move the mascot between connected monitors. The overlay
  where the drag started keeps the pointer grab until release, and the same character moves to the
  overlay under the pointer. The original grab offset stays fixed when crossing a monitor edge.
  Outside a gesture, only the mascot’s hitbox accepts input. The speech bubble follows the
  mascot to its destination monitor.
- On release, Auren keeps the mascot within the destination monitor and saves its output name and
  local position together. On startup it restores that monitor if connected, or uses an available
  monitor. Older saved positions still work. Resizing, switching characters or changing the
  display layout ends an active drag and keeps the mascot accessible without triggering talk.
- **Throwing:** `MascotDragArea.qml` measures how fast the pointer moved in the last 90 ms before the release, and
  `MascotFlight.qml` moves the mascot from there until it rests. Both share `motion.js`; the flight works in the
  layout of all screens together and needs no compositor. The place is saved once the mascot is still.
- **Animation:** every pose is oscillators driven by one clock × mood weights that fade in and out,
  so moods blend instead of jumping. The clock runs every frame only while Auren is doing something.
  Idle breathing is stepped at 10 fps, and the clock stops once the mascot has faded. All of this is in
  `mascots/common/MascotBase.qml`; each character only adds its pose and drawing.
- **Neri** is a puppet of painted parts (`mascots/neri/art/`) instead of drawn shapes. Small vertex shaders
  bend the bell and the tentacles, a fragment shader draws her face, and springs carry each part to its pose,
  so everything has weight. The shaders are kept compiled (`.qsb`), so nothing extra is needed to run her;
  after changing one, run `mascots/neri/build-shaders.sh` (needs `qt6-shadertools`). Qt's software renderer
  doesn't draw shaders: she is invisible with `QT_QUICK_BACKEND=software` or `QT_QPA_PLATFORM=offscreen`.
- **Fading** draws the mascot as one picture (`layer.enabled` while its opacity is below 1). Without it,
  Qt fades each part on its own and overlapping parts (Veyra's ears and tail, Auren's hands) show
  through the body.
- **Captions and bounce:** the voice keeps a timeline of when each sentence's audio actually plays and
  its loudness and mouth shapes; a small thread reports the ones being heard (`src/auren/voice.py`). The mouth
  shape comes from where the sound's energy sits (`mouth()` in `src/auren/live.py`), so it needs no model.
  The mic level comes from the audio chunks the ears already read (`src/auren/ears.py`).
- **Following the pointer:** the surface is click-through outside the body, so Qt never sees the
  pointer there. While the eyes would follow it (idle or speaking, neither faded nor asleep), `shell.qml` asks Hyprland's socket for `j/cursorpos` 20 times a second: no
  process is spawned, and it measured within noise of the idle animation alone. The eyes follow while
  the pointer moves and go back to glancing 4 s after it stops. It hangs up as soon as the answer is
  in, because Quickshell logs a warning each time Hyprland closes the socket; a request with no answer
  in a second is dropped, and after a socket error it asks every 2 s instead.
  On macOS, `mac.qml` asks its PySide6 host instead (`auren.cursor()`, Qt's `QCursor.pos()`, which
  needs no permission), under the same rules.
- **Activity phrases:** `src/auren/live.py` turns tool calls into short phrases.
- While the mascot is on screen with its bubble on, its bubble is the only place for listening, thinking, stopped, replies and errors. Otherwise the daemon shows the same news itself (`src/auren/notice.py`): short statuses on Omarchy's OSD, each with its own icon, and replies and errors as notifications. What Auren does (clicks, drags, typing, opening an app...) also shows on the OSD while the bubble is up.
- Bubble colours follow the current Omarchy theme (`~/.local/state/omarchy/current/theme/colors.toml`).
- **Neri's sounds** follow her movements. A hop or an upcoming keystroke gives `mascots/common/Cries.qml` time
  to aim the first accent at the move. A swing needs a change of direction. When you let go, her bell compresses
  on the first note. The timers only limit how often she makes a sound.
  `shell.qml` starts her mouth, bell and light when `pw-play --verbose` reports streaming. Output devices can add
  more delay. Listening, speech and switching the voice off cancel both playback and any pending cry.
  Each voice has the same 14 clips in `mascots/neri/voices/<voice>/`. After editing a FLAC, run
  `python mascot/mascots/neri/measure-cries.py` with Python 3.12 or later and ffmpeg. It writes the first
  accent and 20 ms loudness and pitch samples to `voices/Contours.js`.
- Long bubble text keeps the newest lines visible within a five-line limit. Control hints stay pinned
  below the text. Appended lines slide up; replacement messages appear immediately.

## Measured (2026-10-10)

- **CPU:** ~6% of a core with 60 fps idle breathing in the first version, so the clock was changed:
  ~1% while awake and idle, ~0.6% once faded. The user wanted the smooth sleeping animation back, so
  `sleepAnimation` (default on) keeps the smooth clock and drifting z's while faded or asleep: ~6% of a
  core. Set it to false in `~/.config/auren/mascot.json` for the cheap mode; the bar plugin will toggle it.
- **Memory:** ~104 MB private. A bare Quickshell window is already ~78 MB, so the mascot itself is
  ~25 MB. Moving it into the Omarchy shell process as a plugin would save the ~78 MB; that's
  worth doing with the bar plugin if memory gets tight.

- **Neri** (2026-12-22, 60 Hz, `sleepAnimation` on, both measured on the same PC): ~13% of a core idle or
  faded and ~15% typing, where Auren takes ~10% and ~10%; ~14 MB more memory than Auren idle and ~20 MB
  more typing.

## Gotchas

- The former drag implementation changed the layer surface between mascot-sized and screen-sized
  and guessed each event's origin. On empty workspaces it could lose the grab; during reconfiguration
  the character could briefly appear at the screen origin. The fixed surface removes both transitions.
  Dragging no longer depends on a layer-animation rule. The existing optional rule can stay if you
  prefer instant mascot appearance:
  `hl.layer_rule({ match = { namespace = "^auren-mascot" }, no_anim = true, animation = "none" })`.

- Cursor warps (`hyprctl dispatch hl.dsp.cursor.move`) during a button press don't produce motion
  events for clients. To test dragging, use relative motion from a virtual mouse (`REL_X`/`REL_Y`).
- Quickshell hot-reloads on save. Restart the mascot service when switching to this fixed-surface
  implementation, so the previous surface is recreated.

## Testing dragging

The Qt interaction tests exercise the production `MascotDragArea` without a running desktop or
daemon. They cover click jitter, fast movement, reversing at edges, fractional coordinates,
cancellation, hiding/disabling, right-clicks, mixed buttons and repeated drags; `tst_throw.qml` covers throws, bounces and several monitors. `tst_impact.qml` steps through impacts and expressions without pointer input.
CI runs them separately from the Python suite:

```bash
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software /usr/lib/qt6/bin/qmltestrunner -input tests/mascot
```

For compositor checks, use an isolated copy of `mascot/` with temporary XDG config/state folders,
stub the talk action, and send real relative motion from a virtual mouse. Wait until Qt has received
the button press before sending motion; the input stack can delay a synthetic press. Check dragging
on an empty workspace, over a test app and outside its bounds, with every mascot and sizes 0.6, 1 and
2.2. Check that background clicks pass through before and after dragging, hiding/resize cancels a grab,
and a restart restores the dropped position. Restore the workspace and cursor when finished.

## Making a mascot

A mascot is a folder under `mascot/mascots/<name>/` with `<Name>.qml`, whose root is a `MascotBase`
(`mascots/common/`). The base holds the contract with `shell.qml` and the bar panel:
- **in:** u, mood, level, jaw, lips, drowsy, asleep, sleepAnimation, mouse, awaiting, hovered, watching, pointerX/Y, off;
  and, for one that reacts to being pulled around, dragging, placeX/Y (where it is on screen) and grabX/Y
  (where it is held), all in units. On Linux, `flying` includes the spring back to rest.
  `flung` covers only the throw, `speedX/Y` are pixels per second and `brace` rises from 0 to 1
  in the last 60 ms before a blocked edge. Other hosts can leave these inputs at their defaults.
- **out:** implicitWidth/Height, padX/padTop (where its stage starts), hitbox (an Item on the stage, the
  input mask), bubbleAnchorY, accent, reach (how far it draws past its own size when pulled: on macOS its
  window leaves that room);
- **functions:** `poke()`, `cheer()`, `bump(hitX, hitY)` (signed incoming speeds on reflected axes),
  `finishThrow()` (when a throw slows into the spring), `resetImpact()` (grab, release or forced landing), `dance()`/`stopDance()`.
  While `dancing`, `shell.qml` puts it where
  `dancePlace()` says. By default it hops on the beat (add `danceLean` to its lean); for moves of its own set
  `ownDance` and draw from `beat` (40 of them) and `dw`, how much of the dance there is (0..1);
- **for drawing:** the clock `t`, `osc(hz, phase)`, `pulse()`, `mix()`, mood weights (`wListen`, `wSway`,
  `wWork`, `wSpeak`, `wAsk`, `wSleep`, `wError`…), `lv` (smoothed loudness), `hopA`/`squashA`,
  `sway` (how far it leans in flight), `happy`, `blink`, `lookX/Y`, `eyeShape`, `breath`.
  Use `followX/Y` for loose parts and `landing` for the finish. Each axis recovers separately in 280 ms.
  Squash stops at 25%. A hard hit needs at least 900 px/s perpendicular to either wall.
  Shared pieces: `Zzz`, `Pointer`, `Sparkle`.

Then add it to:
- `kind` and the components in `shell.qml` (Omarchy) and `mac.qml` (macOS), and `kinds` in `gallery.qml`;
- the pickers: `mascots` in the bar panel (`omarchy-plugin/Panel.qml`) and in `mac-window.qml` (with its face,
  hero and card), and `MASCOTS` in `src/auren/mac/settings_window.py` (its voice and hello, and the menu bar's list);
- pixels in `omarchy-plugin/MiniMascot.qml`.

`tests/test_mascots.py` fails if one of these is missing or they disagree on a voice.

To see every mascot in every mood:

```bash
qs -p mascot/gallery.qml                                    # on screen; right-click one to poke it
GALLERY_OUT=/tmp/g.png qs -p mascot/gallery.qml             # save a PNG and quit
GALLERY_U=10 GALLERY_ONLY=idle,speaking GALLERY_BG=#efece4 GALLERY_OUT=/tmp/g.png qs -p mascot/gallery.qml
```

Quickshell only knows a folder's QML types when that folder is imported somewhere, so `shell.qml` and
`gallery.qml` import every mascot folder even though they load them by name.
