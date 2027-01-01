// auren's mascot: a small character floating over the desktop that shows what auren is doing.
//
//   qs -p ~/.local/share/auren/mascot      (the auren-mascot systemd user service runs this)
//
// It reads $XDG_RUNTIME_DIR/auren/state.json (what auren is doing) and .../level (how loud the
// mic or the voice is), and shows a speech bubble with the live transcript, what auren is
// doing, and the sentence being spoken.
//
//   drag            move it anywhere (the place is remembered); let go in mid-swing to throw it
//   click           talk to auren (like Super+A): click again to send; while auren speaks, stop it
//   right-click     a poke
//   scroll          make it bigger or smaller
//
// Faded when idle, asleep after a while. Which character shows is `mascot` in ~/.config/auren/mascot.json:
// auren, veyra or neri (folders under mascots/, all built on mascots/common/MascotBase.qml); it switches live.
// Remote control for the bar plugin:
//   qs -p ~/.local/share/auren/mascot ipc call mascot toggle|show|hide|poke|dance|reset|size <0.6..2.2>|cry <clip>
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import "mascots/veyra"
import "mascots/neri"
import "mascots/auren"
import "mascots/common"
import "motion.js" as Motion

ShellRoot {
  id: root

  readonly property string runtimeDir: Quickshell.env("AUREN_RUNTIME_DIR") || Quickshell.env("XDG_RUNTIME_DIR") + "/auren"
  readonly property string home: Quickshell.env("HOME")
  readonly property string configDir: (Quickshell.env("XDG_CONFIG_HOME") || home + "/.config") + "/auren"
  readonly property string stateDir: (Quickshell.env("XDG_STATE_HOME") || home + "/.local/state") + "/auren"
  readonly property string dataDir: (Quickshell.env("XDG_DATA_HOME") || home + "/.local/share") + "/auren"
  readonly property string ctl: dataDir + "/bin/auren-ctl"

  // ---- preferences (~/.config/auren/mascot.json, optional) and place (~/.local/state/auren/mascot.json)
  FileView {
    path: root.configDir + "/mascot.json"
    watchChanges: true
    onFileChanged: reload()
    printErrors: false
    onLoaded: { root.prefsReady = true; Qt.callLater(root.restorePosition) }
    onLoadFailed: { root.prefsReady = true; Qt.callLater(root.restorePosition) }
    JsonAdapter {
      id: prefs
      property real idleOpacity: 0.45     // how faded it gets when nothing is happening
      property int fadeAfter: 12          // seconds of quiet before fading
      property int sleepAfter: 240        // seconds of quiet before falling asleep
      property bool bubble: true          // speech bubble with transcript and captions
      property bool sleepAnimation: true  // keep breathing (and drifting z's) when faded or asleep; false saves CPU
      property string mascot: "auren"     // auren, veyra or neri
      property string neriVoice: "off"    // Neri's own little sounds: mochi, bubble, pip or off
      property real neriVolume: 0.6
    }
  }

  FileView {
    id: placeFile
    path: root.stateDir + "/mascot.json"
    printErrors: false
    atomicWrites: true
    blockWrites: true  // finish each small write before another layout change can save
    onAdapterUpdated: if (root.placeReady) Qt.callLater(placeFile.writeAdapter)
    onLoaded: { root.placeReady = true; Qt.callLater(root.restorePosition) }
    onLoadFailed: { root.placeReady = true; Qt.callLater(root.restorePosition) }
    JsonAdapter {
      id: place
      property string screen: ""
      property real x: -1
      property real y: -1
      property real size: 1
      property bool hidden: false
    }
  }

  // ---- auren's state ---------------------------------------------------------------------------
  property var st: ({ state: "off", detail: "" })
  readonly property string mood: daemonAlive ? (st.state || "idle") : "off"
  property bool daemonAlive: false

  FileView {
    id: stateFile
    path: root.runtimeDir + "/state.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    property string last: ""
    onLoaded: {
      if (text() === last) return       // re-read every second: only act on a change
      last = text()
      try { root.st = JSON.parse(last) } catch (e) {}
      root.daemonAlive = root.st.state !== "off"
      liveness.check()
    }
    onLoadFailed: { root.st = { state: "off", detail: "" }; root.daemonAlive = false }
  }

  // The watch sees the daemon's write-then-rename updates; this slow re-read is only a safety net.
  Timer { interval: 10000; running: true; repeat: true; onTriggered: stateFile.reload() }

  // Is the daemon really running (it could have crashed without writing "off")?
  FileView {
    id: liveness
    path: root.st.pid ? "/proc/" + root.st.pid + "/cmdline" : ""
    printErrors: false
    function check() { if (path) reload() }
    onLoaded: root.daemonAlive = root.st.state !== "off" && text().indexOf("auren") >= 0
    onLoadFailed: root.daemonAlive = false
  }
  Timer { interval: 5000; running: true; repeat: true; onTriggered: liveness.check() }

  property real level: 0
  property real jaw: 0              // the mouth shape of the voice: how open, and round (0) to wide (1)
  property real lips: 0.5
  FileView {
    id: levelFile
    path: root.runtimeDir + "/level"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      const v = text().trim().split(" ").map(x => Math.max(0, Math.min(1, parseFloat(x) || 0)))
      root.level = v[0]
      root.jaw = v.length > 2 ? v[1] : v[0]          // a daemon from before lip sync writes the level only
      root.lips = v.length > 2 ? v[2] : 0.5
      if (root.level > 0.02) sounding.restart()
    }
  }
  Timer { id: sounding; interval: 600 }      // the last value can stay in the file after the sound is over

  // ---- theme colours for the bubble (Omarchy's current theme) -------------------------------
  property color bg: "#101315"
  property color fg: "#cacccc"
  property color accent: "#D77757"
  FileView {
    path: root.home + "/.local/state/omarchy/current/theme/colors.toml"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      var lines = text().split("\n")
      for (var i = 0; i < lines.length; i++) {
        var m = lines[i].match(/^\s*(background|foreground|accent)\s*=\s*"(#[0-9a-fA-F]{6})"/)
        if (m) root[m[1] === "background" ? "bg" : m[1] === "foreground" ? "fg" : "accent"] = m[2]
      }
    }
  }

  // ---- idle: fade, then sleep --------------------------------------------------------------------
  property real quietSince: Date.now() / 1000
  property real now: Date.now() / 1000
  Timer { interval: 1000; running: true; repeat: true; onTriggered: root.now = Date.now() / 1000 }
  onMoodChanged: if (mood !== "idle") quietSince = Date.now() / 1000
  onHoveredChanged: quietSince = Date.now() / 1000     // touching it wakes it up for a while
  onDraggingChanged: quietSince = Date.now() / 1000
  onMovingChanged: quietSince = Date.now() / 1000
  readonly property bool active: mood !== "idle" && mood !== "off"
  readonly property bool awaiting: mood === "idle" && st.awaiting === true && (st.until || 0) > now
  readonly property bool quiet: !active && !awaiting && !hovered && !dragging && !dancing && !moving
  readonly property bool drowsy: quiet && now - quietSince > prefs.fadeAfter
  readonly property bool asleep: (quiet && now - quietSince > prefs.sleepAfter) || mood === "off"

  // ---- the window ------------------------------------------------------------------------------
  property string screenName: ""
  readonly property var win: outputs.instances.find(window => window.modelData?.name === screenName)
                             || outputs.instances[0] || null
  readonly property ShellScreen selectedScreen: win?.modelData ?? null
  property MascotDragArea grabArea: null
  property point lastGrabOffset: Qt.point(0, 0)
  readonly property bool hovered: win?.dragArea?.containsMouse ?? false
  readonly property bool dragging: grabArea?.dragging ?? false
  readonly property real u: Math.round(6 * Math.max(0.6, Math.min(2.2, place.size)) * 2) / 2
  property real posX: 0
  property real posY: 0
  property bool prefsReady: false
  property bool placeReady: false
  property bool componentReady: false
  property bool positionReady: false
  readonly property real screenX: selectedScreen?.x ?? 0
  readonly property real screenY: selectedScreen?.y ?? 0
  readonly property real viewportWidth: selectedScreen?.width ?? 0
  readonly property real viewportHeight: selectedScreen?.height ?? 0

  function moveMascot(source, x, y, offset) {
    const desktopX = x + source.x
    const desktopY = y + source.y
    const screens = Quickshell.screens
    const destination = screens.find(s => desktopX >= s.x && desktopX < s.x + s.width
                                       && desktopY >= s.y && desktopY < s.y + s.height)
    // Interactive edges still clamp on a single output. In a gap, retain the last valid output.
    if (!destination && screens.length !== 1) return
    const screen = destination || source
    screenName = screen.name
    posX = desktopX - screen.x - offset.x
    posY = desktopY - screen.y - offset.y
    if (screens.length === 1) clampPos()
  }

  // ---- thrown: where its body is on the desktop, and what moves it ------------------------------------
  readonly property real middleX: hitX + mascot.hitbox.width / 2
  readonly property real middleY: hitY + mascot.hitbox.height / 2
  readonly property real bodyX: screenX + posX + middleX
  readonly property real bodyY: screenY + posY + middleY
  readonly property bool moving: !flight.resting && !held

  function placeBody(x, y) {
    const screen = Motion.screenAt(Quickshell.screens, x, y)
    if (!screen) return
    screenName = screen.name
    posX = x - screen.x - middleX
    posY = y - screen.y - middleY
  }
  function finishDrag(speedX, speedY) {
    away = caught = false
    mascot.resetImpact()
    flight.release(bodyX, bodyY, speedX, speedY, selectedScreen)
  }
  MascotFlight {
    id: flight
    screens: Quickshell.screens
    halfW: mascot.hitbox.width / 2
    halfH: mascot.hitbox.height / 2
    room: Qt.rect(root.middleX, root.middleY, mascot.implicitWidth, mascot.implicitHeight)
    held: root.held
    onMoved: (x, y) => root.placeBody(x, y)
    onBumped: (hitX, hitY) => mascot.bump(hitX, hitY)
    onThrowFinished: (root.mascot as MascotBase)?.finishThrow()
    onSettled: { root.clampPos(); root.savePos(); root.danceIfAsked() }
  }

  function clampPos() {
    if (!positionReady || viewportWidth <= 0 || viewportHeight <= 0) return
    posX = Math.max(0, Math.min(Math.max(0, viewportWidth - mascot.implicitWidth), posX))
    posY = Math.max(0, Math.min(Math.max(0, viewportHeight - mascot.implicitHeight), posY))
  }
  function savePos() {
    if (!positionReady || viewportWidth <= 0 || viewportHeight <= 0) return
    screenName = selectedScreen.name
    place.screen = screenName
    place.x = Math.round(posX)
    place.y = Math.round(posY)
  }
  function restorePosition() {
    if (positionReady || !componentReady || !prefsReady || !placeReady || !mascotLoader.item) return
    screenName = place.screen
    if (viewportWidth <= 0 || viewportHeight <= 0) return
    posX = isFinite(place.x) && place.x >= 0 ? place.x : viewportWidth - mascot.implicitWidth - 40
    posY = isFinite(place.y) && place.y >= 0 ? place.y : viewportHeight - mascot.implicitHeight - 40
    positionReady = true
    clampPos()
    savePos()
  }
  function geometryChanged() {
    grabArea?.cancelDrag()
    land()
    if (viewportWidth <= 0 || viewportHeight <= 0) return
    if (!positionReady) { restorePosition(); return }
    clampPos()
    savePos()
  }
  Component.onCompleted: { componentReady = true; Qt.callLater(root.restorePosition) }
  onUChanged: Qt.callLater(root.geometryChanged)
  onKindChanged: Qt.callLater(root.geometryChanged)

  // ---- the character -------------------------------------------------------------------------
  readonly property string kind: ["auren", "veyra", "neri"].indexOf(prefs.mascot) >= 0 ? prefs.mascot : "auren"
  readonly property Item mascot: mascotLoader.item || placeholder
  Item { id: placeholder; property real u: 6; property real padX: 4; property real padTop: 6; implicitWidth: 144; implicitHeight: 108
         property Item hitbox: placeholder; property real bubbleAnchorY: 0; property string mood: "idle"
         property bool dancing: false; property real danceT: 0
         function poke() {} function bump() {} function resetImpact() {} function dance() { return false } function stopDance() {} function dancePlace() { return { away: 0, x: 0, y: 0 } } }
  Component { id: veyraComponent; Veyra {} }
  Component { id: aurenComponent; Auren {} }
  Component { id: neriComponent; Neri { voiceBox: cries } }
  function bindMascot(m) {
    m.u = Qt.binding(() => root.u)
    m.mood = Qt.binding(() => root.mood === "off" ? "idle" : root.mood)
    m.off = Qt.binding(() => root.mood === "off")
    m.level = Qt.binding(() => root.level)
    m.jaw = Qt.binding(() => root.jaw)
    m.lips = Qt.binding(() => root.lips)
    m.drowsy = Qt.binding(() => root.drowsy)
    m.asleep = Qt.binding(() => root.asleep)
    m.sleepAnimation = Qt.binding(() => prefs.sleepAnimation)
    m.mouse = Qt.binding(() => root.st.mouse === true)
    m.awaiting = Qt.binding(() => root.awaiting)
    m.hovered = Qt.binding(() => root.hovered)
    m.watching = Qt.binding(() => root.cursorMoving)
    m.pointerX = Qt.binding(() => (root.hovered ? root.win.dragArea.mouseX : root.cursorX - root.screenX - root.posX - hitX) / m.hitbox.width)
    m.pointerY = Qt.binding(() => (root.hovered ? root.win.dragArea.mouseY : root.cursorY - root.screenY - root.posY - hitY) / m.hitbox.height)
    m.placeX = Qt.binding(() => (root.posX + root.screenX) / root.u)
    m.placeY = Qt.binding(() => (root.posY + root.screenY) / root.u)
    m.grabX = Qt.binding(() => root.lastGrabOffset.x / root.u - m.padX)
    m.grabY = Qt.binding(() => root.lastGrabOffset.y / root.u - m.padTop)
    m.dragging = Qt.binding(() => root.dragging)
    m.flying = Qt.binding(() => root.moving)
    m.flung = Qt.binding(() => flight.flung)
    m.brace = Qt.binding(() => flight.brace)
    m.speedY = Qt.binding(() => flight.vy)
    m.speedX = Qt.binding(() => flight.vx)
    Qt.callLater(root.restorePosition)
    Qt.callLater(root.geometryChanged)
  }
  Connections {
    target: root.mascot
    function onImplicitWidthChanged() { Qt.callLater(root.geometryChanged) }
    function onImplicitHeightChanged() { Qt.callLater(root.geometryChanged) }
    function onDanceTChanged() { root.follow() }
  }

  readonly property real hitX: mascot.hitbox.x + mascot.padX * mascot.u
  readonly property real hitY: mascot.hitbox.y + mascot.padTop * mascot.u

  // ---- dancing ------------------------------------------------------------------------------------
  // `auren-ctl dance`, or "dance" said to it: the daemon notes when it was asked in state.json, and it starts
  // once Auren is done talking.
  property real danced: 0
  property bool danceElsewhere: false      // asked from a phone: no sounds at this desk
  property bool encore: false        // asked again in the middle of a dance: it goes once more when this one is over
  function danceIfAsked() {
    var asked = st.dance || 0
    if (!asked || asked === danced || Date.now() / 1000 - asked > 30) return
    danceElsewhere = st.origin === "phone"
    if (dancing) { encore = true; danced = asked }
    else if (dance() === "dancing") danced = asked
  }
  onStChanged: Qt.callLater(root.danceIfAsked)

  // It dances all over the monitor it is on and comes back: home is where it was, and stays its saved place.
  readonly property bool dancing: mascot.dancing
  property bool away: false          // it isn't at home: dancing, or on its way back
  property bool caught: false        // pressed in the middle of a dance or a throw: a click only ends that
  property real homeX: 0
  property real homeY: 0
  readonly property bool shown: positionReady && !place.hidden
  onShownChanged: if (!shown) { land(); savePos() }
  function dance() {
    if (!shown) return "hidden"
    if (mood === "off") return "off"
    return !held && !moving && mascot.dance() ? "dancing" : "busy"
  }
  onDancingChanged: {
    quietSince = Date.now() / 1000
    if (!dancing) {
      goHome()
      if (encore && mascot.danceT >= 20) Qt.callLater(root.dance)      // not when it was stopped
      encore = false
      return
    }
    glide.stop()
    if (!away) { homeX = posX; homeY = posY; away = true }
  }
  function follow() {
    if (!dancing || !away) return
    var p = mascot.dancePlace(), w = Math.max(0, viewportWidth - mascot.implicitWidth), h = Math.max(0, viewportHeight - mascot.implicitHeight)
    posX = homeX + (w * (homeX > w / 2 ? 1 - p.x : p.x) - homeX) * p.away
    posY = homeY + (h * p.y - homeY) * p.away
  }
  function goHome() {                // it was stopped somewhere: float back, unless it's being held
    if (!away || held) return
    if (Math.abs(posX - homeX) + Math.abs(posY - homeY) < 1) { posX = homeX; posY = homeY; away = false }
    else glide.restart()
  }
  function land() {                  // home at once: the screen or its size changed under it
    mascot.resetImpact()
    if (!flight.resting) {
      const rest = flight.flung ? flight.restAt(bodyX, bodyY) : flight.home
      flight.halt()
      placeBody(rest.x, rest.y)
    }
    if (!away) return
    away = caught = false
    glide.stop()
    mascot.stopDance()
    posX = homeX
    posY = homeY
  }
  ParallelAnimation {
    id: glide
    NumberAnimation { target: root; property: "posX"; to: root.homeX; duration: 800; easing.type: Easing.InOutQuad }
    NumberAnimation { target: root; property: "posY"; to: root.homeY; duration: 800; easing.type: Easing.InOutQuad }
    onFinished: root.away = false
  }
  readonly property bool held: grabArea !== null
  onHeldChanged: {
    if (held) { mascot.resetImpact(); if (flight.grab()) caught = true }
    if (held && away) { caught = true; glide.stop(); mascot.stopDance() }
    else if (!held) Qt.callLater(root.letGo)
  }
  function letGo() { if (caught && !held) { caught = false; goHome() } }

  // ---- Neri's voice ---------------------------------------------------------------------------------
  // Little cries (mascots/neri/voices/<voice>/<clip>.flac), played by PipeWire's own player. Cries decides when.
  readonly property string neriVoice: ["mochi", "bubble", "pip"].indexOf(prefs.neriVoice) >= 0 ? prefs.neriVoice : ""
  onNeriVoiceChanged: if (positionReady) Qt.callLater(() => cries.say("hello"))      // hear the one you picked
  function poke() { mascot.poke(); cries.pet() }
  Cries {
    id: cries
    voice: root.neriVoice
    onBounce: { if (mascot.happy) mascot.jump(); else mascot.cheer() }
    on: root.kind === "neri" && root.neriVoice !== "" && prefs.neriVolume > 0 && root.shown && root.mood !== "off"
    mood: root.mood === "off" ? "idle" : root.mood
    awaiting: root.awaiting
    dragging: root.dragging
    dancing: root.dancing
    danced: mascot.danceT >= 20
    asleep: root.asleep
    talking: sounding.running
    elsewhere: root.st.origin === "phone"
    danceElsewhere: root.danceElsewhere
    stopped: root.st.detail === "cancelled" || root.st.detail === "heard nothing"
    onCry: (clip) => root.sing(clip)
    onHush: root.hush()
  }
  component Singer: Process {
    id: player
    property string clip: ""
    stderr: SplitParser {
      onRead: (line) => {
        if (player === root.singers[root.singer] && player.clip && line.endsWith(" -> streaming")) {
          cries.begin(player.clip)
          player.clip = ""
        }
      }
    }
    onExited: if (player === root.singers[root.singer]) cries.finish()
  }
  property int singer: 0
  readonly property list<Process> singers: [Singer {}, Singer {}, Singer {}]
  function hush() {
    for (var i = 0; i < singers.length; i++) {
      singers[i].clip = ""
      singers[i].running = false
    }
  }
  function sing(clip) {
    // A cancelled player can still be closing when another cry starts.
    hush()
    singer = (singer + 1) % singers.length
    var p = singers[singer]
    p.clip = clip
    p.command = ["pw-play", "--verbose", "--media-role=Notification", "--latency=12ms",
                 "--volume=" + (prefs.neriVolume * prefs.neriVolume * cries.gain).toFixed(3),
                 Quickshell.shellDir + "/mascots/neri/voices/" + neriVoice + "/" + clip + ".flac"]
    p.running = true
  }

  property real mascotOpacity: root.mood === "off" ? 0.4 : root.drowsy ? prefs.idleOpacity : 1
  Behavior on mascotOpacity { NumberAnimation { duration: 700; easing.type: Easing.InOutQuad } }

  Loader {
    id: mascotLoader
    parent: root.win?.mascotLayer ?? null
    sourceComponent: root.kind === "veyra" ? veyraComponent : root.kind === "neri" ? neriComponent : aurenComponent
    onLoaded: root.bindMascot(item)
  }

  Variants {
    id: outputs
    model: Quickshell.screens
    onInstancesChanged: Qt.callLater(root.geometryChanged)

    PanelWindow {
      id: overlay
      required property ShellScreen modelData
      screen: modelData
      readonly property alias dragArea: area
      readonly property bool selected: root.win === overlay
      readonly property rect screenGeometry: Qt.rect(modelData.x, modelData.y, modelData.width, modelData.height)
      onScreenGeometryChanged: Qt.callLater(root.geometryChanged)

      // Only the character changes surfaces. Keep the source surface and its input grab until release.
      visible: root.shown && (selected || area.held)
      onVisibleChanged: if (!visible) area.cancelDrag()
      color: "transparent"
      WlrLayershell.namespace: "auren-mascot"
      WlrLayershell.layer: WlrLayer.Overlay
      WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
      exclusionMode: ExclusionMode.Ignore
      anchors { left: true; top: true; right: true; bottom: true }
      mask: Region {
        x: area.held ? 0 : Math.floor(area.x)
        y: area.held ? 0 : Math.floor(area.y)
        width: area.held ? overlay.width : area.enabled ? Math.ceil(area.x + area.width) - x : 0
        height: area.held ? overlay.height : area.enabled ? Math.ceil(area.y + area.height) - y : 0
      }

      // Keep the fade layer on its own window. Only the live character crosses outputs.
      readonly property alias mascotLayer: fadeLayer
      Item {
        id: fadeLayer
        x: root.posX
        y: root.posY
        width: mascot.implicitWidth
        height: mascot.implicitHeight
        opacity: root.mascotOpacity
        layer.enabled: opacity < 0.999
      }

      MascotDragArea {
        id: area
        x: root.posX + root.hitX
        y: root.posY + root.hitY
        width: mascot.hitbox.width
        height: mascot.hitbox.height
        enabled: held || (overlay.selected && !root.grabArea)
        coordinateSpace: overlay.contentItem
        targetX: root.posX
        targetY: root.posY
        onHeldChanged: {
          if (held) root.grabArea = area
          else if (root.grabArea === area) root.grabArea = null
        }
        onGrabOffsetChanged: root.lastGrabOffset = grabOffset
        onMoved: (x, y) => root.moveMascot(overlay.modelData, x, y, grabOffset)
        onDropped: (speedX, speedY) => root.finishDrag(speedX, speedY)
        onTapped: (button) => {
          if (root.caught) return                  // a click only ends the dance or the throw (letGo)
          if (button === Qt.LeftButton) root.clicked()
          else if (button === Qt.RightButton) root.poke()
        }
        onWheel: (wheel) => {
          if (held || root.away || wheel.angleDelta.y === 0) return
          var f = wheel.angleDelta.y > 0 ? 1.1 : 1 / 1.1
          place.size = Math.max(0.6, Math.min(2.2, place.size * f))
        }
      }
    }
  }

  // ---- the pointer anywhere on screen: the eyes follow it ---------------------------------------
  // Outside its body the surface is click-through, so Qt never sees the pointer there. Hyprland's
  // socket says where it is (in layout coordinates); ask 20 times a second while the eyes would follow
  // it: idle or speaking, and neither faded nor asleep. The eyes only follow while it moves, then go
  // back to glancing around.
  readonly property string hyprSignature: Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE") || ""
  property real cursorX: 0
  property real cursorY: 0
  property real cursorMovedAt: 0
  readonly property bool cursorMoving: cursorMovedAt > 0 && now - cursorMovedAt < 4
  function cursorAt(x, y) {
    if (!isFinite(x) || !isFinite(y)) return
    if (x === cursorX && y === cursorY) return
    cursorX = x
    cursorY = y
    cursorMovedAt = Date.now() / 1000
  }
  Socket {
    id: hypr
    property string reply: ""
    property int waited: 0      // polls since the request went out
    path: (Quickshell.env("XDG_RUNTIME_DIR") || "") + "/hypr/" + root.hyprSignature + "/.socket.sock"
    // Hang up as soon as the whole answer is in: Hyprland would, and Quickshell warns each time it does.
    parser: SplitParser {
      splitMarker: ""
      onRead: (data) => {
        hypr.reply += data
        if (hypr.reply.indexOf("}") < 0) return
        hypr.connected = false
        try { var p = JSON.parse(hypr.reply); root.cursorAt(p.x, p.y); cursorPoll.interval = 50 } catch (e) {}
      }
    }
    onConnectedChanged: if (connected) { reply = ""; waited = 0; write("j/cursorpos"); flush() }
    onError: cursorPoll.interval = 2000         // no Hyprland there (any more): try again now and then
  }
  Timer {
    id: cursorPoll
    interval: 50
    repeat: true
    running: root.hyprSignature !== "" && win?.visible && !root.drowsy && !root.asleep && !root.dragging
             && (root.mood === "idle" || root.mood === "speaking")
    onTriggered: {
      if (!hypr.connected) { hypr.connected = true; return }
      if (++hypr.waited > 20) hypr.connected = false     // no answer in a second: drop it, ask again
    }
  }

  // Yes or No to what it asks (the buttons in the bubble): the daemon runs it, no speech and no brain turn
  function answer(yes) { Quickshell.execDetached([ctl, yes ? "yes" : "no"]) }

  function clicked() {
    if (mood === "off") {
      Quickshell.execDetached(["systemctl", "--user", "start", "auren"])
      mascot.poke()
    } else if (mood === "speaking" || mood === "thinking" || mood === "working") {
      Quickshell.execDetached([ctl, "cancel"])      // stop talking, or stop the answer in progress
    } else if (mood === "idle" || mood === "listening") {
      Quickshell.execDetached([ctl, "talk"])        // start listening, or stop and send
    } else {
      mascot.poke()                                  // starting or error: nothing to toggle
    }
  }

  // ---- the speech bubble ----------------------------------------------------------------------
  property string lastCaption: ""
  property real captionUntil: 0
  readonly property string bubbleText: {
    if (!prefs.bubble || dragging || flight.flung) return ""
    var d = st.detail || ""
    switch (mood) {
      case "listening":
        // quiet for a few seconds with auto-send off: the daemon reminds them to send (st.remind)
        if (st.remind) return (d || "Still listening…") + "\nPress Super+A to send"
        return d || (st.fresh ? "Fresh start · listening…" : "Listening…")
                    + (st.autosend ? "\nPause or press again to send" : "\nPress again to send")
      case "thinking": return (st.transcript || d || "Thinking…") + "\nPress Super+A to stop"
      case "working": return (d || "Working…") + "\nPress Super+A to stop"
      case "speaking": return d
      case "error": return d ? "Oops: " + d : "Something went wrong"
      case "starting": return "Waking up…"
    }
    if (awaiting) return (st.question || "Waiting for your answer") + "\nOr Super+A, then say yes or no"
    if (mood === "idle" && d === "heard nothing" && now - (st.since || 0) < 3) return "Didn't catch that"
    if (mood === "idle" && d === "cancelled" && now - (st.since || 0) < 2.5) return "Stopped"
    if (mood === "idle" && now < captionUntil) return lastCaption
    if (hovered && hoverHint.shown && !away) return mood === "off" ? "Auren is off: click to start" : "Click to talk · drag or throw · scroll to resize"
    return ""
  }
  // the control hints that bubbleText appends; shown pinned under the scrolling text
  readonly property var bubbleHints: ["Press again to send", "Pause or press again to send", "Press Super+A to send",
                                      "Press Super+A to stop", "Or Super+A, then say yes or no"]
  readonly property string bubbleHint: {
    for (var i = 0; i < bubbleHints.length; i++)
      if (bubbleText.endsWith("\n" + bubbleHints[i])) return bubbleHints[i]
    return ""
  }
  readonly property string bubbleBody: bubbleHint ? bubbleText.slice(0, bubbleText.length - bubbleHint.length - 1) : bubbleText
  readonly property bool bubbleMuted: mood === "thinking" || mood === "working" || mood === "starting"
                                     || (mood === "listening" && !st.detail && !st.remind) || (hovered && !active && !awaiting)
  // keep the last spoken sentence up for a moment after auren stops talking
  property string spokeLast: ""
  Connections {
    target: root
    function onStChanged() {
      if (root.st.state === "speaking" && root.st.detail) root.spokeLast = root.st.detail
      if (root.st.state === "idle" && root.spokeLast) {
        root.lastCaption = root.spokeLast
        root.captionUntil = Date.now() / 1000 + 2.5
        root.spokeLast = ""
      }
    }
  }
  Timer { id: hoverHint; property bool shown: false; interval: 700; running: root.hovered; onRunningChanged: if (running) shown = false; onTriggered: shown = true }

  PanelWindow {
    id: bubbleWin
    visible: (win?.visible ?? false) && root.bubbleText !== ""
    screen: root.selectedScreen
    color: "transparent"
    WlrLayershell.namespace: "auren-mascot-bubble"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    exclusionMode: ExclusionMode.Ignore
    mask: Region { item: answerRow }       // clicks go through to whatever is below, except on Yes and No

    readonly property real mascotCenter: root.posX + mascot.implicitWidth / 2
    readonly property bool above: root.posY + mascot.bubbleAnchorY - implicitHeight > 8
    anchors { left: true; top: true }
    margins {
      left: Math.max(6, Math.min((screen ? screen.width : 1920) - implicitWidth - 6, mascotCenter - implicitWidth / 2))
      top: above ? root.posY + mascot.bubbleAnchorY - implicitHeight : root.posY + mascot.implicitHeight - mascot.u
    }
    implicitWidth: card.width
    implicitHeight: card.height + tail.height

    Rectangle {
      id: card
      y: bubbleWin.above ? 0 : tail.height
      width: Math.min(300, measure.implicitWidth + 24)
      height: column.implicitHeight + 16
      radius: 10
      color: Qt.rgba(root.bg.r, root.bg.g, root.bg.b, 0.97)
      border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.8)
      border.width: 1

      readonly property color textColor: root.bubbleMuted ? Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.7) : root.fg
      readonly property int maxLines: 5

      // unwrapped copy of the text: gives the natural width, capped at the wrap width
      Text {
        id: measure
        visible: false
        text: root.bubbleText
        font: body.font
      }

      Column {
        id: column
        x: 12
        y: 8
        width: Math.min(276, measure.implicitWidth)

        // the hint ("Press ... ") stays pinned under the text; only the body scrolls
        Item {
          id: viewport
          width: parent.width
          clip: true
          // the body shows at most maxLines (minus the hint line); longer text slides up so the newest words stay in view
          height: Math.min(body.contentHeight, Math.max(1, card.maxLines - (hint.visible ? 1 : 0)) * body.lineHeightPx)

          Text {
            id: body
            width: parent.width
            // lineCount * line height: contentHeight is the wrapped height of the full text
            readonly property real lineHeightPx: lineCount > 0 ? contentHeight / lineCount : 16
            text: root.bubbleBody
            color: card.textColor
            font.family: "monospace"
            font.pixelSize: 13
            font.italic: root.bubbleMuted
            wrapMode: Text.Wrap
            readonly property real targetY: viewport.height - contentHeight
            // slide only while the same text grows; a new/shorter text snaps so it never starts off-screen
            property string prevText: ""
            property bool growing: false
            onTextChanged: {
              var t = body.text
              growing = prevText !== "" && t.length > prevText.length && t.startsWith(prevText)
              prevText = t
              Qt.callLater(body.updatePosition)
            }
            onTargetYChanged: Qt.callLater(body.updatePosition)
            Component.onCompleted: Qt.callLater(body.updatePosition)
            // Wait for wrapping and the text-change handler before deciding whether to slide.
            // A Behavior can start with the previous message's growing flag during layout.
            function updatePosition() {
              if (growing && y !== targetY) {
                if (slide.running && slide.to === targetY) return
                slide.stop()
                slide.to = targetY
                slide.start()
              } else {
                slide.stop()
                y = targetY
              }
            }
            NumberAnimation { id: slide; target: body; property: "y"; duration: 140; easing.type: Easing.OutCubic }
          }
        }

        Text {
          id: hint
          visible: text !== ""
          width: parent.width
          text: root.bubbleHint
          color: card.textColor
          font: body.font
          wrapMode: Text.Wrap
        }

        // Yes and No while it waits for an answer. Everywhere else the bubble lets clicks through, so
        // outside the buttons the row has no size.
        Item {
          width: parent.width
          height: root.awaiting ? answerRow.height + 8 : 0
          visible: root.awaiting

          Row {
            id: answerRow
            y: 8
            spacing: 8
            width: root.awaiting ? implicitWidth : 0
            height: root.awaiting ? 24 : 0
            Repeater {
              model: [{ label: "Yes", yes: true }, { label: "No", yes: false }]
              Rectangle {
                required property var modelData
                width: 56
                height: 24
                radius: 6
                color: modelData.yes ? root.accent : "transparent"
                border.color: root.accent
                border.width: 1
                Text {
                  anchors.centerIn: parent
                  text: parent.modelData.label
                  color: parent.modelData.yes ? root.bg : root.fg
                  font.family: "monospace"
                  font.pixelSize: 12
                  font.bold: true
                }
                MouseArea {
                  anchors.fill: parent
                  cursorShape: Qt.PointingHandCursor
                  onClicked: root.answer(parent.modelData.yes)
                }
              }
            }
          }
        }
      }
    }

    // the little tail pointing at the mascot
    Rectangle {
      id: tail
      width: 10
      height: 10
      rotation: 45
      color: card.color
      border.color: card.border.color
      border.width: 1
      x: Math.max(12, Math.min(card.width - 22, bubbleWin.mascotCenter - bubbleWin.margins.left - 5))
      y: bubbleWin.above ? card.height - 5 : 5
      z: -1
    }
  }

  // ---- remote control (the bar plugin) ------------------------------------------------------------
  IpcHandler {
    target: "mascot"
    function show(): string { place.hidden = false; return "shown" }
    function hide(): string { place.hidden = true; return "hidden" }
    function toggle(): string { place.hidden = !place.hidden; return place.hidden ? "hidden" : "shown" }
    function poke(): string { root.poke(); return "poked" }
    function cry(clip: string): string { cries.say(clip); return cries.on ? "ok" : "silent" }
    function dance(): string { root.danceElsewhere = false; return root.dance() }
    function size(value: real): string { place.size = Math.max(0.6, Math.min(2.2, value)); return String(place.size) }
    function reset(): string {
      grabArea?.cancelDrag()
      root.land()
      place.size = 1
      if (!selectedScreen) return "no screen"
      root.posX = viewportWidth - mascot.implicitWidth - 40
      root.posY = viewportHeight - mascot.implicitHeight - 40
      root.clampPos()
      root.savePos()
      return "reset"
    }
    function state(): string { return JSON.stringify({ hidden: place.hidden, size: place.size, x: root.posX, y: root.posY, mood: mascot.mood, mascot: root.kind, dancing: root.dancing, cry: cries.clip || undefined }) }
  }
}
