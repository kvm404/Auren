import QtQuick
import QtQuick.Window
import "../common"

// Neri, a deep-sea jellyfish spirit: a glass bell with a gold light inside, a small face peeking out
// from under it, and five gold-tipped tentacles, two of which are her hands.
//
//   idle        swims in place: the bell pinches, she rises, she sinks; now and then a wave, a tug at
//               her bell, or a passing light to catch
//   listening   lifts the bell off one ear and cups a hand there; sound arrives, she nods along
//   thinking    arms folded, taps her chin, looks up, lights circle her; sometimes "a-ha"
//   working     types on a light keyboard, line after line: the odd slip, a pause to think, a rush to the
//               end, a big Enter; or drags the mouse pointer and clicks
//   speaking    talks with her hands: a new gesture on every loud beat, or every second or so
//   yes/no      weighs the two in her hands
//   error       a quiet sorry: the bell low, wringing her hands, a peek up
//   happy       a jump with both hands in the air
//   dancing     twenty seconds of it, all over the screen (see the dance)
//   asleep      settled under her bell, z's
//   dragged     the jelly stretches from where you hold her, by the bell or by a tentacle; she holds on
//               to her bell, the rest streams behind; let go and she wobbles back
//
// She is a puppet. The painted parts are in art/; bell.vert and arm.vert bend them, face.frag draws
// the face. step() is the puppeteer: every frame it blends the moods into where each part should be,
// and springs carry the parts there, so everything has weight and trails behind. The stage is
// 16 x 19 units, x = 8 is her middle. Angles of a hand: 0 points down, 90 outwards, 180 up.
MascotBase {
  id: c

  readonly property color gold: off ? "#b8b4b0" : "#FFC861"

  reboundAt: 0.135
  rebound: 0.43
  dizzyHz: 0.65
  accent: "#8C86E8"
  padX: 4
  padTop: 4
  implicitWidth: (16 + 2 * padX) * u
  implicitHeight: (19 + padTop + 1) * u
  ownDance: true
  reach: 6   // pulled hard, her tentacles leave the box by 1-2 units and her sparks trail further
  hitbox: hit
  bubbleAnchorY: (mood === "thinking" || awaiting ? padTop - 3 : padTop - 0.6) * u
  extraLively: happy || antic !== "" || settle.running || dragging || (voiceBox !== null && voiceBox.busy)

  // Only the Linux host gives her a voice. Keep the ordinary face underneath, ready for speech.
  property Cries voiceBox: null
  readonly property bool singing: voiceBox !== null && voiceBox.track !== null
  readonly property real noteLevel: singing ? voiceBox.loud : 0
  readonly property real highNote: singing ? voiceBox.pitch : 0.5
  readonly property string song: singing ? voiceBox.clip : ""
  readonly property real stress: singing ? voiceBox.accent : 0
  readonly property real puff: noteLevel * (0.65 + 0.35 * highNote)
  readonly property real land: song === "drop" ? stress : 0
  readonly property real yawn: song === "sleepy" ? puff : 0
  readonly property real asking: song === "oops" ? 0 : wAsk

  readonly property real px: 0.75 / (u * Screen.devicePixelRatio)    // about a pixel, in units

  // ---- what step() moves -----------------------------------------------------------------
  property real bodyX: 0
  readonly property real bodyY: bodyYPose + 0.48 * landing
  property real bodyYPose: 0
  property real bodyTilt: 0
  property real stretch: 0            // + taller, - squashed
  property real headX: 0
  readonly property real headY: headYPose - 0.14 * puff + 0.22 * land
  property real headYPose: 0
  property real headRoll: 0
  property real turnX: 0
  property real turnY: 0
  readonly property real bellTilt: bellTiltPose + 9 * followX
  property real bellTiltPose: 0
  readonly property real bellY: bellYPose + 0.55 * followY - 0.32 * puff + 0.22 * land
  property real bellYPose: 0
  readonly property real flare: flarePose + 0.33 * puff + 0.45 * land
  property real flarePose: 0
  property real hemX: 0
  property real hemY: 0
  property real liftL: 0
  property real liftR: 0
  property real ripple: 0
  readonly property real light: lightPose + 0.85 * puff
  property real lightPose: 0
  property real handLight: 0
  property real rim: -1
  property real eyeX: 0
  property real eyeY: 0
  readonly property vector2d eyeOpen: reacting ? Qt.vector2d(impactLid, impactLid)
                                      : flinch ? Qt.vector2d(1 - lidBlink(-1, 0), 1 - lidBlink(1, 0))
                                      : ready ? Qt.vector2d(1, 1) : Qt.vector2d(lidL, lidR)
  readonly property real impactLid: squint ? 0 : 1 - eyeBlink
  readonly property real eyeHappy: reacting || flightLook || ready || flinch ? 0 : happyE
  property real lidL: 1
  property real lidR: 1
  property real wideE: 0
  property real happyE: 0
  property real sadE: 0
  readonly property real startled: mood === "speaking" || wSpeak > 0.01 || (voiceBox && (voiceBox.busy || voiceBox.talking)) ? 0 : Math.max(surprise, dizzy ? 0.65 : 0)
  readonly property real mouthO: singing ? noteLevel * (song.indexOf("work-") === 0 ? 0.76 : 1)
                                      : voiceBox && voiceBox.pending ? 0 : mix(mouthPose, 0.28, startled)
  property real mouthPose: 0
  readonly property real mouthW: singing ? (song === "sleepy" || song === "oops" ? 0.16 : 0.85 - 0.65 * highNote) : mix(mouthWPose, 0, startled)
  property real mouthWPose: 0.5
  property real smile: 0.6
  readonly property real blush: blushPose + 0.23 * puff
  property real blushPose: 0.5
  property real keysY: 0
  property real keysW: 0              // the keyboard is there, 0..1 (a little over as it pops up)
  property real keysRoll: 0           // it tips towards the side she strikes, in degrees
  property real cover: 0.3            // her hands are drawn in front of her from this share of their length on
  property real hitL: 0               // her hands as they land: brighter, and squashed flat
  property real hitR: 0
  property real mouseW: 0             // the mouse pointer is there, 0..1
  property real pointX: 13
  property real pointY: 11
  property real click: 0
  property real weigh: 0
  property real sway3: 1              // how much the tentacles ripple
  property real orbit: 0
  property real pullK: 0              // stretched this much along the way she is pulled
  property real pullA: 0              // that way, in degrees
  property vector2d grabAt: Qt.vector2d(0, 0)     // for bell.vert: the held spot, and how far it is pulled out
  property vector2d grabPull: Qt.vector2d(0, 0)

  // ---- little idle moves -------------------------------------------------------------------
  property string antic: ""           // wave, tug, catch
  property real anticT: 0
  function play(name) { if (off || asleep) return; antic = name; anticT = 0; s.mx = 14.6; s.my = -2.5 }
  readonly property bool free: mood === "idle" && !awaiting && !asleep && !off && !happy && !dragging && !flying && !dancing
  onFreeChanged: if (!free) antic = ""
  Timer {
    running: c.free && !c.drowsy
    interval: 9000
    repeat: true
    onTriggered: {
      interval = 9000 + random() * 14000
      if (c.antic === "" && !c.hovered) c.play(["wave", "tug", "catch"][Math.floor(random() * 3)])
    }
  }

  // With the smooth clock off (sleepAnimation), keep it on just long enough to reach a new pose.
  Timer { id: settle; interval: 1600 }
  onAsleepChanged: settle.restart()
  onDrowsyChanged: settle.restart()
  onHoveredChanged: settle.restart()
  onAwaitingChanged: settle.restart()
  onOffChanged: if (off) { dw = 0; rest(); pose() }
  Component.onCompleted: { rest(); pose() }
  function rest() { for (var i = 0; i < 160; i++) step(0.02) }

  onDraggingChanged: { if (dragging) grip(); else letGo(); settle.restart() }
  // Which part of her is held? A tentacle near its end, else the jelly of the bell.
  function grip() {
    var S = s, best = 1.7
    S.limb = -1
    S.gladTill = -1
    S.atX = placeX; S.atY = placeY
    S.busy = mood !== "idle"
    S.act = S.busy ? 0 : 1
    S.fromX = placeX; S.fromY = placeY; S.since = S.now
    for (var i = 0; i < 5 && grabY > 11; i++) {
      var v = S.curves[i]
      if (!v) continue
      for (var j = 0; j <= 12; j++) {
        var t = 0.46 + 0.045 * j, p = along(v, t), d = Math.hypot(p[0] - grabX, p[1] - grabY)
        if (d < best) { best = d; S.limb = i; S.limbT = t > 0.92 ? 1 : t; S.rest = Math.hypot(v[6] - p[0], v[7] - p[1]) }
      }
    }
    if (S.limb >= 0) { S.limbH = S.limbT; S.reach = Math.hypot(S.curves[S.limb][0] - grabX, S.curves[S.limb][1] - grabY) }
    // Which spot of the painted bell is under the pointer, bent as it is now?
    var r = -bodyTilt * 0.0174533, ox = grabX - 8 - bodyX, oy = grabY - 8 - bodyY
    var gx = ox * Math.cos(r) - oy * Math.sin(r), gy = Math.min(1.2, ox * Math.sin(r) + oy * Math.cos(r))
    var q = S.spot = [gx, gy + 7.7 - bellY]
    for (var n = 0; n < 5; n++) {
      var at = bellAt(q[0], q[1])
      q[0] = Math.max(-6.7, Math.min(6.7, q[0] + (gx - at[0]) * 0.8)); q[1] = Math.max(0, Math.min(9.4, q[1] + (gy - at[1]) * 0.8))
    }
    S.grip = bellAt(q[0], q[1])
    S.nodV -= S.busy ? 1 : 4
  }
  function letGo() {
    var S = s, v = Math.hypot(S.wx, S.wy)
    S.fl[2] += 9 * S.held                              // her bell pops open
    S.nodV += 5 * S.held
    if (S.whee > 0.5 || v > 40) {
      if (mood === "idle" && !awaiting) S.gladTill = S.now + 0.55
      if (mood !== "error") burst(8 + S.pull[0], (voiceBox && voiceBox.on ? 14 : 11) + S.pull[1], 8, 6)
    }
  }

  onHappyChanged: if (happy) jump()
  onDancingChanged: if (dancing) s.jumps = 0            // the dance has its own
  function jump() {
    s.jumpT = 0
    s.jumps = 2
  }

  // ---- the puppeteer -----------------------------------------------------------------------
  readonly property bool moving: dragging || flying
  property real lastT: 0
  onTChanged: {
    var dt = Math.min(0.12, t - lastT)
    lastT = t
    // how fast she is carried across the screen, in units a second
    var moved = dt > 0 && (moving || dw > 0)
    s.rawX = moved ? (placeX - s.atX) / dt : 0
    s.rawY = moved ? (placeY - s.atY) / dt : 0
    if (voiceBox && voiceBox.on) voiceBox.tick(dt, s.rawX, s.rawY)
    s.atX = placeX; s.atY = placeY
    if (antic !== "") anticT += dt
    while (dt > 0.0005) { var d = Math.min(dt, 0.02); step(d); dt -= d }
    pose()
  }

  readonly property var keyHits: { var a = []; for (var i = 0; i < 8; i++) a.push(Qt.vector4d(0, 0, 9, 0)); return a }     // for keys.frag

  // Plain numbers, not properties: only pose() hands the results to the scene.
  readonly property var s: ({
    now: 0, vx: 0, vy: 0, body: [0, 0], bodyV: [0, 0], lastY: 0, lastX: 0, tiltV: 0,
    jumpT: 9, jumps: 0, swim: 0.3, nod: 0, nodV: 0, happyW: 0,
    hand: [[4, 15, 0, 0], [12, 15, 0, 0]],             // x, y and their speeds: left, right
    tail: [[6, 16.8, 0, 0], [8, 17.6, 0, 0], [10, 17, 0, 0]],
    bend: [], front: [0, 0], also: [0, 0], curves: [],
    // typing: the strokes to come for each hand (left, right, and two of the others), the last one it made;
    // when the line is over; when she muses, slips, rushes and strikes Enter in it; her weight; the keyboard's springs
    notes: [[], [], [], []], did: [{ k: [2, 1], at: -9 }, { k: [5, 1], at: -9 }, { k: [0, 1], at: -9 }, { k: [7, 1], at: -9 }],
    lineEnd: 0, lines: 0, muse: [-9, -9], slip: [-9, -9], rush: [-9, -9], enter: -9, lastHand: 1, lean: 0,
    hits: 0, desk: [0, 0, 0, 0], keysV: 0, rollV: 0,
    spark: 0, sparkAt: 0,
    gest: 0, gestAt: -9, loud: 0, was: 0, quiet: 9,
    pt: [13, 11], pf: [13, 11], pt0: 0, pt1: 0.6, clicked: true, mx: 15.5, my: -2, popped: false,
    hem: [0, 0, 0, 0], fl: [0, 0, 0, 0],
    // carried: her place, its raw and smoothed speed, the speed the parts feel; the body's lag; the held jelly
    atX: 0, atY: 0, rawX: 0, rawY: 0, wx: 0, wy: 0, cx: 0, cy: 0, held: 0, stream: 0, whee: 0, lead: 1,
    pull: [0, 0, 0, 0], jelly: [0, 0, 0, 0], grip: [0, 0], limb: -1, gladTill: -1, trailAt: 0,
    // the grip itself, and how much of an act she makes of it; where on a tentacle, on the bell; her swing about that spot
    grab: 0, act: 1, busy: false, fromX: 0, fromY: 0, since: 0, limbT: 1, rest: 0, spot: [0, 0], swing: [0, 0],
    // where along the held tentacle the pointer is now, how far that is from its root, and how her body keeps that distance
    limbH: 1, reach: 0, leash: [0, 0],
    // the dance: how far she has turned over (rad) and which way; that in bodyTilt already (degrees); how much
    // her limbs turn with her; how far they rise with her; the last beat she heard; the moves of this moment
    roll: 0, turns: [1, 1], rolled: 0, rr: 0, along: [0, 0], count: -1,
    m: { x: 0, y: 0, tilt: 0, fl: 0, sw: 0, bo: 0, head: 0, lx: 0, ly: 0, open: 0, wink: 0, shine: -1, air: 0, hands: [[0, 0, 0, 0, 0], [0, 0, 0, 0, 0]] }
  })
  // [x outwards, y, angle, elbow angle, in front] for the left then the right hand
  readonly property var gestures: [
    [[4.6, 14.2, 40, 30, 0], [6.6, 9.8, 120, 62, 1]],
    [[6.8, 10.4, 115, 62, 1], [4.4, 14.2, 35, 30, 0]],
    [[6.4, 11.6, 105, 60, 1], [6.4, 11.6, 105, 60, 1]],
    [[4.2, 14.0, 20, 30, 0], [5.9, 6.9, 178, 72, 1]],
    [[1.5, 12.2, -70, 34, 1], [1.7, 12.6, -70, 34, 1]],
    [[6.9, 8.9, 140, 66, 1], [5.2, 13.0, 70, 44, 0]]
  ]

  function random() { return Math.random() }
  function ease(x) { x = Math.max(0, Math.min(1, x)); return x * x * (3 - 2 * x) }
  function ramp(a, b, x) { return ease((x - a) / (b - a)) }
  // a spring: v (x, y, vx, vy at i, i+1, i+2, i+3) towards tx, ty
  function spring(v, tx, ty, w, z, dt) {
    v[2] += ((tx - v[0]) * w * w - 2 * z * w * v[2]) * dt
    v[3] += ((ty - v[1]) * w * w - 2 * z * w * v[3]) * dt
    v[0] += v[2] * dt
    v[1] += v[3] * dt
  }
  function near(a, b, rate, dt) { return a + (b - a) * (1 - Math.exp(-rate * dt)) }

  function emit(x, y, vx, vy, life, size, home) {
    if (off) return
    var p = motes.itemAt(s.spark = (s.spark + 1) % motes.count)
    if (!p) return
    p.sx = x; p.sy = y; p.vx = vx; p.vy = vy; p.age = 0; p.life = life; p.size = size; p.home = !!home
  }
  function burst(x, y, n, speed) {
    for (var i = 0; i < n; i++) {
      var a = Math.PI * 2 * (i + random()) / n, v = speed * (0.5 + random())
      emit(x + Math.cos(a) * 0.8, y + Math.sin(a) * 0.5, Math.cos(a) * v * 1.3, Math.sin(a) * v - speed * 0.3, 0.6 + random() * 0.5, 0.9 + random() * 0.8)
    }
  }

  // ---- typing -------------------------------------------------------------------------------
  // She types a line at a time, and each is written out before she starts it: words, and in turn a slip she
  // takes back, or a pause for thought and then a rush with four hands. It ends with Enter and a look at you.
  // A key is [column, row]; its spot on the stage, in the perspective of keys.frag:
  function keyAt(k) {
    var x = 0.101 + 0.1144 * k[0] - 0.5, v = 0.20 + 0.285 * k[1], w = 1 / (1 / 9.5 + (1 / 12.1 - 1 / 9.5) * v)
    var y = 3.5 * (w - 9.5) / 2.6 - 2, r = keysRoll * 0.0174533
    return [8 + x * w - y * r, 15.4 + y + x * w * r + keysY]
  }
  function note(hand, col, row, at, big) {
    var q = s.notes[hand], last = q.length ? q[q.length - 1] : s.did[hand]
    if (last.k[0] === col && last.k[1] === row && big === undefined && hand < 2 && at - last.at > 0.2) row = (row + 1) % 3
    q.push({ k: [col, row], at: Math.max(at, last.at + 0.1), big: !!big })
  }
  function writeWord(at, n) {
    for (var i = 0; i < n; i++) {
      var hand = random() < 0.16 ? s.lastHand : 1 - s.lastHand
      if (hand === s.lastHand && i > 0) at += 0.045
      s.lastHand = hand
      note(hand, hand * 4 + Math.floor(random() * 4), Math.floor(random() * 3), at)
      at += 0.105 + 0.055 * random()
    }
    return at + 0.1 + 0.1 * random()
  }
  function writeLine() {
    var S = s, at = S.now + 0.3, plot = S.lines++ % 3, i
    at = writeWord(at, 4 + Math.floor(random() * 3))
    at = writeWord(at, 3 + Math.floor(random() * 4))
    if (plot === 1) {                                    // oops: back, back, back, back
      S.slip = [at + 0.05, at + 0.5]
      at += 0.52
      for (i = 0; i < 4; i++) { note(1, 7, 0, at, false); at += 0.16 }
      at = writeWord(at + 0.12, 5)
    } else if (plot === 2) {
      S.muse = [at + 0.1, at + 1.05]
      at += 1.3
      S.rush = [at - 0.24, at + 1.9]
      for (i = 0; i < 28; i++) {                         // rolls from side to side, over all four hands
        var roll = Math.floor(i / 4), n = [0, 1, 2, 3, 0, 1, 3, 2][i % 8]  // trade the last pair before reversing
        if (roll % 4 >= 2) n = 3 - n
        note([2, 0, 1, 3][n], n * 2 + (roll * 7 + n * 3) % 2, (roll + n) % 3, at + 0.066 * i)
      }
      at += 1.95
    } else at = writeWord(at, 4 + Math.floor(random() * 3))
    S.enter = at + 0.5
    note(1, 7, 2, S.enter, true)
    S.lineEnd = S.enter + 0.85
  }
  function strike(h, n) {
    var S = s, p = keyAt(n.k), big = n.big, side = (p[0] - 8) / 5
    S.did[h] = n
    var k = Qt.vector4d(n.k[0], n.k[1], 0, big ? 3 : 1)
    S.hits = (S.hits + 1) % 8
    keyHits[S.hits] = k
    S.keysV += big ? 15 : 4; S.rollV += side * (big ? 60 : 24)
    S.nodV += big ? 6 : 1.3
    S.bodyV[1] += big ? 8 : 1.5; S.tiltV += side * (big ? 50 : 14)
    S.fl[2] += big ? 12 : 1.9                             // the bell bounces with her
    S.lean = side
    if (h === 0) hitL = 1; else if (h === 1) hitR = 1
    var m = S.bend[h < 2 ? h : h === 2 ? 2 : 4]            // and the blow runs up her arm
    if (m) { m[0][2] += (h % 2 ? 1 : -1) * (big ? 22 : 9); m[0][3] -= big ? 16 : 7; m[1][3] -= big ? 12 : 5 }
    if (big) burst(p[0], p[1] - 0.4, 10, 6)
    else emit(p[0], p[1] - 0.6, side * 3 + (random() - 0.5) * 2, -5 - random() * 3, 0.75, 0.9 + random() * 0.5, true)
  }
  function typeOn() {
    var S = s
    if (S.now > S.lineEnd) writeLine()
    if (voiceBox && voiceBox.on && voiceBox.nextWork <= 0) {
      voiceBox.work(S.enter - S.now, 1)
      voiceBox.work(S.slip[0] - S.now, 0.6)
      voiceBox.work(S.muse[0] - S.now, 0.32)
      voiceBox.work(S.rush[0] + 0.24 - S.now, 0.9)
    }
    for (var h = 0; h < 4; h++) if (S.notes[h].length && S.now >= S.notes[h][0].at) strike(h, S.notes[h].shift())
  }
  function stopTyping() { for (var h = 0; h < 4; h++) s.notes[h] = []; s.lineEnd = 0; s.muse = [-9, -9]; s.slip = [-9, -9]; s.rush = [-9, -9]; s.enter = -9 }
  // Where a typing hand is now: up off the last key, over to the next, a small wind-up, and down on it.
  function typeHand(h, musing) {
    var S = s, now = S.now + 0.024, a = S.did[h], b = S.notes[h][0], from = keyAt(a.k), to = b ? keyAt(b.k) : from
    var since = now - a.at, left = b ? b.at - now : 9, big = b && b.big ? 1 : 0
    var go = b ? ramp(Math.max(a.at + 0.044, b.at - (big ? 0.6 : 0.34)), b.at - (big ? 0.2 : 0.045), now) : 0
    var drop = Math.max(0, Math.min(1, 1 - left / 0.06))
    var up = 1.5 + 0.22 * Math.sin(now * 3.1 + h * 2) + Math.min(1.1, Math.abs(to[0] - from[0]) * 0.2) * Math.sin(Math.PI * go)
             + 0.6 * Math.exp(-Math.pow((left - 0.13) / 0.05, 2)) + musing * (0.5 + 0.5 * Math.sin(now * 9 + h * 2.6))
    var lift = b ? Math.min(0.125, (b.at - a.at) * 0.56) : 0.125
    up *= ramp(0.04, a.big ? 0.3 : lift, since) * (1 - drop * drop)
    return [mix(from[0], to[0], go), mix(from[1], to[1], go) + 0.25 - up + (a.big ? 0.80 * (1 - ramp(0.02, 0.08, since)) : 0)]
  }
  function during(span, a, b) { return ramp(span[0], span[0] + a, s.now) * (1 - ramp(span[1], span[1] + b, s.now)) }

  // ---- the dance ----------------------------------------------------------------------------
  // Forty beats; the way across the screen is MascotBase's route.
  //    0  a groove at home, hands swapping        24  the middle of the floor: raise the roof
  //    4  arms overhead, swaying off across it    30  swims home, turning over once more
  //   12  disco: one hand on her hip, the other   34  crouch, and a great jump
  //       up and down, and from 16 the other way  36  ta-da: a hand up, a wink
  //   20  over the top in a full turn
  function part(from, to, b) { return ramp(from - 0.35, from + 0.35, b) * (1 - ramp(to - 0.35, to + 0.35, b)) }
  function blend(a, b, k) { return [mix(a[0], b[0], k), mix(a[1], b[1], k), mix(a[2], b[2], k), mix(a[3], b[3], k), mix(a[4], b[4], k)] }
  function choreograph(dt) {
    var S = s, M = S.m, b = beat, n = Math.floor(b), full = 2 * Math.PI
    if (dw === 0) {
      S.count = -1
      if (S.roll !== 0) {                                // stopped halfway over: on to the nearest way up
        var up = Math.round(S.roll / full) * full
        S.roll = Math.abs(S.roll - up) < 0.004 ? 0 : near(S.roll, up, 7, dt)
      }
      S.rr = S.roll
      return
    }
    var groove = part(-2, 4, b), sway = part(4, 12, b), disco = part(12, 20, b), over = part(20, 24, b), roof = part(24, 30, b), swim = part(30, 34, b)
    var leap = part(34, 36, b), end = ramp(35.65, 36.35, b)
    var sw = M.sw = Math.cos(Math.PI * (b + 0.12))       // left, right: she leads the beat by a hair
    var bo = M.bo = Math.abs(Math.sin(Math.PI * (b + 0.08)))     // up between the beats, down on them
    var high = ease(0.5 + 0.95 * Math.cos(Math.PI * (b + 0.1)))  // disco: up on even beats, across on odd ones, and it stays there
    var right = 1 - ramp(15.6, 16.4, b), way = 2 * right - 1, lean = way * (1 - 2 * high)
    var p = Math.max(0, Math.min(1, b - 34.9)), crouch = ramp(34.05, 34.7, b) * (1 - ramp(34.86, 35.0, b)), land = ramp(35.8, 35.95, b) * (1 - ramp(36.05, 36.7, b))
    M.air = b > 34.6 && b < 36.1 ? 1 : 0

    M.x = 0.9 * groove * sw + 0.6 * sway * sw + 0.75 * disco * lean + 0.4 * roof * sw + 0.6 * swim * sw
    M.y = (0.35 - 1.1 * bo) * groove + (0.2 - 0.9 * bo) * sway + (0.3 - 0.8 * bo) * disco - 0.4 * over + (0.6 - 1.5 * bo) * roof - 0.3 * bo * swim
          + 1.5 * crouch - 4.2 * 4 * p * (1 - p) + 0.9 * land + 0.2 * end * (1 - 1.6 * bo)
    M.tilt = 9 * groove * sw + 8 * sway * sw + 8 * disco * lean + 4 * roof * sw + 6 * swim * sw - 9 * end * (1 - land)
    M.fl = 0.7 * (1 - 2 * bo) * (groove + sway + disco + swim) + 1.0 * (1 - 2 * bo) * roof + 0.5 * over + 0.9 * crouch - 1.1 * ramp(0, 0.15, p) * (1 - ramp(0.4, 0.8, p)) + 0.9 * land + 0.25 * end * (1 - 2 * bo)
    M.head = 6 * sw * (1 - disco - end) + 7 * disco * lean - 5 * end
    M.lx = mix(Math.max(-0.7, Math.min(0.7, S.wx * 0.025)), way * mix(-0.55, 0.85, high), disco) * (1 - end)
    M.ly = mix(-0.1, mix(0.55, -0.85, high), disco) - 0.5 * roof * (1 - bo) + 0.4 * crouch
    M.open = disco + end + crouch                        // else her eyes are shut with joy
    M.wink = ramp(37.1, 37.3, b) * (1 - ramp(38.0, 38.25, b))
    M.shine = b > 36.3 && b < 38.8 ? (b - 36.3) * 0.66 : -1

    // -- over the top: the way she is going, once around; and once more on the way home
    if (dancing) {
      if (b < 20.3) S.turns[0] = S.wx < 0 ? -1 : 1
      if (b < 30.5) S.turns[1] = -S.turns[0]
      S.roll = full * (S.turns[0] * ramp(20.3, 23.7, b) + S.turns[1] * ramp(30.5, 33.5, b))
    }
    else S.roll = near(S.roll, Math.round(S.roll / full) * full, 7, dt)
    S.rr = S.roll + 0.6 * dw * (bodyTilt - S.rolled) * 0.0174533

    // -- the hands: [x outwards, y, angle, elbow angle, in front]
    for (var h = 0; h < 2; h++) {
      var R = h === 1, sd = R ? 1 : -1, a = [0, 0, 0, 0, 0, 0]
      var swap = ease(0.5 + 0.6 * sd * sw), late = Math.cos(Math.PI * (b + (R ? 0.12 : -0.06)))     // the left one a touch behind: a wave through both
      if (groove > 0) lay(a, groove, blend([4.9, 13.3, 40, 45, 0], [6.8, 8.8, 135, 66, 1], swap))
      if (sway > 0) lay(a, sway, blend([6.0 + 1.5 * sd * late, 3.4 + 0.5 * Math.abs(late), 172 - 24 * sd * late, 82, 1],
                                       blend([7.2, 9.4, 112, 66, 1], [6.4, 2.8, 174, 84, 1], swap), ramp(7.6, 8.4, b)))
      if (disco > 0) {                                     // out and around her: straight up would be through her face
        var on = R ? right : 1 - right, point = blend([-1.8, 13.4, -50, 40, 1], [7.4, 2.6, 162, 84, 1], high)
        point[0] += 4.6 * Math.sin(Math.PI * high)
        point = blend([3.9, 12.4, -95, 62, 1], point, on)
        point[0] += 1.6 * Math.sin(Math.PI * on)
        lay(a, disco, point)
      }
      if (over > 0) lay(a, over, [7.1 + 0.3 * sw * sd, 7.6 + 0.6 * late, 125 + 14 * late, 68, 1])
      if (roof > 0) lay(a, roof, blend([5.2, 5.8, 150, 82, 1], [5.9, 1.7, 178, 84, 1], ease(1.15 - 1.5 * bo)))
      if (swim > 0) {
        var f = Math.PI * b + (R ? 0 : Math.PI)
        lay(a, swim, [6.8 + 1.0 * Math.cos(f), 8 + 4.2 * Math.sin(f), 110 - 60 * Math.sin(f), 66, 1])
      }
      if (leap > 0) lay(a, leap, blend([5.6, 14.0, 60, 40, 0], [6.8, 2.4, 176, 84, 1], ramp(34.8, 35.05, b)))
      if (end > 0) lay(a, end, R ? [6.5 + 0.2 * sw, 2.5, 172 + 6 * sw, 84, 1] : [3.9, 12.4, -95, 62, 1])
      for (var j = 0; j < 5; j++) M.hands[h][j] = a[j] / Math.max(0.001, a[5])
    }

    // -- on each beat: a nod, a kick of her tentacles, sparks where they belong
    if (dancing && n !== S.count) {
      S.count = n
      S.nodV += n === 36 ? 5 : 2.6
      var k = n % 2 ? 1 : -1
      for (var i = 0; i < 3; i++) { S.tail[i][2] += k * (i === 1 ? 9 : 15); S.tail[i][3] -= i - 1 === k ? 16 : 5 }
      var hand = S.hand[n < 16 ? 1 : 0]
      if (n >= 12 && n < 20 && n % 2 === 0) burst(hand[0], hand[1], 4, 4)
      if (n === 35 || n === 36) burst(8, n === 35 ? 13 : 15, 7, 8)
      if (n === 37) burst(S.hand[1][0], S.hand[1][1], 7, 6)
    }
  }
  function lay(a, w, h) { put(a, w, h[0], h[1], h[2], h[3], h[4]) }

  // ---- one step -----------------------------------------------------------------------------
  function step(dt) {
    var S = s, now = (S.now += dt), sl = off ? 1 : wSleep
    var A = anticT, an = antic
    var hw = S.happyW = near(S.happyW, happy ? 1 : 0, happy ? 14 : 7, dt)
    var D = dw, M = S.m                                  // the dance: how much, and its moves
    choreograph(dt)

    // -- carried by the pointer: her parts have weight, so each stays behind and springs after her.
    //    They feel a tamed speed (never above 46 units a second), or a flick would tear her apart.
    //    Busy with something, she lets a small nudge pass and only drops it all when she is really carried off.
    var grabbed = S.grab = near(S.grab, dragging ? 1 : 0, dragging ? 18 : 7, dt)
    if (dragging) S.act = Math.max(S.act, ramp(3, 7, Math.hypot(placeX - S.fromX, placeY - S.fromY)), ramp(1.2, 1.7, now - S.since))
    var held = S.held = near(S.held, dragging ? S.act : 0, dragging ? 18 : 7, dt), loose = 1 - held, carried = dragging && S.act > 0.5
    S.wx = near(S.wx, S.rawX, 38, dt); S.wy = near(S.wy, S.rawY, 38, dt)
    var fast = Math.hypot(S.wx, S.wy), tame = 46 / (46 + fast) * (1 - 0.45 * D)     // dancing, she goes there herself: less of it drags
    var cx = S.cx = S.wx * tame, cy = S.cy = S.wy * tame, P = S.pull
    if (flung) {
      P[0] = near(P[0], 0, 24, dt); P[1] = near(P[1], 0, 24, dt)
      P[2] = P[3] = 0
    } else {
      P[0] -= cx * dt; P[1] -= cy * dt
      spring(P, 0, 0, dragging ? 13 : 12, dragging ? 0.5 : 0.28, dt)
    }
    var stream = S.stream = near(S.stream, Math.min(1, fast * tame / 26), 12, dt)
    S.whee = near(S.whee, moving && fast > 45 ? 1 : 0, fast > 45 ? 3.5 : 1.6, dt)
    if (Math.abs(cx) > 6) S.lead = near(S.lead, cx > 0 ? 1 : 0, 9, dt)
    var delighted = moving && mood !== "error" && S.whee > 0.5
    var glad = mood === "idle" && !awaiting && now < S.gladTill ? 1 : 0, far = Math.hypot(P[0], P[1])
    pullK = Math.min(0.26, far * 0.075)
    if (far > 0.02) pullA = Math.atan2(-P[0], P[1]) * 57.29578
    sl *= loose

    var typing = wWork * (1 - mouseW) * loose
    mouseW = near(mouseW, mouse && mood === "working" && !carried ? 1 : 0, 9, dt)
    var desk = mood === "working" && !mouse && !carried
    spring(S.desk, desk ? 1 : 0, 0, 17, desk ? 0.55 : 1, dt); keysW = Math.max(0, S.desk[0])
    var musing = typing * during(S.muse, 0.2, 0.2), slip = typing * during(S.slip, 0.08, 0.15), rush = typing * during(S.rush, 0.2, 0.25)
    var wind = typing * ramp(S.enter - 0.52, S.enter - 0.24, now) * (1 - ramp(S.enter - 0.16, S.enter - 0.035, now))    // Enter: all the way up, and down
    var think = wSway * (1 - hw) * loose, ask = asking * (1 - hw) * loose, hear = wListen * loose, talk = wSpeak * (1 - hw) * loose, sorry = wError * loose
    var dz = drowsy && !hovered && !asleep && !off ? 1 : 0

    // -- swimming: a quick pinch, a slow opening; she rises on the pinch and sinks after it
    var calm = Math.max(0, 1 - typing - hear * 0.7 - sorry * 0.8) * (1 - 0.8 * held) * (1 - D)
    S.swim = (S.swim + dt * (sl > 0.5 ? 0.2 : dz ? 0.2 : 0.31)) % 1
    var q = S.swim
    var pinch = sl > 0.5 ? 0.35 * Math.sin(q * 6.283) : q < 0.13 ? -ease(q / 0.13) : -Math.exp(-(q - 0.13) * 6) + 0.28 * ramp(0.3, 0.75, q) * (1 - ramp(0.85, 1, q))
    var rise = sl > 0.5 ? 0.12 * Math.sin(q * 6.283) : -0.62 * ramp(0.03, 0.34, q) * (1 - ramp(0.42, 1, q)) + 0.2
    var amp = calm * (dz ? 0.6 : 1) * (1 - 0.35 * talk)

    // -- a jump for joy: crouch, go, hang, land
    var jy = 0, jf = 0
    if (S.jumps > 0) {
      S.jumpT += dt
      var j = S.jumpT / 0.56
      if (j < 0.2) { jy = 0.7 * ease(j / 0.2); jf = 0.9 * ease(j / 0.2) }
      else {
        if (j - dt / 0.56 < 0.2) burst(8, 12, 8, 8)
        var v = (j - 0.2) / 0.8
        jy = 0.7 * (1 - v) * (1 - v) - (S.jumps === 2 ? 3.0 : 1.9) * 4 * v * (1 - v)
        jf = -1.1 * (1 - ease(v * 1.6)) + 0.8 * ramp(0.5, 0.95, v)
      }
      if (j >= 1) { S.jumps--; S.jumpT = 0.03 }
    }

    // -- the voice
    var L = lv
    S.loud = near(S.loud, L, 5, dt)
    S.quiet = L > 0.12 ? 0 : S.quiet + dt
    var beat = L > 0.42 && L > S.was + 0.12 && now - S.gestAt > 0.62 || talk > 0.4 && L > 0.3 && now - S.gestAt > 1.0     // an even voice has few loud beats
    S.was = near(S.was, L, 9, dt)
    if (beat && (talk > 0.4 || hear > 0.4)) {
      S.gestAt = now
      S.nodV += talk > 0.4 ? 5 : 6
      if (talk > 0.4) S.gest = (S.gest + 1 + Math.floor(random() * (gestures.length - 1))) % gestures.length
    }
    if (desk && typing > 0.5 && keysW > 0.7) typeOn()
    else if (S.lineEnd > 0 && typing < 0.3) stopTyping()

    // -- antics: how far into each
    var wave = an === "wave" ? ramp(0, 0.35, A) * (1 - ramp(2.0, 2.5, A)) : 0
    var tug = an === "tug" ? ramp(0, 0.4, A) * (1 - ramp(1.9, 2.4, A)) : 0
    var grab = an === "catch" ? ramp(0.5, 1.5, A) * (1 - ramp(3.0, 3.6, A)) : 0
    if (an !== "" && A > 3.8) antic = ""
    var tugs = tug * Math.max(0, Math.sin((A - 0.4) * 8.4)) * (A < 1.9 ? 1 : 0)
    var eureka = think * ramp(0, 0.18, (now % 6.4) - 4.6) * (1 - ramp(1.1, 1.5, (now % 6.4) - 4.6))
    var peek = ramp(0, 0.25, (now % 4.6) - 2.6) * (1 - ramp(1.1, 1.5, (now % 4.6) - 2.6))
    var sway = Math.sin(now * 2.6)                        // yes/no: this one, or that one?
    sway = sway * (1.5 - 0.5 * sway * sway)
    var peekUp = ramp(0.1, 0.26, now - S.enter) * (1 - ramp(0.75, 0.98, now - S.enter)) * typing     // after Enter
    var nodOff = dz * Math.pow(now * 0.16 % 1, 3) * (1 - ramp(0.96, 1, now * 0.16 % 1))

    // held by the rim, that side is up and the rest of her swings below it
    var side = S.limb < 0 ? Math.max(-1, Math.min(1, S.grip[0] / 6)) : 0, lever = grabbed * ramp(0.25, 0.8, Math.abs(side))

    // -- the body
    var bx = (-0.9 + 0.8 * S.loud + 0.3 * Math.sin(now * 1.3)) * hear + 0.4 * think * Math.sin(now * 0.9) + 0.35 * ask * sway + talk * 0.35 * Math.sin(now * 1.7) - 1.1 * mouseW + 0.18 * Math.sin(now * 0.8) * calm
             + typing * (0.55 * S.lean * (1 - musing) - 0.5 * wind) - 0.5 * slip + D * M.x
    var by = rise * amp + jy - typing * (0.35 + 0.35 * musing + 1.0 * wind + 0.5 * slip - 0.25 * rush) + 0.8 * sorry + 1.3 * sl + 0.5 * dz - 0.25 * hear - 0.5 * eureka - 0.3 * talk * S.loud - 0.4 * wave + 0.25 * tugs + D * M.y
    var tilt = (5.5 + 5 * S.loud + 1.5 * Math.sin(now * 1.3 - 0.7)) * hear + 3.0 * think * Math.sin(now * 0.9 - 0.5) + 6 * ask * sway + 2.6 * talk * Math.sin(now * 1.7 - 0.6) - 3 * sorry
               + 5 * hw * Math.sin(now * 11) - 5 * wave + 4 * mouseW * (pointX - 13) / 3 + 1.6 * calm * Math.sin(now * 0.8 - 0.7) + typing * (2.2 * S.lean * (1 - musing) - 5 * wind) - 4 * musing + 4 * dz * nodOff
               + Math.max(-34, Math.min(34, P[0] * (dragging && S.limb >= 0 ? 9 : -12))) - 13 * side * held * (1 - 0.8 * stream) + 2.5 * held * (1 - stream) * Math.sin(now * 5) + D * M.tilt
    var B = S.body, V = S.bodyV, w = S.jumps > 0 || D * M.air > 0.5 ? 32 : mix(9, 24, D), wx = mix(9, 14, D)
    V[0] += ((bx - B[0]) * wx * wx - 11 / 9 * wx * V[0]) * dt; B[0] += V[0] * dt
    V[1] += ((by - B[1]) * w * w - 2 * (w === 32 ? 1 : mix(0.62, 0.8, D)) * w * V[1]) * dt; B[1] += V[1] * dt
    var X = B[0], own = S.jumps > 0 ? 0 : 1, Y = B[1] - hopA * 0.9 * own
    S.vx = near(S.vx, (X - S.lastX) / dt, 30, dt); S.vy = near(S.vy, (Y - S.lastY) / dt, 30, dt)
    S.lastX = X; S.lastY = Y
    S.along[0] = 0.8 * D * X; S.along[1] = 0.8 * D * Y    // her hands go up and down with her
    var ra = bodyTilt * 0.0174533, G = S.grip, W = S.swing
    W[0] = lever * (G[0] - G[0] * Math.cos(ra) + G[1] * Math.sin(ra)); W[1] = lever * (G[1] - G[0] * Math.sin(ra) - G[1] * Math.cos(ra))
    X += P[0] + W[0]; Y += P[1] + W[1]
    leash(X, Y, dt)
    X += S.leash[0]; Y += S.leash[1]
    // A tug lifts her chin. On release the bell compresses on the first note, then springs open.
    var tugUp = song === "lift" || song.indexOf("carry-") === 0 ? stress : 0
    var nod = song === "oops" ? 0.46 * stress : song === "question" || song === "hello" ? -0.4 * stress : 0
    bodyX = X; bodyYPose = Y + 0.78 * land - 0.52 * tugUp - 0.48 * yawn + nod
    var lies = bodyTilt - S.rolled                       // the tilt springs; a turn over the top is added to it
    S.rolled = S.roll * 57.29578
    S.tiltV += ((tilt - lies) * 70 - 10 * S.tiltV) * dt; bodyTilt = lies + S.tiltV * dt + S.rolled
    stretch = near(stretch, Math.max(-0.12, Math.min(0.12, -S.vy * 0.008)) - 0.15 * squashA * own, 24, dt)

    // -- the bell follows late: its hem trails, opens as she falls, pinches as she pushes
    spring(S.hem, Math.max(-2.2, Math.min(2.2, -S.vx * 0.10 - S.tiltV * 0.012 - cx * 0.055)), Math.max(-1.8, Math.min(1.8, -S.vy * 0.085 - cy * 0.045)) + 0.5 * sorry + 0.35 * sl - 0.35 * eureka, 13, 0.42, dt)
    hemX = S.hem[0]; hemY = S.hem[1]
    holdJelly(dt)
    spring(S.fl, pinch * amp * 0.85 + jf - 0.55 * sorry - 0.15 * sl + 0.25 * hear * L + 0.35 * talk * L + 0.6 * tugs + 0.4 * eureka + 0.6 * squashA * own + Math.max(-0.7, Math.min(1, cy * 0.028)) + 0.15 * held - 0.6 * wind + 0.35 * slip + 0.3 * rush * Math.sin(now * 11.9) + D * M.fl, bellTiltFor(hear, think, ask, sway, now) - 5 * tugs - 6 * D * M.sw, 17, 0.5, dt)
    flarePose = S.fl[0]; bellTiltPose = S.fl[1]
    liftR = near(liftR, 1.75 * hear + 0.25 * tug, 8, dt)
    liftL = near(liftL, -0.25 * hear + 0.25 * tug, 8, dt)
    bellYPose = near(bellYPose, 0.75 * sorry + 0.95 * sl + 0.35 * dz - 0.5 * peekUp - 0.8 * tugs - 0.35 * hw - 0.25 * ask - 0.35 * D * M.bo, 9, dt)
    ripple = 0.10 + 0.05 * calm + 0.16 * hear * L + 0.12 * talk * L - 0.05 * sl
    lightPose = near(lightPose, off ? 0 : 0.18 + 0.12 * Math.max(0, -pinch) * amp + (hear + talk) * L * 0.6 + think * (0.25 + 0.25 * Math.sin(now * 3)) + 0.3 * eureka + 0.4 * hw - 0.12 * sl - 0.1 * sorry + typing * (0.15 + 0.25 * rush + 0.45 * peekUp) + D * (0.15 + 0.35 * (1 - M.bo)), 14, dt)
    handLight = near(handLight, off ? 0 : 0.2 + 0.55 * typing + 0.6 * talk * L + 0.8 * hw + 0.6 * eureka + 0.5 * ask + 0.3 * mouseW - 0.2 * sl + 0.75 * D, 10, dt)
    rim = D > 0.3 ? M.shine : eureka > 0.02 ? ((now % 6.4) - 4.6) * 1.1 : think > 0.3 ? (now * 0.45 % 1.6) : -1

    // -- the head and face
    S.nodV += (-S.nod * 160 - 13 * S.nodV) * dt; S.nod += S.nodV * dt
    var lx = lookX, ly = lookY, seek = followPointer ? 1 : 0
    if (!seek && !flightLook) {
      if (D > 0.3) { lx = M.lx; ly = M.ly }
      else if (typing > 0.3) {
        lx = mix(S.lean * (0.8 - 0.5 * rush), 0.8, wind) * (1 - peekUp) ; ly = mix(mix(0.95, 0.55, wind), -0.25, peekUp)
        lx = mix(mix(lx, -0.45, musing), 0.55, slip); ly = mix(mix(ly, -0.9, musing), 0.8, slip)
      } else if (mouseW > 0.3) { lx = (pointX - 8.5) / 5; ly = (pointY - 8) / 5 }
      else if (think > 0.3) { lx = mix(Math.sin(now * 0.9) > 0 ? 0.75 : -0.6, 0.1, eureka); ly = mix(-0.95, -0.35, eureka) }
      else if (ask > 0.3) { lx = sway * 0.85; ly = 0.25 }
      else if (hear > 0.3) { lx = 0.25; ly = -0.15 }
      else if (sorry > 0.3) { lx = mix(-0.35, 0.05, peek); ly = mix(0.85, -0.2, peek) }
      else if (wave > 0.05) { lx = 0.1; ly = -0.05 }
      else if (an === "catch" && A < 3.1) { lx = Math.min(0.9, (S.mx - 8) / 5); ly = Math.max(-0.95, (S.my - 7.5) / 6) }
      if (talk > 0.3) { lx = 0.45 * Math.sin(now * 0.7) * (Math.sin(now * 0.43) > 0.2 ? 1 : 0.15); ly = -0.02 }
    }
    if (sl > 0.5 && !flightLook) { lx = 0; ly = 0.4 }
    eyeX = flightLook ? lx : near(eyeX, lx, 26, dt); eyeY = flightLook ? ly : near(eyeY, ly, 26, dt)
    S.tn = S.tn || [0, 0, 0, 0]                            // the head turns after the eyes
    spring(S.tn, lx * 0.62 + 0.25 * hear, ly * (0.5 + 0.45 * typing) + 0.55 * nodOff, 9, 0.75, dt)
    turnX = S.tn[0]; turnY = S.tn[1] + S.nod * 0.9
    var J = S.jelly, face = 0.55 * Math.exp(-(S.grip[0] * S.grip[0] + S.grip[1] * S.grip[1]) / 14)     // held by the face, it comes along
    headX = turnX * 0.5 - S.vx * 0.012 + Math.max(-0.6, Math.min(0.6, -cx * 0.014)) + J[0] * face
    headYPose = turnY * 0.38 - S.vy * 0.016 + 0.32 * typing - 0.12 * sl + 0.7 * nodOff + Math.max(-0.4, Math.min(0.4, -cy * 0.01)) + J[1] * face
    headRoll = near(headRoll, 5 * hear + 5 * ask * sway - 4 * sorry + 4 * sl + 2.5 * think - 4 * wave + 5 * nodOff + typing * (2.5 * S.lean * (1 - musing) - 3 * musing + 4 * wind + 5 * peekUp) + D * M.head, mix(7, 12, D), dt)

    var lid = off || asleep ? 0 : dz ? 0.5 - 0.42 * nodOff : 1 - typing * (0.16 + 0.2 * wind + 0.1 * rush - 0.2 * slip) * (1 - peekUp) * (1 - musing) - 0.10 * think * (1 - eureka)
    lid *= 1 - blink
    lidL = near(lidL, lid, blink > 0 ? 60 : 14, dt)
    lidR = near(lidR, lid * (1 - 0.16 * think * (1 - eureka)) * (1 - D * M.wink), blink > 0 ? 60 : mix(14, 24, D), dt)
    wideE = near(wideE, hear * 0.8 + eureka + 0.18 * hopA + (an === "catch" && A < 2.6 ? 0.6 : 0) + 0.5 * peekUp + 0.8 * held + 1.0 * slip, 14, dt)
    happyE = near(happyE, Math.max(happy || glad || delighted || D > 0.3 && M.open < 0.5 ? 1 : 0, wave > 0.6 ? 1 : 0, an === "catch" && A > 2.7 && A < 3.5 ? 1 : 0), 20, dt)
    sadE = near(sadE, song === "oops" ? 1 : sorry, song === "oops" ? 24 : 10, dt)
    // Between real cries she smiles with her lips closed.
    var grin = voiceBox && !voiceBox.still ? 0 : 0.75 * hw + held * (0.35 + 0.5 * S.whee) * (1 - wSpeak) + 0.6 * glad
    var mo = talk * jaw + grin + 0.5 * eureka + 0.4 * (an === "catch" && A > 1.1 && A < 2.7 ? 1 : 0) + 0.45 * wave + 0.45 * slip + 0.35 * rush + 0.55 * peekUp + D * (0.3 + 0.35 * M.bo)
    mouthPose = near(mouthPose, mo, talk > 0.3 ? 45 : 28, dt)      // quick enough to shut between syllables
    mouthWPose = near(mouthWPose, D > 0.4 || hw > 0.4 || wave > 0.4 || glad || delighted ? 0.95 : talk > 0.3 ? lips : held > 0.5 ? 0.3 : think > 0.3 ? 0.3 : hear > 0.3 ? 0.35 : eureka > 0.3 || an === "catch" && A < 2.7 ? 0.25 : typing > 0.3 ? (peekUp > 0.4 || rush > 0.4 ? 0.8 : slip > 0.4 || wind > 0.4 ? 0.22 : 0.4) : sl > 0.5 ? 0.25 : 0.55, 16, dt)
    smile = near(smile, -1.1 * sorry + (1 - sorry) * (think > 0.3 ? 0.1 + 0.8 * eureka : ask > 0.3 ? 0.5 : typing > 0.3 ? 0.35 + 0.65 * Math.max(peekUp, rush) - 0.5 * slip - 0.25 * wind : 0.9), 12, dt)
    blushPose = near(blushPose, off ? 0 : 0.55 + 0.45 * hw + 0.3 * wave + 0.25 * sl - 0.2 * think + 0.35 * typing * peekUp + 0.4 * D, 6, dt)

    // -- the mouse pointer: she carries it from place to place and clicks
    if (mouseW > 0.02) {
      if (now > S.pt1 && !S.clicked && mouse) { S.clicked = true; click = 1; S.nodV += 2; ring.age = 0; ring.rx = S.pt[0]; ring.ry = S.pt[1] }
      if (now > S.pt1 + 0.42) {
        S.pf = S.pt
        S.pt = [13.6 + random() * 3.6, 5.6 + random() * 8]            // beside her, never over her face
        if (Math.abs(S.pt[0] - S.pf[0]) + Math.abs(S.pt[1] - S.pf[1]) < 3) S.pt = [30.8 - S.pf[0], 19.2 - S.pf[1]]
        S.pt0 = now; S.pt1 = now + 0.5 + random() * 0.2; S.clicked = false
      }
      var mp = ease((now - S.pt0) / (S.pt1 - S.pt0 - 0.06)), arc = Math.sin(Math.PI * mp) * 0.9
      pointX = mix(S.pf[0], S.pt[0], mp); pointY = mix(S.pf[1], S.pt[1], mp) - arc
      click = near(click, 0, 12, dt)
      ring.age += dt
    }

    // -- where the hands want to be: every mood says, weighted
    var idleW = Math.max(0, 1 - typing - mouseW * wWork - hear - think - ask - talk - sorry - sl - hw - held - D - Math.max(wave, tug, grab))
    var f1 = Math.sin(now * 1.15), f2 = Math.sin(now * 1.15 - 1.9)
    for (var h = 0; h < 2; h++) {
      var R = h === 1, a = [0, 0, 0, 0, 0, 0]
      var ff = R ? f1 : f2
      put(a, idleW + (R ? 0 : wave), 4.7 + 0.5 * ff - 0.5 * pinch * amp, 15.5 + 0.35 * ff, 16 + 16 * Math.sin(now * 1.15 - 1.1 + h), 26, 0)
      if (hear > 0.01) R ? put(a, hear, 6.9 + 0.12 * Math.sin(now * 5) * L, 6.7 - 0.25 * L, 212 - 14 * L, 74, 1)
                         : put(a, hear, 4.6 + 0.4 * f1, 14.6 + 0.4 * f2, 24 + 10 * f2, 30, 0)
      if (think > 0.01) {
        var tp = Math.max(0, Math.sin(now * 9.5)) * (now % 1.9 < 0.67 ? 1 : 0)
        R ? put(a, think, mix(1.0, 7.2, eureka), mix(10.0 + 0.75 * tp, 5.0, eureka), mix(-158, 178, eureka), mix(38, 72, eureka), 1)
          : put(a, think, -2.6, 12.6 + 0.15 * f1, -96, 30, 1)
      }
      if (typing > 0.01) {
        var kp = typeHand(h, musing), sd = R ? 1 : -1, high = R ? wind : 0
        var chin = R ? 0 : musing / Math.max(0.01, typing), on = typing - high - chin * typing
        put(a, on, (kp[0] - 8) * sd + 10 * high * (1 - wind), kp[1], -14 + 5 * ((kp[0] - 8) * sd - 2.5), 74, 1)
        if (high > 0.01) put(a, high, 7.6, 2.9, 174, 84, 1)
        if (chin > 0.01) put(a, chin * typing, 1.3, 11.0 + 0.6 * Math.max(0, Math.sin(now * 10)), -150, 44, 1)
      }
      if (mouseW * wWork > 0.01) R ? put(a, mouseW * wWork, pointX - 8 + 1.5, pointY + 3.1 + 0.3 * click, 120, 66, 1)
                                   : put(a, mouseW * wWork, 4.2, 13.8 + 0.3 * f1, 30, 34, 0)
      if (talk > 0.01) {
        var g = gestures[S.gest][h], low = ramp(0.35, 1.0, S.quiet), G = now - S.gestAt
        var bump = Math.sin(Math.min(1, G / 0.34) * Math.PI) * 0.55
        put(a, talk, mix(g[0], 4.2, low) + 0.25 * ff, mix(g[1], 13.9, low) + bump + 0.3 * ff, mix(g[2], 25, low) + 9 * ff, mix(g[3], 30, low), low > 0.5 ? 0 : g[4])
      }
      if (ask > 0.01) put(a, ask, 6.3, 11.4 - 1.7 * sway * (R ? 1 : -1), 118, 66, 1)
      if (sorry > 0.01) put(a, sorry, 0.75 + 0.22 * Math.sin(now * 5.2 + h * 3.1) * (1 - peek), 12.5 + 0.28 * Math.sin(now * 5.2 + h * 3.1 + 1.5) * (1 - peek), -35, 44, 1)
      if (yawn > 0.01 && R) put(a, 2.8 * yawn, 1.1, 9.6, -115, 50, 1)
      if (sl > 0.01) put(a, sl, 2.0 + h * 0.5, 12.6 + h * 0.5, -78, 52, 1)
      if (hw > 0.01) put(a, hw, 6.6 + 0.6 * Math.sin(now * 13 + h), 3.2 + 0.5 * Math.cos(now * 13), 172 + 12 * Math.sin(now * 13), 82, 1)
      if (R && wave > 0.01) put(a, wave, 7.0 + 1.0 * Math.sin(A * 11.5), 4.4 + 0.3 * Math.cos(A * 23), 175 + 30 * Math.sin(A * 11.5 - 0.9), 80, 1)
      if (tug > 0.01) put(a, tug, 6.4 + 0.4 * tugs, 8.6 - 1.1 * tugs, 190, 70, 1)
      // carried: the hand in front keeps her bell on, the other one lets fly when it goes fast
      var hold = held * (1 - stream * (1 - (R ? S.lead : 1 - S.lead)))
      if (held > 0.01) {
        put(a, hold, 6.3, 8.5 + 0.15 * Math.sin(now * 7 + h), 186, 70, 1)
        put(a, held - hold, 5.6, 13.2, 40, 40, 0)
      }
      if (grab > 0.01) R ? put(a, grab, S.mx - 8 + 0.1, S.my + 0.5, 150, 62, 1) : put(a, grab, 3.8, 14.2, 20, 30, 0)
      if (D > 0) lay(a, D, M.hands[h])
      solve(h, a, R ? 1 : -1, typing, hold, dt)
    }

    // -- a light drifts by; she catches it, and it goes pop
    if (an === "catch") {
      if (A < 2.65) {
        S.mx = 14.6 + 1.3 * Math.sin(A * 2.1) - 0.4 * A
        S.my = mix(-2.5, 6.8, ease(A / 2.5))
        if (now > S.sparkAt) { S.sparkAt = now + 0.14; emit(S.mx, S.my, 0, 0.5, 0.5, 0.7) }
      } else if (!S.popped) { S.popped = true; burst(S.mx, S.my, 8, 4.5) }
    } else S.popped = false
    catchW = an === "catch" && A < 2.65 ? ramp(0, 0.4, A) : 0

    // -- the three behind just hang, sway, trail, and hold the keyboard when there is one
    for (var i = 0; i < 3; i++) {
      var e = i - 1, ph = now * (1.0 + 0.13 * i) - i * 1.7
      var tx3 = 8 + e * 2.3 + 0.75 * Math.sin(ph) + (X - P[0]) * 0.5 + P[0], ty3 = (i === 1 ? 17.6 : 16.5) + 0.3 * Math.cos(ph) + (Y - P[1]) * 0.6 + P[1]
      var ta = e * 12 + 26 * Math.sin(ph - 0.9)
      if (think > 0.01 && i === 0) { tx3 += think * (-1.2 + 0.9 * Math.cos(now * 4.4)); ty3 += think * (-0.9 + 0.7 * Math.sin(now * 4.4)); ta -= 40 * think }
      if (typing > 0.01) {
        tx3 = mix(tx3, 8 + e * 5.6 + 0.12 * Math.sin(ph), typing); ty3 = mix(ty3, i === 1 ? 15.6 : 16.6 + keysY + e * keysRoll * 0.1, typing)
        ta = mix(ta, i === 1 ? ta : -e * 35, typing)
        if (i !== 1 && rush > 0.01) {                     // in a rush these two let go of the keyboard and type along
          var kt = typeHand(i ? 3 : 2, 0)
          tx3 = mix(tx3, kt[0], rush); ty3 = mix(ty3, kt[1], rush); ta = mix(ta, e * 8, rush)
        }
      }
      if (sl > 0.01) { tx3 = mix(tx3, 8 + (i === 1 ? 1.0 : e * 4.2), sl); ty3 = mix(ty3, i === 1 ? 16.6 : 15.9, sl); ta = mix(ta, i === 1 ? 50 : e * 75, sl) }
      if (sorry > 0.01) { tx3 = mix(tx3, 8 + e * 1.3 + 0.2 * Math.sin(ph), sorry) }
      if (hw > 0.01) tx3 += e * 1.6 * hw * Math.sin(now * 9)
      if (held > 0.01) {                                  // picked up: little legs paddle
        var kick = held * (1 - stream) * Math.sin(now * 8.5 + i * 2.1)
        tx3 += 1.0 * kick; ty3 -= 0.5 * held * (1 - stream) * (1 + Math.cos(now * 8.5 + i * 2.1)); ta += 28 * kick
      }
      if (S.rr !== 0) {                                   // dancing: they turn with her
        var ox = tx3 - 8 - X, oy = ty3 - 8 - Y, cs = Math.cos(S.rr), sn = Math.sin(S.rr)
        tx3 = 8 + X + ox * cs - oy * sn; ty3 = 8 + Y + ox * sn + oy * cs
      }
      var tl = S.tail[i]
      // The long axis resists compression. Let the outer two fan on a dive.
      var drag = 1.5 - 0.10 * Math.abs(e)
      tl[0] -= S.cx * drag * dt
      tl[1] -= S.cy * 0.66 * dt
      tx3 += e * 1.6 * ramp(5, 28, S.cy)
      spring(tl, tx3, ty3, 5 * D + (i === 1 ? 8.5 - 0.5 * stream : mix(8.5 + (i ? 0.4 : 0.9) * stream, 42, rush)), mix(0.45, 0.8, i === 1 ? 0 : rush), dt)
      ta = ta * 0.0174533 - S.rr
      if (S.limb === 2 + i) { if (dragging) pin(tl, dt); ta = mix(ta, heldAngle(2 + i, tl), S.grab) }
      curve(2 + i, 8 + e * 1.7, 9.4, tl[0], tl[1], ta, e * 0.25 + (typing + sl) * e * 0.55 - S.rr, i === 1 ? 8.0 : 7.2, 5 * D + (i === 1 ? 9 : mix(9, 26, rush)), dt)
      if (i !== 1) S.also[i ? 1 : 0] = rush
    }

    // -- the keyboard gives under each key; sparks fly; keys cool down
    S.keysV += (-keysY * 320 - 15 * S.keysV) * dt; keysY += S.keysV * dt
    S.rollV += (-keysRoll * 240 - 13 * S.rollV) * dt; keysRoll += S.rollV * dt
    for (i = 0; i < 8; i++) if (keyHits[i].z < 1) keyHits[i].z += dt
    hitL = near(hitL, 0, 13, dt); hitR = near(hitR, 0, 13, dt)
    for (i = 0; i < motes.count; i++) {
      var m = motes.itemAt(i)
      if (!m || m.age >= m.life) continue
      m.sx -= S.wx * dt; m.sy -= S.wy * dt               // a spark stays where it was on the screen
      if (m.home) {                                       // from the keys up into her bell
        var hx = m.sx < 8 ? 3.4 : 12.6, pull = 90 * m.age
        m.vx += (hx + X - m.sx) * pull * dt; m.vy += (8.4 + Y - m.sy) * pull * dt
      }
      m.age += dt; m.vx *= 1 - 1.8 * dt; m.vy *= 1 - 1.8 * dt; m.sx += m.vx * dt; m.sy += m.vy * dt
    }
    if (moving && fast > 40 && now > S.trailAt) {
      S.trailAt = now + 0.045
      emit(8 + X + (random() - 0.5) * 7, 10 + Y + random() * 4, 0, 0.6, 0.55 + random() * 0.35, 0.8 + random() * 0.8)
    }
    if (dancing && fast > 20 && now > S.trailAt) {
      S.trailAt = now + 0.09
      emit(8 + X + (random() - 0.5) * 6, 11 + Y + random() * 4, 0, 0.6, 0.7 + random() * 0.4, 0.8 + random() * 0.8)
    }
    weigh = sway
    cover = 0.3 + 0.27 * typing * (1 - wind)
    sway3 = near(sway3, 1 - 0.6 * typing - 0.5 * sl - 0.4 * sorry + 0.6 * hw + 0.4 * D, 6, dt)
    orbit = now * 1.5
  }
  property real catchW: 0
  function bellTiltFor(hear, think, ask, sway, now) { return -3 * hear + 2 * think * Math.sin(now * 0.9 - 1.2) - 3 * ask * sway + 0.8 * Math.sin(now * 0.8 - 1.4) }

  function put(a, w, x, y, ang, out, front) {
    a[0] += w * x; a[1] += w * y; a[2] += w * ang; a[3] += w * out; a[4] += w * front; a[5] += w
  }
  // The screen moved under a part: it stays where it was, and its spring brings it after her.
  function carry(v, much, dt) { v[0] -= s.cx * much * dt; v[1] -= s.cy * much * dt }
  function along(v, t) {
    var z = 1 - t, A = z * z * z, B = 3 * z * z * t, C = 3 * z * t * t, D = t * t * t
    return [A * v[0] + B * v[2] + C * v[4] + D * v[6], A * v[1] + B * v[3] + C * v[5] + D * v[7]]
  }
  // Held by a tentacle, her body keeps about that far from the pointer: never on top of it, never at the end of a long string.
  function leash(X, Y, dt) {
    var S = s, W = S.leash, tx = 0, ty = 0
    if (dragging && S.limb >= 0) {
      var i = S.limb, root = onBody(i < 2 ? (i ? 2.5 : -2.5) : (i - 3) * 1.7, 1.3)
      var dx = root[0] - bodyX + X - grabX, dy = root[1] - bodyY + Y - grabY, d = Math.hypot(dx, dy)
      if (d < 0.6) { dx += i === 1 || i === 4 ? -0.6 : 0.6; d = Math.hypot(dx, dy) }
      var to = Math.max(S.reach * 0.9, Math.min(S.reach * 1.5, d)) - d
      tx = dx / Math.max(0.1, d) * to; ty = dy / Math.max(0.1, d) * to
    }
    W[0] = near(W[0], tx, dragging ? 20 : 9, dt); W[1] = near(W[1], ty, dragging ? 20 : 9, dt)
  }
  // The held one does nothing else: which way its end points, straight from her or hanging from the pointer.
  function heldAngle(i, v) {
    var S = s, c0 = S.curves[i]
    return S.limbT === 1 && c0 ? Math.atan2(grabX - c0[0], grabY - c0[1]) : Math.atan2(v[0] - grabX, v[1] - grabY)
  }
  // Held by its tip, the tip is at the pointer. Held further up, the rest hangs from there and swings.
  function pin(v, dt) {
    var S = s
    if (S.limbT === 1) { v[0] = mix(v[0], grabX, S.grab); v[1] = mix(v[1], grabY, S.grab); v[2] = v[3] = 0; return }
    var pullTo = 110 * S.grab * dt
    v[2] += (grabX + 0.5 * Math.sin(S.now * 5) - v[0]) * pullTo; v[3] += (grabY + S.rest - v[1]) * pullTo
    var dx = v[0] - grabX, dy = v[1] - grabY, d = Math.max(0.01, Math.hypot(dx, dy)), to = mix(d, Math.max(S.rest * 0.8, Math.min(S.rest * 1.25, d)), S.grab)
    var c0 = S.curves[S.limb], ux = grabX - c0[0], uy = grabY - c0[1], ul = Math.max(0.01, Math.hypot(ux, uy)), on = (dx * ux + dy * uy) / ul / d
    if (on < 0.3) { dx += ux / ul * d * (0.3 - on) * S.grab; dy += uy / ul * d * (0.3 - on) * S.grab; d = Math.max(0.01, Math.hypot(dx, dy)) }   // it never folds back over itself
    v[0] = grabX + dx * to / d; v[1] = grabY + dy * to / d
  }
  // A point on the body (from its middle) as it lies on the stage now: tilted, then stretched the way she is pulled.
  function onBody(ox, oy) {
    var r = bodyTilt * 0.0174533, x = ox * Math.cos(r) - oy * Math.sin(r), y = ox * Math.sin(r) + oy * Math.cos(r)
    var a = pullA * 0.0174533, dx = -Math.sin(a), dy = Math.cos(a), more = (x * dx + y * dy) * 1.6 * pullK, thin = 1 - 0.6 * pullK
    return [8 + bodyX + x * thin + dx * more, 8 + bodyY + y * thin + dy * more]
  }
  // Where a spot of the painted bell (units from its top middle) is on the body, bent as bell.vert bends it.
  function bellBend(x, y) {
    var f = x / 6.7, k = Math.pow(Math.max(0, y / 9.78), 1.7)
    return [x * (1 + flare * (0.24 * k - 0.03)) + hemX * k * k + turnX * 0.75 * (1 - f * f) * k,
            y * (1 - flare * 0.085) + hemY * k * (0.35 + 0.65 * f * f) - k * (liftL * ramp(0.1, 1, -f) + liftR * ramp(0.1, 1, f))]
  }
  function bellAt(x, y) {
    var p = bellBend(x, y), r = bellTilt * 0.0174533, dy = p[1] - 4
    return [p[0] * Math.cos(r) - dy * Math.sin(r), p[0] * Math.sin(r) + dy * Math.cos(r) + 4 - 7.7 + bellY]
  }
  // The jelly under the pointer stays under the pointer; let go, it snaps back and jiggles.
  function holdJelly(dt) {
    var S = s, J = S.jelly
    if (dragging && S.limb < 0) {
      S.grip = bellAt(S.spot[0], S.spot[1])
      var p = onBody(S.grip[0], S.grip[1]), dx = grabX - p[0], dy = grabY - p[1], d = Math.hypot(dx, dy), k = d > 0.01 ? 3.7 * (1 - Math.exp(-d / 3.7)) / d : 0
      var ox = J[0], oy = J[1]
      J[0] = near(J[0], dx * k, 40, dt); J[1] = near(J[1], dy * k, 40, dt)
      J[2] = Math.max(-40, Math.min(40, (J[0] - ox) / dt)); J[3] = Math.max(-40, Math.min(40, (J[1] - oy) / dt))
    } else spring(J, 0, 0, 24, 0.16, dt)
    var r = -(bodyTilt + bellTilt) * 0.0174533, cs = Math.cos(r), sn = Math.sin(r)
    var b = bellBend(S.spot[0], S.spot[1])
    grabAt = Qt.vector2d(b[0], b[1])
    grabPull = Qt.vector2d(J[0] * cs - J[1] * sn, J[0] * sn + J[1] * cs)
  }
  // A hand: spring its tip to where the moods want it, then lay the arm to it.
  function solve(h, a, side, typing, hold, dt) {
    var S = s, n = 1 / Math.max(0.001, a[5]), v = S.hand[h]
    var gx = side * a[0] * n, gy = a[1] * n - 8, r = mix(s.rr, bodyTilt * 0.0174533, s.held)
    var mine = S.limb === h ? S.grab : 0, free = 1 - mine
    carry(v, 1.3 * (1 - hold * free), dt)
    spring(v, mix(8 + gx * Math.cos(r) - gy * Math.sin(r) + S.pull[0] + S.swing[0] + S.leash[0] + S.along[0], grabX, mine), mix(8 + gx * Math.sin(r) + gy * Math.cos(r) + S.pull[1] + S.swing[1] + S.leash[1] + S.along[1], grabY + S.rest, mine),
           mix(mix(mix(mix(15, 22, dw), 44, typing), 26, hold), 9, mine), mix(0.56, 0.8, typing), dt)
    if (dragging && S.limb === h) pin(v, dt)
    S.front[h] = near(S.front[h], a[4] * n > 0.45 ? 1 : 0, 16, dt)
    var out = mix(a[3] * n, 26, mine), ang = side * a[2] * n * 0.0174533 - s.rr
    if (mine > 0.01) ang = mix(ang, heldAngle(h, v), mine)
    var up = ramp(55, 80, out)                       // a raised arm starts higher, at her side
    curve(h, 8 + side * (2.5 + 1.3 * up), 9.3 - 0.6 * up, v[0], v[1], ang, side * out * 0.0174533 - s.rr, 7.4, mix(17, 28, typing) + 4 * dw, dt)
  }
  // Lay a tentacle of a given length from its root (on the body) to its tip; the middle follows late.
  function curve(i, rx, ry, tx, ty, tipA, outA, len, w, dt) {
    var S = s, root = onBody(rx - 8, ry - 8), ax = root[0], ay = root[1]
    var ux = Math.sin(outA), uy = Math.cos(outA), vx = Math.sin(tipA), vy = Math.cos(tipA)
    // jelly: an arm that reaches a short way is shorter, so it bows instead of folding
    var chord = Math.sqrt((tx - ax) * (tx - ax) + (ty - ay) * (ty - ay))
    len = Math.min(len, Math.max(chord * 1.2, len * 0.5))
    if (S.stream > 0.02 && !(i < 2 && S.front[i] > 0.5)) {       // in the stream the tips point back the way she came
      var fl = S.stream * S.stream * 2, sp = Math.max(1, Math.hypot(S.cx, S.cy))
      tipA = Math.atan2(vx - S.cx / sp * fl, vy - S.cy / sp * fl)
    }
    // and its tip never doubles back on itself
    var way = Math.atan2(tx - ax, ty - ay), off = Math.atan2(Math.sin(tipA - way), Math.cos(tipA - way))
    tipA = way + Math.max(-1.05, Math.min(1.05, off))
    vx = Math.sin(tipA); vy = Math.cos(tipA)
    var k = len * 0.34, bx, by, cx, cy
    for (var n = 0; n < 3; n++) {
      bx = ax + ux * k; by = ay + uy * k; cx = tx - vx * k * 0.8; cy = ty - vy * k * 0.8
      if (n === 2) break
      var L = 0, qx = ax, qy = ay
      for (var j = 1; j <= 6; j++) {
        var t = j / 6, z = 1 - t, A = z * z * z, B = 3 * z * z * t, C = 3 * z * t * t, D = t * t * t
        var x = A * ax + B * bx + C * cx + D * tx, y = A * ay + B * by + C * cy + D * ty
        L += Math.sqrt((x - qx) * (x - qx) + (y - qy) * (y - qy)); qx = x; qy = y
      }
      k = Math.max(len * 0.2, Math.min(len * 0.5, k * (1 + 1.2 * (len - L) / len)))
    }
    var m = S.bend[i]
    if (!m) m = S.bend[i] = [[bx, by, 0, 0], [cx, cy, 0, 0]]
    carry(m[0], 0.5, dt)
    m[1][0] -= S.cx * dt
    m[1][1] -= S.cy * (i >= 2 ? 0.55 : 1) * dt
    spring(m[0], bx, by, w * 1.3, 0.7, dt)
    spring(m[1], cx, cy, w, 0.5, dt)
    // the last stretch never folds: its bend stays clear of the tip
    var ex = m[1][0] - tx, ey = m[1][1] - ty
    var wx = (ax - tx) / Math.max(0.01, chord), wy = (ay - ty) / Math.max(0.01, chord), slack = 0.2 * Math.min(len, chord) - ex * wx - ey * wy
    if (slack > 0) { ex += wx * slack; ey += wy * slack }            // nor does it swing out past the tip
    var el = Math.max(0.01, Math.sqrt(ex * ex + ey * ey)), far = Math.max(1, len * 0.33 / el)
    var v = S.curves[i] = [ax, ay, m[0][0], m[0][1], tx + ex * far, ty + ey * far, tx, ty]
    if (S.limb === i && S.limbT < 1 && S.grab > 0.01) {              // and passes under the pointer where it is held
      var r1 = Math.hypot(ax - grabX, ay - grabY), r2 = Math.hypot(tx - grabX, ty - grabY)
      var h = S.limbH = mix(S.limbT, Math.max(0.35, Math.min(0.9, r1 / Math.max(0.1, r1 + r2))), S.grab)
      var B2 = 3 * (1 - h) * (1 - h) * h, C2 = 3 * (1 - h) * h * h, p = along(v, h), g = S.grab / (B2 * B2 + C2 * C2)
      var mx = (grabX - p[0]) * g, my = (grabY - p[1]) * g
      v[2] += mx * B2; v[3] += my * B2; v[4] += mx * C2; v[5] += my * C2
    }
  }
  function pose() {
    if (keysW > 0.02) {
      keys.k0 = keyHits[0]; keys.k1 = keyHits[1]; keys.k2 = keyHits[2]; keys.k3 = keyHits[3]
      keys.k4 = keyHits[4]; keys.k5 = keyHits[5]; keys.k6 = keyHits[6]; keys.k7 = keyHits[7]
    }
    const drift = 1.2 * followX, dy = followY - 0.4 * landing, curl = 0.18 * landing
    for (var i = 0; i < 5; i++) {
      var v = s.curves[i]
      if (!v) return
      const dx = drift + (8 - v[6]) * curl
      var ab = Qt.vector4d(v[0], v[1], v[2], v[3]), cd = Qt.vector4d(v[4] + dx, v[5] + dy, v[6] + dx, v[7] + dy)
      var arm = i === 0 ? handL : i === 1 ? handR : i === 2 ? tail0 : i === 3 ? tail1 : tail2
      arm.ab = ab; arm.cd = cd
      if (i < 2) {
        var o = orbs.itemAt(i)
        if (o) { o.hx = cd.z; o.hy = cd.w }
        var f = i === 0 ? frontL : frontR; f.ab = ab; f.cd = cd; f.opacity = s.front[i] > 0.02 ? s.front[i] : 0
      } else if (i !== 3) {
        var g = i === 2 ? front0 : front2; g.ab = ab; g.cd = cd; g.opacity = s.also[i === 2 ? 0 : 1]
      }
    }
  }

  // ---- the parts ------------------------------------------------------------------------------
  component Picture: Image { visible: false; mipmap: true; asynchronous: false }
  Picture { id: bellArt; source: "art/bell.png" }
  Picture { id: backArt; source: "art/bell-back.png" }
  Picture { id: headArt; source: "art/head.png" }
  Picture { id: armArt; source: "art/arm.png" }
  Picture { id: keysArt; source: "art/keys.png" }

  component Bell: ShaderEffect {
    property Item source: bellArt
    property real depth: 1
    readonly property real phase: c.t * 2.2
    readonly property real flare: c.flare
    readonly property real dragX: c.hemX
    readonly property real dragY: c.hemY
    readonly property real turn: c.turnX
    readonly property real liftL: c.liftL
    readonly property real liftR: c.liftR
    readonly property real ripple: c.ripple
    readonly property real glow: c.light
    readonly property real wave: Math.min(1, (c.wListen + c.wSpeak) * c.lv + c.puff)
    readonly property real rim: c.rim
    readonly property real grey: c.off ? 1 : 0
    readonly property vector2d size: Qt.vector2d(13.4, 9.78)
    readonly property vector2d grab: c.grabAt
    readonly property vector2d pull: c.grabPull
    readonly property real u: c.u
    x: 1.3 * c.u
    y: (0.3 + c.bellY) * c.u
    width: 13.4 * c.u
    height: 9.78 * c.u
    transform: Rotation { origin.x: 6.7 * c.u; origin.y: 4 * c.u; angle: c.bellTilt }
    mesh: GridMesh { resolution: Qt.size(26, 18) }
    vertexShader: "bell.vert.qsb"
    fragmentShader: "bell.frag.qsb"
  }
  component Body: Item {
    width: 16 * c.u
    height: 19 * c.u
    transform: [
      Scale { origin.x: 8 * c.u; origin.y: 9 * c.u; xScale: 1 - c.stretch * 0.7; yScale: 1 + c.stretch },
      Rotation { origin.x: 8 * c.u; origin.y: 8 * c.u; angle: c.bodyTilt },
      Rotation { origin.x: 8 * c.u; origin.y: 8 * c.u; angle: -c.pullA },
      Scale { origin.x: 8 * c.u; origin.y: 8 * c.u; xScale: 1 - 0.6 * c.pullK; yScale: 1 + c.pullK },
      Rotation { origin.x: 8 * c.u; origin.y: 8 * c.u; angle: c.pullA },
      Translate { x: c.bodyX * c.u; y: c.bodyY * c.u }
    ]
  }
  component Mote: Image {
    source: "art/mote.png"
    mipmap: true
    property real size: 1
    width: size * 1.5 * c.u
    height: width
  }
  // thinking: lights circling her, behind and in front
  component Orbit: Repeater {
    property bool ahead: false
    model: 4
    Mote {
      required property int index
      readonly property real a: c.orbit + index * Math.PI / 2
      visible: c.wSway > 0.01 && (Math.sin(a) > 0) === ahead
      opacity: c.wSway * (0.85 + 0.15 * Math.sin(a))
      size: 1.0 + 0.45 * Math.sin(a) + 0.2 * Math.sin(c.orbit * 3 + index)
      x: (8 + 7.8 * Math.cos(a) + c.bodyX) * c.u - width / 2
      y: (3.2 + 1.5 * Math.sin(a) - 1.6 * Math.cos(a) * 0.5 + 0.4 * Math.sin(a * 2 + index) + c.bodyY) * c.u - height / 2
    }
  }

  Item {
    id: stage
    x: c.padX * c.u
    y: c.padTop * c.u
    width: 16 * c.u
    height: 19 * c.u

    Orbit { }

    Body { Bell { source: backArt; depth: -1 } }

    Tentacle { id: tail1; m: c; source: armArt; wave: 0.22 * c.sway3; phase: c.t * 2.6 + 1.3; shade: 0.30; thick: 1.25; glow: c.handLight * 0.4 }
    Tentacle { id: tail0; m: c; source: armArt; wave: 0.22 * c.sway3; phase: c.t * 2.6 + 0; shade: 0.18; thick: 1.32; glow: c.handLight * 0.5 }
    Tentacle { id: tail2; m: c; source: armArt; wave: 0.22 * c.sway3; phase: c.t * 2.6 + 2.4; shade: 0.18; thick: 1.32; glow: c.handLight * 0.5 }
    Tentacle { id: handL; m: c; source: armArt; wave: 0.12 * c.sway3; phase: c.t * 2.6 + 3.1; thick: 1.42 + 0.3 * c.hitL; glow: c.handLight + 0.8 * c.hitL }
    Tentacle { id: handR; m: c; source: armArt; wave: 0.12 * c.sway3; phase: c.t * 2.6 + 0.6; thick: 1.42 + 0.3 * c.hitR; glow: c.handLight + 0.8 * c.hitR }

    Body {
      ShaderEffect {
        readonly property Item source: headArt
        readonly property vector2d size: Qt.vector2d(8.8, 6.44)
        readonly property vector2d turn: Qt.vector2d(c.turnX, c.turnY)
        readonly property vector2d look: Qt.vector2d(c.eyeX, c.eyeY)
        readonly property vector2d open: c.eyeOpen
        readonly property real wide: c.reacting ? c.surprise : Math.max(c.ready, c.wideE)
        readonly property real happy: c.eyeHappy
        readonly property real sad: c.sadE
        readonly property real mouth: c.mouthO
        readonly property real mouthW: c.mouthW
        readonly property real smile: c.smile
        readonly property real blush: c.blush
        readonly property real glow: c.light
        readonly property real grey: c.off ? 1 : 0
        readonly property real px: c.px
        x: (3.6 + c.headX) * c.u
        y: (4.35 + c.headY) * c.u
        width: size.x * c.u
        height: size.y * c.u
        rotation: c.headRoll
        fragmentShader: "face.frag.qsb"
      }
      Bell { }
    }

    // the keyboard
    ShaderEffect {
      id: keys
      readonly property Item source: keysArt
      readonly property vector2d size: Qt.vector2d(14, 6.4)
      readonly property vector4d board: Qt.vector4d(7, 0.9, 9.5, 12.1)      // as in keyAt()
      readonly property real deep: 3.5
      readonly property real px: c.px * 1.4
      readonly property real lod: Math.max(0, Math.log(480 / (11 * c.u * Screen.devicePixelRatio)) / Math.LN2)
      readonly property real glow: 0.5 + c.handLight
      property vector4d k0
      property vector4d k1
      property vector4d k2
      property vector4d k3
      property vector4d k4
      property vector4d k5
      property vector4d k6
      property vector4d k7
      visible: c.keysW > 0.02
      opacity: Math.min(1, c.keysW * 1.5)
      x: 1 * c.u
      y: (12.5 + c.keysY + 1.2 * (1 - c.keysW)) * c.u
      width: 14 * c.u
      height: 6.4 * c.u
      rotation: c.keysRoll
      scale: 0.55 + 0.45 * c.keysW
      fragmentShader: "keys.frag.qsb"
    }

    // listening: sound on its way to her ear
    ShaderEffect {
      property real phase: c.t * 1.5
      property real level: c.lv
      readonly property real px: c.px / 5.4
      visible: c.wListen > 0.01
      opacity: c.wListen
      x: (14.4 + c.bodyX) * c.u
      y: (1.4 + c.bodyY) * c.u
      width: 5.4 * c.u
      height: 8.64 * c.u
      rotation: -14
      transformOrigin: Item.Left
      fragmentShader: "sound.frag.qsb"
    }

    // a click
    Rectangle {
      id: ring
      property real age: 1
      property real rx: 0
      property real ry: 0
      visible: c.mouseW > 0.1 && age < 0.45
      width: (1 + age * 8) * c.u
      height: width
      radius: width / 2
      x: rx * c.u - width / 2
      y: ry * c.u - height / 2
      color: "transparent"
      border.color: c.gold
      border.width: Math.max(1, 0.25 * c.u)
      opacity: c.mouseW * Math.max(0, 1 - age / 0.45)
      antialiasing: true
    }
    // hands reaching in front of her face or bell
    Tentacle { id: frontL; m: c; source: armArt; wave: 0.12 * c.sway3; phase: c.t * 2.6 + 3.1; thick: 1.42 + 0.3 * c.hitL; glow: c.handLight + 0.8 * c.hitL; from: c.cover; visible: opacity > 0 }
    Tentacle { id: frontR; m: c; source: armArt; wave: 0.12 * c.sway3; phase: c.t * 2.6 + 0.6; thick: 1.42 + 0.3 * c.hitR; glow: c.handLight + 0.8 * c.hitR; from: c.cover; visible: opacity > 0 }

    Tentacle { id: front0; m: c; source: armArt; wave: 0.22 * c.sway3; phase: c.t * 2.6 + 0; shade: 0.18; thick: 1.32; glow: c.handLight; from: 0.5; visible: opacity > 0; opacity: 0 }
    Tentacle { id: front2; m: c; source: armArt; wave: 0.22 * c.sway3; phase: c.t * 2.6 + 2.4; shade: 0.18; thick: 1.32; glow: c.handLight; from: 0.5; visible: opacity > 0; opacity: 0 }

    Pointer {
      m: c
      ink: "#241a3d"
      visible: c.mouseW > 0.02
      opacity: c.mouseW
      x: c.pointX * c.u
      y: c.pointY * c.u
      scale: 1 - 0.2 * c.click
      transformOrigin: Item.TopLeft
    }

    // yes or no: one light over each hand, the heavier one brighter
    Repeater {
      id: orbs
      model: 2
      Mote {
        required property int index
        property real hx: 0
        property real hy: 0
        readonly property real side: index ? 1 : -1
        visible: c.asking > 0.01
        opacity: c.asking
        size: 2.6 + 0.9 * c.weigh * side
        x: (hx + 0.35 * side) * c.u - width / 2
        y: (hy - 1.5 + 0.15 * c.osc(1.1, index * 0.4)) * c.u - height / 2
      }
    }

    Orbit { ahead: true }

    Mote {
      visible: c.catchW > 0.01
      opacity: c.catchW
      size: 1.9
      x: (c.s.mx || 0) * c.u - width / 2 + 0 * c.t
      y: (c.s.my || 0) * c.u - height / 2 + 0 * c.t
    }
    Repeater {
      id: motes
      model: 20
      Mote {
        property real sx: 0
        property real sy: 0
        property real vx: 0
        property real vy: 0
        property real age: 1
        property real life: 0.5
        property bool home: false
        visible: age < life
        opacity: Math.min(1, 4 * (1 - age / life))
        scale: 0.25 + 0.75 * Math.min(1, 1.6 * (1 - age / life))
        x: sx * c.u - width / 2
        y: sy * c.u - height / 2
      }
    }

    Text {
      visible: c.asking > 0.01
      opacity: c.asking
      text: "?"
      color: c.gold
      font.family: Qt.platform.os === "osx" ? "Menlo" : "monospace"
      font.bold: true
      font.pixelSize: c.u * 3.6
      x: (8 + c.bodyX) * c.u - width / 2
      y: (-4.0 + c.osc(0.7) * 0.3 + c.bodyY) * c.u
      rotation: 9 * c.weigh
    }

    Zzz { m: c; color: c.gold; x: 13.4 * c.u; y: 2.6 * c.u }

    Item {
      id: hit
      x: 1 * c.u
      y: 0.5 * c.u
      width: 14.5 * c.u
      height: 17.5 * c.u
    }
  }
}
