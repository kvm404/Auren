import QtQuick
import "../../motion.js" as Motion

// What every mascot shares: the contract with shell.qml and the bar plugin, the clock, mood weights,
// one-off moves (poke, cheer), blinking, glancing and where the eyes look. A mascot is a
// MascotBase plus its own drawing (see auren/, veyra/, neri/).
//
// The contract (shell.qml and the bar plugin rely on it):
//   in:  u, mood, level, jaw, lips, drowsy, asleep, sleepAnimation, mouse, awaiting, hovered, watching, pointerX/Y, off,
//        dragging, placeX/Y, grabX/Y (optional: for a mascot that reacts to being pulled around),
//        flying (includes spring), flung, speedX/Y, brace
//   out: implicitWidth/Height, padX/padTop (where the stage starts), hitbox (an Item placed in stage
//        coordinates, for the input mask), bubbleAnchorY, accent (the mascot's colour),
//        reach (how far it draws beyond its own size when it's pulled around)
//        dancing, and dancePlace(): where the dance has taken it (the host moves it there, or it dances on the spot)
//   fn:  poke(), cheer(), bump(hitX, hitY), finishThrow(), resetImpact(), dance() (false when it can't now), stopDance()
//
// Every pose is a sum of oscillators (driven by one clock, t) times mood weights that fade in and
// out, so moods blend into each other instead of jumping.
Item {
  id: c

  property real u: 6
  property string mood: "idle"      // starting, idle, listening, thinking, working, speaking, error
  property real level: 0            // mic or voice loudness, 0..1
  property real jaw: level          // the mouth saying what is heard: how open, 0..1
  property real lips: 0.5           // and round (0) to wide (1)
  property bool drowsy: false
  property bool asleep: false
  property bool sleepAnimation: true   // smooth breathing and drifting z's when faded or asleep (costs a bit of CPU)
  property bool mouse: false
  property bool awaiting: false
  property bool hovered: false
  property bool watching: false     // the pointer is moving somewhere on screen: the eyes follow it
  property real pointerX: 0.5       // the pointer relative to the body: 0..1 over it, beyond when outside
  property real pointerY: 0.5
  property bool off: false
  property bool dragging: false
  property real placeX: 0           // where it is on the screen, in units
  property real placeY: 0
  property real grabX: 0            // where the pointer holds it, in stage units
  property real grabY: 0
  property bool flying: false       // it moves across the screen with nobody holding it
  property bool flung: false
  property real brace: 0
  property real speedY: 0
  property real speedX: 0           // px a second while it does

  // set by each mascot
  property real padX: 4             // the stage (the character's own grid) starts at (padX, padTop) units
  property real padTop: 6
  property Item hitbox: null
  property real bubbleAnchorY: 0
  property real reach: 0            // units it can stretch past implicitWidth/Height: the Mac's window leaves that room
  property color accent: "#D77757"
  property bool extraLively: false  // a mascot's own one-off animation is running: keep the clock smooth

  // ---- mood weights (0..1, eased) ----------------------------------------------------
  property real wBreath: off ? 0 : (mood === "idle" || mood === "speaking" || mood === "starting" || mood === "error") ? 1 : 0.4
  property real wTall: mood === "listening" ? 1 : 0
  property real wListen: mood === "listening" ? 1 : 0
  property real wSway: mood === "thinking" ? 1 : 0
  property real wWork: mood === "working" ? 1 : 0
  property real wSpeak: mood === "speaking" ? 1 : 0
  property real wAsk: awaiting && mood === "idle" ? 1 : 0
  property real wSleep: asleep ? 1 : 0
  property real wError: mood === "error" ? 1 : 0
  Behavior on wBreath { NumberAnimation { duration: 400 } }
  Behavior on wTall { NumberAnimation { duration: 220; easing.type: Easing.OutBack } }
  Behavior on wListen { NumberAnimation { duration: 250 } }
  Behavior on wSway { NumberAnimation { duration: 350 } }
  Behavior on wWork { NumberAnimation { duration: 250 } }
  Behavior on wSpeak { NumberAnimation { duration: 250 } }
  Behavior on wAsk { NumberAnimation { duration: 400; easing.type: Easing.OutBack } }
  Behavior on wSleep { NumberAnimation { duration: 900 } }
  Behavior on wError { NumberAnimation { duration: 500; easing.type: Easing.InOutQuad } }

  // Flying it leans into its way.
  property real sway: 0             // degrees
  function leanInto(dt) {
    sway += (26 * Math.max(-0.8, Math.min(0.8, flying ? speedX / 1500 : 0)) - sway) * (1 - Math.exp(-9 * dt))
    if (!flying && Math.abs(sway) < 0.05) sway = 0
  }

  // Smoothed loudness: quick to rise, slower to fall, like a VU meter.
  property real lv: 0
  onLevelChanged: if (level > lv) lv = level

  // The mouth on its way to jaw and lips: quick enough to shut between syllables.
  property real jawNow: 0
  property real lipsNow: 0.5

  // ---- the clock -------------------------------------------------------------------------
  // Smooth (every frame) while auren is doing something, and always when sleepAnimation is on (the
  // mascot keeps breathing while faded and asleep). With it off: stepped at 10 fps for idle breathing,
  // stopped once faded or asleep, so a quiet mascot costs almost nothing.
  property real t: 0
  readonly property bool lively: !off && (mood !== "idle" || pokeAnim.running || extraLively || dancing || dw > 0
                                 || impacting || finishing || dizzy || flying || sway !== 0
                                 || wTall > 0.01 || wSway > 0.01 || wWork > 0.01 || wSpeak > 0.01 || wError > 0.01
                                 || wAsk > 0.01 && wAsk < 0.99)
  function tick(dt) {
    if (dancing || dw > 0) danceOn(dt)      // before t: what follows t (a mascot's own step) sees this moment of the dance
    if (finishing) finishAge = Math.min(0.36, finishAge + dt)
    if (impacting) {
      ageX = Math.min(0.28, ageX + dt)
      ageY = Math.min(0.28, ageY + dt)
    }
    if (dizzyAt >= 0 && t + dt >= dizzyAt + 1.6) dizzyAt = -1
    t += dt
    leanInto(dt)
    lv = Math.max(level, lv - dt * 2.2)
    jawNow += (jaw - jawNow) * (1 - Math.exp(-45 * dt))
    lipsNow += (lips - lipsNow) * (1 - Math.exp(-16 * dt))
  }
  FrameAnimation { running: c.lively || (c.sleepAnimation && !c.off); onTriggered: c.tick(frameTime) }
  Timer {
    running: !c.lively && !c.sleepAnimation && !c.off && (!c.drowsy || c.awaiting) && !c.asleep
    interval: 100
    repeat: true
    onTriggered: c.tick(0.1)
  }
  function osc(hz, phase) { return Math.sin(2 * Math.PI * (t * hz + (phase || 0))) }
  function pulse(hz, phase) { return 0.5 + 0.5 * osc(hz, phase) }
  function mix(a, b, w) { return a + (b - a) * w }

  // ---- one-off moves -----------------------------------------------------------------------
  property real hopA: 0        // in u
  property real squashA: 0     // + = squashed
  property bool happy: false

  function poke() {
    if (off || dancing) return
    pokeAnim.restart()
    if (mood !== "error") happyTimer.restart()      // no smile on top of the sorry face
  }
  function cheer() { happyTimer.interval = 1100; happyTimer.restart() }
  // It has said its piece. After a question it waits for the answer instead (awaiting arrives with the mood).
  function spoken() { if (mood === "idle" && !awaiting && !dancing) cheer() }

  // One hit per reflection, including corners. Only the drawing moves, never the input mask.
  property real ageX: 0.28
  property real ageY: 0.28
  readonly property real impactTime: Math.min(ageX, ageY)
  readonly property bool impacting: impactTime < 0.28
  property real hitX: 0
  property real hitY: 0
  property bool alternate: false
  property int hardHits: 0
  property real dizzyAt: -1
  readonly property bool canReact: !off && !asleep && !awaiting && mood !== "error"
  readonly property bool dizzy: dizzyAt >= 0 && canReact && t >= dizzyAt

  property real finishAge: 0.36
  readonly property bool finishing: finishAge < 0.36
  readonly property real landing: finishing && canReact ? Math.sin(Math.PI * finishAge / 0.36) : 0
  function finishThrow() { if (!off) finishAge = 0 }

  property point contact: Qt.point(0, 0)
  property bool graze: false
  function resetImpact() {
    finishAge = 0.36
    contact = Qt.point(0, 0)
    graze = false
    ageX = ageY = 0.28
    hardHits = 0
    dizzyAt = -1
    hitX = hitY = 0
  }
  onOffChanged: if (off) resetImpact()
  function bump(xSpeed, ySpeed) {
    const normal = Math.max(Math.abs(xSpeed), Math.abs(ySpeed))
    const tangent = xSpeed && ySpeed ? 0 : Math.abs(xSpeed ? speedY : speedX)
    const glancing = normal < 600 && tangent > 2 * normal
    if (off || !Motion.noticeable(normal, tangent) || (glancing && reacting)) return
    contact = Qt.point(Math.sign(xSpeed), Math.sign(ySpeed))
    graze = glancing
    // Keep both pivots through the overlap so expansion doesn't snap back at expiry.
    if (xSpeed || ageX >= 0.28) hitX = xSpeed
    if (ySpeed || ageY >= 0.28) hitY = ySpeed
    if (xSpeed) ageX = 0
    if (ySpeed) ageY = 0
    if (!graze) alternate = !alternate
    if (normal >= 900) {
      hardHits++
      if (hardHits === 2) dizzyAt = t + 0.1
    }
  }

  function smoothStep(x) {
    x = Math.max(0, Math.min(1, x))
    return x * x * (3 - 2 * x)
  }
  property real reboundAt: 0.1
  property real rebound: 0.35
  function wave(age) {
    const back = reboundAt + (0.28 - reboundAt) * 0.47
    const echo = rebound * 0.34
    if (age < reboundAt) return mix(1, -rebound, smoothStep(age / reboundAt))
    if (age < back) return mix(-rebound, echo, smoothStep((age - reboundAt) / (back - reboundAt)))
    return echo * smoothStep((0.28 - age) / (0.28 - back))
  }

  // Loose parts keep moving into the wall, then swing back once.
  function follow(age, speed) {
    if (!canReact || age >= 0.28) return 0
    const phase = age / 0.28
    return Math.max(-1, Math.min(1, speed / 2200)) * Math.sin(2 * Math.PI * phase) * (1 - phase)
  }
  readonly property real followX: follow(ageX, hitX)
  readonly property real followY: follow(ageY, hitY)
  readonly property real speed: flung && !off ? Math.hypot(speedX, speedY) : 0
  readonly property real ready: speed && canReact ? smoothStep(brace) * smoothStep(impactTime / 0.28) : 0
  readonly property real elongation: 0.08 * smoothStep(speed / 3000) * (1 - ready) * smoothStep(impactTime / 0.28)
  readonly property real heading: elongation ? Math.atan2(speedY, speedX) * 180 / Math.PI : 0
  readonly property real centerX: hitbox ? padX * u + hitbox.x + hitbox.width / 2 : 0
  readonly property real centerY: hitbox ? padTop * u + hitbox.y + hitbox.height / 2 : 0
  readonly property real impactWave: wave(impactTime)
  readonly property real squashX: wave(ageX) * Math.min(0.25, Math.abs(hitX) / 10000)
  readonly property real squashY: wave(ageY) * Math.min(0.25, Math.abs(hitY) / 10000)
  transform: [
    Scale {
      origin.x: c.centerX + (c.hitbox ? c.hitbox.width * Math.sign(c.hitX) / 2 : 0)
      origin.y: c.centerY + (c.hitbox ? c.hitbox.height * Math.sign(c.hitY) / 2 : 0)
      xScale: c.hitX ? 1 - c.squashX : 1 + 0.35 * c.squashY
      yScale: c.hitY ? 1 - c.squashY : 1 + 0.35 * c.squashX
    },
    Rotation { origin.x: c.centerX; origin.y: c.centerY; angle: -c.heading },
    Scale {
      origin.x: c.centerX; origin.y: c.centerY
      xScale: 1 + c.elongation - 0.02 * c.ready
      yScale: 1 - 0.02 * c.ready
    },
    Rotation { origin.x: c.centerX; origin.y: c.centerY; angle: c.heading }
  ]

  readonly property bool reacting: impacting && canReact && !graze
  readonly property real flinch: graze && canReact ? smoothStep((0.11 - impactTime) / 0.065) : 0
  function lidBlink(side, normal) {
    if (!flinch) return normal
    return mix(normal, contact.y ? 0.5 : contact.x === side ? 0.9 : 0, flinch)
  }
  readonly property bool squint: reacting && impactTime < (alternate ? 0.06 : 0.07)
  readonly property real surprise: reacting && !squint ? (alternate ? 1 : 0.91) * smoothStep((0.28 - impactTime) / 0.1) : 0
  readonly property real eyeBlink: reacting ? (alternate ? 0 : 0.09) : ready ? 0 : blink
  Timer { id: happyTimer; interval: 1300; onRunningChanged: c.happy = running }

  SequentialAnimation {
    id: pokeAnim
    NumberAnimation { target: c; property: "squashA"; to: 0.55; duration: 90; easing.type: Easing.OutQuad }
    ParallelAnimation {
      NumberAnimation { target: c; property: "squashA"; to: -0.35; duration: 170; easing.type: Easing.OutQuad }
      NumberAnimation { target: c; property: "hopA"; to: 2.6; duration: 220; easing.type: Easing.OutQuad }
    }
    ParallelAnimation {
      NumberAnimation { target: c; property: "squashA"; to: 0; duration: 160 }
      NumberAnimation { target: c; property: "hopA"; to: 0; duration: 230; easing.type: Easing.InQuad }
    }
    NumberAnimation { target: c; property: "squashA"; to: 0.45; duration: 70; easing.type: Easing.OutQuad }
    NumberAnimation { target: c; property: "squashA"; to: 0; duration: 260; easing.type: Easing.OutBack }
  }

  // A little hop when a reply starts, a happy face when it ends. An error moves nothing: it's a quiet pose.
  property string lastMood: mood
  onMoodChanged: {
    if (mood === "speaking" && lastMood !== "speaking") pokeAnim.restart()
    if (lastMood === "speaking" && mood === "idle") Qt.callLater(spoken)
    if (lastMood === "starting" && mood === "idle") poke()
    if (mood === "error") happyTimer.stop()
    lastMood = mood
  }

  // ---- the dance -----------------------------------------------------------------------------
  // 40 beats at 120 a minute: a groove at home, a sweep across the screen, a turn over the top, the middle
  // of the floor, and back home for the last pose. Anything that needs the mascot (a request, a question,
  // being picked up) ends it at once. By default it hops and leans on the beat; a mascot with moves of its
  // own sets ownDance and reads beat and dw (how much of the dance there is, so it fades in and out).
  property bool dancing: false
  property bool ownDance: false
  property real danceT: 0
  property real dw: 0
  readonly property real beat: danceT * 2
  readonly property int danceBeats: 40
  readonly property real danceLean: dw * 9 * Math.sin(Math.PI * beat)     // in degrees, for the ones that hop
  readonly property bool canDance: mood === "idle" && !awaiting && !off && !dragging
  onCanDanceChanged: {
    if (canDance) return
    stopDance()
    if (off && dw > 0) dw = hopA = squashA = 0       // no clock to fade it out
  }

  function dance() {
    if (!canDance) return false
    if (dancing) return true
    pokeAnim.stop()
    happyTimer.stop()
    hopA = squashA = 0
    danceT = 0
    dancing = true
    if (!ownDance) happy = true
    return true
  }
  function stopDance() {
    if (!dancing) return
    dancing = false
    if (!ownDance) happy = false
  }
  function danceOn(dt) {
    danceT += dt
    dw += ((dancing ? 1 : 0) - dw) * (1 - Math.exp(-6 * dt))
    if (!dancing && dw < 0.01) dw = 0
    if (!ownDance && !pokeAnim.running) {
      var up = Math.abs(Math.sin(Math.PI * beat))              // lands on every beat
      hopA = dw * 2.0 * up
      squashA = dw * (0.4 - 0.7 * up)
    }
    if (dancing && beat >= danceBeats) stopDance()
  }

  // The way it goes, by the beat: how far from home it is (0: at home, 1: on the dance floor), and where on
  // the floor: x from the side home is on (0) to the other one (1), y from the top (0) to the bottom (1).
  readonly property var route: [
    [0, 0, 0.05, 0.70], [4, 0, 0.05, 0.70], [6, 0.55, 0.20, 0.46], [8, 1, 0.48, 0.62], [10, 1, 0.74, 0.38],
    [12, 1, 0.95, 0.56], [14, 1, 0.90, 0.50], [16, 1, 0.76, 0.56], [18, 1, 0.80, 0.48], [20, 1, 0.94, 0.60],
    [22, 1, 0.74, 0.08], [24, 1, 0.50, 0.42], [27, 1, 0.50, 0.36], [30, 1, 0.50, 0.42], [32, 0.5, 0.30, 0.56],
    [34, 0, 0.05, 0.70], [40, 0, 0.05, 0.70]
  ]
  function dancePlace() { return { away: along1(1), x: along1(2), y: along1(3) } }
  // A smooth line through one column of the route that never swings past a point of it (monotone cubic).
  function along1(col) {
    var r = route, n = r.length, i = 0
    if (beat >= r[n - 1][0]) return r[n - 1][col]
    while (i < n - 2 && beat >= r[i + 1][0]) i++
    function slope(k) { return (r[k + 1][col] - r[k][col]) / (r[k + 1][0] - r[k][0]) }
    function tangent(k) {
      if (k === 0 || k === n - 1) return 0
      var a = slope(k - 1), b = slope(k)
      return a * b <= 0 ? 0 : 2 * a * b / (a + b)
    }
    var h = r[i + 1][0] - r[i][0], x = (beat - r[i][0]) / h, x2 = x * x, x3 = x2 * x
    return (2 * x3 - 3 * x2 + 1) * r[i][col] + (x3 - 2 * x2 + x) * h * tangent(i)
           + (3 * x2 - 2 * x3) * r[i + 1][col] + (x3 - x2) * h * tangent(i + 1)
  }

  // ---- blinking and glancing ---------------------------------------------------------------
  property real blink: 0
  SequentialAnimation {
    id: blinkAnim
    NumberAnimation { target: c; property: "blink"; to: 1; duration: 55 }
    PauseAnimation { duration: 40 }
    NumberAnimation { target: c; property: "blink"; to: 0; duration: 90 }
  }
  Timer {
    running: !c.off
    interval: 3200
    repeat: true
    onTriggered: {
      interval = 2200 + Math.random() * 4200
      if (!c.asleep) {
        blinkAnim.restart()
        if (Math.random() < 0.18) doubleBlink.start()
      }
    }
  }
  Timer { id: doubleBlink; interval: 260; onTriggered: blinkAnim.restart() }

  property real glanceX: 0
  property real glanceY: 0
  Timer {
    running: !c.off && !c.asleep && c.mood === "idle"
    interval: 4000
    repeat: true
    onTriggered: {
      interval = 2500 + Math.random() * 5500
      var r = Math.random()
      if (r < 0.45) { c.glanceX = 0; c.glanceY = 0 }
      else { c.glanceX = (Math.random() * 2 - 1); c.glanceY = (Math.random() * 1.2 - 0.6) }
    }
  }

  // Where the eyes look (-1..1): the pointer when hovered, or when it moves anywhere while the mascot
  // is awake and idle or speaking (thinking, working and listening keep their own looks; faded or
  // asleep it doesn't watch); otherwise by mood.
  // Over the body the eyes follow the pointer directly; outside it they point towards it, so they
  // never leave the face however far away it is.
  readonly property bool followPointer: !dancing && (hovered || watching && !drowsy && !asleep && (mood === "idle" || mood === "speaking"))
  readonly property real pointerDX: (pointerX - 0.5) * 2
  readonly property real pointerDY: (pointerY - 0.5) * 2
  readonly property real pointerReach: Math.max(1, Math.sqrt(pointerDX * pointerDX + pointerDY * pointerDY))
  readonly property bool glanceBack: reacting && impactTime < 0.135
  readonly property bool flightLook: glanceBack || dizzy || (speed > 0 && canReact)
  property real dizzyHz: 1.8
  readonly property real lookXTarget: glanceBack ? contact.x : dizzy ? osc(dizzyHz)
                                    : flightLook && speed > 0 ? Motion.within(-1, 1, speedX / speed)
                                    : followPointer ? pointerDX / pointerReach
                                    : mood === "thinking" ? (osc(0.22) > 0 ? 0.8 : -0.8)
                                    : mood === "working" ? osc(0.35) * 0.6
                                    : mood === "listening" || mood === "error" ? 0 : glanceX
  readonly property real lookYTarget: glanceBack ? contact.y : dizzy ? osc(dizzyHz, 0.25)
                                    : flightLook && speed > 0 ? Motion.within(-1, 1, speedY / speed)
                                    : followPointer ? pointerDY / pointerReach
                                    : mood === "thinking" ? -0.9
                                    : mood === "working" ? 0.7
                                    : mood === "listening" ? -0.35 : mood === "error" ? 0.5 : glanceY
  property real lookX: lookXTarget
  property real lookY: lookYTarget
  Behavior on lookX { enabled: !c.flightLook; NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
  Behavior on lookY { enabled: !c.flightLook; NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

  // normal, wide, focused, sleepy, closed, happy (^), sad (an error)
  readonly property string eyeShape: off ? "closed"
                                   : mood === "error" ? "sad"
                                   : asleep ? "closed"
                                   : squint ? "closed"
                                   : reacting || dizzy || ready > 0.1 ? "wide"
                                   : flinch ? "normal"
                                   : happy ? "happy"
                                   : mood === "listening" ? "wide"
                                   : mood === "working" ? "focused"
                                   : drowsy && !hovered ? "sleepy"
                                   : "normal"

  readonly property real breath: pulse(asleep ? 0.22 : 0.36)
}
