import QtQuick
import "../neri/voices/Contours.js" as Contours

// The puppet gives us the moves, the host plays one clip and tells us when PipeWire starts streaming.
Item {
  id: c

  property bool on: false
  property string voice: "bubble"
  property string mood: "idle"
  property bool awaiting: false
  property bool dragging: false
  property bool dancing: false
  property bool danced: false        // the dance came to its end, nobody stopped it
  property bool asleep: false
  property bool talking: false       // Auren's voice is sounding: it also speaks while it works
  property bool elsewhere: false     // asked from a phone: nobody may be at this desk
  property bool stopped: false       // the last request was cancelled, or nothing was said

  signal cry(string clip)
  signal hush()
  signal bounce()

  readonly property bool still: !on || talking || mood === "listening" || mood === "speaking"
  onStillChanged: if (still) silence()
  onVoiceChanged: silence()
  function silence() { pending = ""; finish(); hush() }

  // Start the player just ahead of a known beat. For an unexpected tug the jelly reacts to the sound.
  readonly property var takes: ({ work: 3, carry: 2 })
  property int lastWork: 0
  property string pending: ""
  property real due: 0
  property real gain: 1
  readonly property bool busy: pending !== "" || track !== null
  // Measured: about 11 ms to streaming, another 22-32 ms to the monitor (including capture).
  // Allow one graph cycle after streaming. The frame itself still has to reach the display.
  property real outputDelay: 0.012
  function clock() { return Date.now() / 1000 }
  function say(name, beat, force) {
    if (still) return
    if (name === "work") {
      var i = force > 0.8 ? 1 : force < 0.5 ? 2 : 3
      if (i === lastWork) i = i === 3 ? 1 : 3
      lastWork = i
      name += "-" + i
    } else if (name === "carry") name += force > 0.75 ? "-2" : "-1"
    var shape = Contours.tracks[voice + "/" + name]
    if (!shape) return
    pending = name
    gain = force === undefined ? 1 : 0.55 + 0.45 * force
    due = clock() + (beat || 0) - shape.accent / 1000 - 0.02
    dispatch()
  }
  function dispatch() {
    if (!pending || clock() < due) return
    var clip = pending
    pending = ""
    finish()
    cry(clip)
  }

  // Follow the recording, even across a missed frame. Samples are at the centres of 20 ms windows.
  property string clip: ""
  property var track: null
  property real start: 0
  property real loud: 0
  property real pitch: 0.5
  property real accent: 0
  function begin(name) {
    if (still) return
    track = Contours.tracks[voice + "/" + name]
    start = clock() + outputDelay
    clip = name
  }
  function finish() { track = null; clip = ""; loud = accent = 0; pitch = 0.5 }
  function sample() {
    var ms = (clock() - start) * 1000, a = track.samples
    if (ms < 0) return
    var pos = Math.max(0, (ms - 10) / 20), i = 2 * Math.floor(pos), f = pos - i / 2
    if (i >= a.length) { finish(); return }
    loud = (a[i] * (1 - f) + (a[i + 2] || 0) * f) / 100
    pitch = (a[i + 1] * (1 - f) + (i + 3 < a.length ? a[i + 3] : 50) * f) / 100
    var d = (ms - track.accent) / (ms < track.accent ? track.accent : 155)
    accent = Math.pow(Math.max(0, 1 - d * d), 2)
  }

  // ---- a request ---------------------------------------------------------------------------------
  property string lastMood: mood
  property bool woke: false
  property real worked: 0
  property real nextWork: 0
  property real workGap: 0
  onMoodChanged: {
    pending = ""
    if (mood === "listening" || (mood === "thinking" && lastMood === "idle")) worked = 0
    if (mood === "working" && worked === 0) { nextWork = 2.2; workGap = 9 }
    if (mood === "error" && !elsewhere) say("oops")
    if (lastMood === "starting") woke = true
    lastMood = mood
    if (mood === "idle") Qt.callLater(settled)
  }
  onAwaitingChanged: if (awaiting && mood === "idle") Qt.callLater(settled)
  function settled() {
    if (mood !== "idle") return
    if (!still && woke) { bounce(); say("hello", 0.38) }
    else if (!elsewhere && awaiting) say("question")
    else if (!still && !elsewhere && !stopped && worked >= 3) { bounce(); say("done", 0.38) }
    woke = false
    if (!awaiting) worked = 0
  }
  function work(until, force) {
    if (still || elsewhere || mood !== "working" || dragging || busy || nextWork > 0 || until < 0 || until > 0.2) return
    say("work", until, force)
    nextWork = workGap * (0.8 + Math.random() * 0.6)
    workGap = Math.min(40, workGap * 1.4)
  }

  // ---- hands on ----------------------------------------------------------------------------------
  property real nextCarry: 0
  property real vx: 0
  property real vy: 0
  property real speed: 0
  onDraggingChanged: {
    if (dragging) { vx = vy = speed = 0; nextCarry = 0.8; say("lift") }
    else say("drop", 0, Math.min(1, speed / 55))
  }
  function swing(dx, dy, dt) {
    var v = Math.hypot(dx, dy)
    // Remember the last sweep through a brief pause at the end of its arc.
    if (nextCarry <= 0 && speed > 16 && v > 5 && dx * vx + dy * vy < -0.35 * speed * v) {
      say("carry", 0, Math.min(1, speed / 54))
      nextCarry = 2.8
    }
    if (v > speed || dx * vx + dy * vy < 0 && v > 5) { vx = dx; vy = dy; speed = v }
    else { var k = Math.exp(-dt * 3); vx *= k; vy *= k; speed *= k }
  }
  property int pets: 0
  property real petAt: 0
  function pet() {
    if (still || dancing) return
    var at = clock()
    pets = at - petAt < 3 ? pets + 1 : 1
    petAt = at
    if (mood !== "error") bounce()
    say(pets % 3 === 0 ? "giggle" : "pet", mood === "error" ? 0.31 : 0.38)
  }

  onDancingChanged: if (dancing) say("giggle"); else if (danced && !dragging) say("done")
  property real yawnedAt: -3600
  onAsleepChanged: {
    if (still || !asleep || mood !== "idle" || clock() - yawnedAt < 3600) return
    yawnedAt = clock()
    say("sleepy")
  }

  function tick(dt, dx, dy) {
    if (mood === "working") { worked += dt; nextWork -= dt }
    if (dragging) { nextCarry -= dt; swing(dx, dy, dt) }
    if (pending) dispatch()
    if (track) sample()
  }
}
