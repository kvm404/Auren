// Auren's mascot on macOS: the same characters as shell.qml (Omarchy's Quickshell version), in two
// plain Qt windows hosted by src/auren/mac/mascot.py (PySide6). That host gives this file `auren`:
//
//   auren.state        the daemon's state.json, parsed    auren.level      mic or voice loudness, 0..1
//   auren.alive        the daemon is running              auren.prefs      ~/.config/auren/mascot.json
//   auren.place        position, size, hidden (~/.local/state/auren/mascot.json)
//   auren.talkKey      the talk key as macOS writes it (⌃⌥A)
//   auren.ctl(cmd)     run an auren-ctl command           auren.savePlace(x, y, size, hidden)
//   auren.startDaemon()                                   auren.pin(window)  float on every Space
//   auren.screenArea(x, y)  the usable part of the screen at a point (or the nearest)   auren.screens (changes)
//   auren.cursor()     where the pointer is (screen coordinates, like the windows')
//   auren.placeReset   (signal) the menu's Reset: back to the default corner
//
// The mascot's window is just its own size (plus room to stretch, for one that does: MascotBase.reach)
// and moves when it's dragged (macOS lets clicks through the transparent parts). The bubble is a second
// window beside it that ignores the mouse, except while it shows Yes and No. Changes to the bubble's
// look belong in shell.qml too.
import QtQuick
import QtQuick.Window
import "mascots/veyra"
import "mascots/auren"
import "mascots/neri"

Item {
  id: root

  readonly property var prefs: auren.prefs
  readonly property var st: auren.state
  readonly property bool daemonAlive: auren.alive
  readonly property string mood: daemonAlive ? (st.state || "idle") : "off"
  readonly property real level: auren.level
  readonly property string key: auren.talkKey

  // the macOS look: dark card, Auren's orange
  property color bg: "#1c1c1e"
  property color fg: "#e5e5e7"
  property color accent: "#D77757"

  // ---- idle: fade, then sleep --------------------------------------------------------------------
  property real quietSince: Date.now() / 1000
  property real now: Date.now() / 1000
  Timer { interval: 1000; running: true; repeat: true; onTriggered: root.now = Date.now() / 1000 }
  onMoodChanged: if (mood !== "idle") quietSince = Date.now() / 1000
  onHoveredChanged: quietSince = Date.now() / 1000
  onDraggingChanged: quietSince = Date.now() / 1000
  readonly property bool active: mood !== "idle" && mood !== "off"
  readonly property bool awaiting: mood === "idle" && st.awaiting === true && (st.until || 0) > now
  readonly property bool quiet: !active && !awaiting && !hovered && !dragging && !mascot.dancing
  readonly property bool drowsy: quiet && now - quietSince > (prefs.fadeAfter || 12)
  readonly property bool asleep: (quiet && now - quietSince > (prefs.sleepAfter || 240)) || mood === "off"

  // ---- the character -------------------------------------------------------------------------
  property bool hovered: false
  property bool dragging: false
  readonly property real size: Math.max(0.6, Math.min(2.2, auren.place.size || 1))
  readonly property real u: Math.round(6 * size * 2) / 2
  readonly property string kind: ["auren", "veyra", "neri"].indexOf(prefs.mascot) >= 0 ? prefs.mascot : "auren"
  readonly property Item mascot: mascotLoader.item || placeholder
  Item { id: placeholder; property real u: 6; property real padX: 4; property real padTop: 6; implicitWidth: 144; implicitHeight: 108
         property Item hitbox: placeholder; property real bubbleAnchorY: 0; property string mood: "idle"
         property bool dancing: false
         function poke() {} function dance() { return false } function stopDance() {} }
  Component { id: veyraComponent; Veyra {} }
  Component { id: aurenComponent; Auren {} }
  Component { id: neriComponent; Neri {} }
  function bindMascot(m) {
    m.u = Qt.binding(() => root.u)
    m.mood = Qt.binding(() => root.mood === "off" ? "idle" : root.mood)
    m.off = Qt.binding(() => root.mood === "off")
    m.level = Qt.binding(() => root.level)
    m.drowsy = Qt.binding(() => root.drowsy)
    m.asleep = Qt.binding(() => root.asleep)
    m.sleepAnimation = Qt.binding(() => prefs.sleepAnimation !== false)
    m.mouse = Qt.binding(() => root.st.mouse === true)
    m.awaiting = Qt.binding(() => root.awaiting)
    m.hovered = Qt.binding(() => root.hovered)
    m.watching = Qt.binding(() => root.cursorMoving)
    m.pointerX = Qt.binding(() => (root.hovered ? area.mouseX : root.cursorX - win.x - area.x) / Math.max(1, area.width))
    m.pointerY = Qt.binding(() => (root.hovered ? area.mouseY : root.cursorY - win.y - area.y) / Math.max(1, area.height))
    m.placeX = Qt.binding(() => root.posX / root.u)
    m.placeY = Qt.binding(() => root.posY / root.u)
    m.grabX = Qt.binding(() => area.grabAt.x / root.u - m.padX)
    m.grabY = Qt.binding(() => area.grabAt.y / root.u - m.padTop)
    m.dragging = Qt.binding(() => root.dragging)
  }

  // ---- dancing ------------------------------------------------------------------------------------
  // `auren-ctl dance`, or "dance" said to it: the daemon notes when it was asked in state.json, and it starts
  // once Auren is done talking. Its window is only as big as itself, so here it dances on the spot.
  property real danced: 0
  function danceIfAsked() {
    var asked = st.dance || 0
    if (!asked || asked === danced || Date.now() / 1000 - asked > 30) return
    if (win.visible && !area.pressed && mascot.dance()) danced = asked
  }
  Connections { target: root.mascot; function onDancingChanged() { root.quietSince = Date.now() / 1000 } }

  // ---- the pointer anywhere on screen: the eyes follow it ---------------------------------------
  // The window only hears the pointer over the mascot, so ask the host where it is, 20 times a second,
  // while the eyes would follow it: idle or speaking, neither faded nor asleep. They follow while it
  // moves, then go back to glancing around (as in shell.qml).
  property real cursorX: 0
  property real cursorY: 0
  property real cursorMovedAt: 0
  readonly property bool cursorMoving: cursorMovedAt > 0 && now - cursorMovedAt < 4
  Timer {
    interval: 50
    repeat: true
    running: win.visible && !root.drowsy && !root.asleep && !root.dragging && (root.mood === "idle" || root.mood === "speaking")
    onTriggered: {
      var p = auren.cursor()
      if (p.x === root.cursorX && p.y === root.cursorY) return
      root.cursorX = p.x
      root.cursorY = p.y
      root.cursorMovedAt = Date.now() / 1000
    }
  }

  // ---- where it is -----------------------------------------------------------------------------
  // posX/posY is the mascot's own corner, and what's saved; its window starts `room` further out.
  readonly property int room: Math.ceil((mascot.reach || 0) * mascot.u)
  property int roomWas: 0
  readonly property real posX: win.x + room
  readonly property real posY: win.y + room
  function moveTo(p) { win.x = p.x - room; win.y = p.y - room }
  function refit() {                                    // the mascot or its size changed: same place, kept on screen
    if (roomWas !== room) { win.x += roomWas - room; win.y += roomWas - room; roomWas = room }
    if (!dragging) moveTo(clamp(posX, posY))
  }
  onRoomChanged: refit()
  // One screen's usable part (no menu bar or Dock), from the host: Screen's desktopAvailable* is all the
  // screens together, which put the mascot off to the side of a Mac with a second display.
  function usable(x, y) { var a = auren.screenArea(x, y); return Qt.rect(a.x, a.y, a.width, a.height) }
  readonly property rect desk: { auren.screens; return usable(win.x + win.width / 2, win.y + win.height / 2) }
  function clamp(x, y) {                                // kept on the screen its middle is on (or the nearest)
    var w = mascot.implicitWidth, h = mascot.implicitHeight, d = usable(x + w / 2, y + h / 2)
    return Qt.point(Math.max(d.x, Math.min(d.x + d.width - w, x)), Math.max(d.y, Math.min(d.y + d.height - h, y)))
  }
  function home() {
    var p = auren.place
    if (isFinite(p.x) && isFinite(p.y) && !(p.x === -1 && p.y === -1)) return clamp(p.x, p.y)   // a screen left of the main one is at x < 0
    var d = usable(1, 1)                                  // the main screen (its top left is 0, 0)
    return clamp(d.x + d.width - mascot.implicitWidth - 40, d.y + d.height - mascot.implicitHeight - 40)
  }
  Connections {                                         // a display was unplugged or moved: come back on screen
    target: auren
    function onScreensChanged() { if (!root.dragging) root.moveTo(root.clamp(root.posX, root.posY)) }
    function onPlaceReset() { Qt.callLater(() => root.moveTo(root.home())) }   // after the size
  }
  function save() { auren.savePlace(posX, posY, root.size, auren.place.hidden === true) }

  Window {
    id: win
    title: "Auren mascot"
    transientParent: null      // shown by itself: the root is an Item, not a window
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
           | Qt.NoDropShadowWindowHint
    color: "transparent"
    width: root.mascot.implicitWidth + 2 * root.room
    height: root.mascot.implicitHeight + 2 * root.room
    visible: auren.place.hidden !== true
    Component.onCompleted: { root.roomWas = root.room; root.moveTo(root.home()); auren.pin(win) }
    onVisibleChanged: if (visible) auren.pin(win)
    onWidthChanged: root.refit()
    onHeightChanged: root.refit()

    Item {
      id: holder
      anchors.fill: parent
      opacity: root.mood === "off" ? 0.4 : root.drowsy ? (root.prefs.idleOpacity || 0.45) : 1
      Behavior on opacity { NumberAnimation { duration: 700; easing.type: Easing.InOutQuad } }
      layer.enabled: opacity < 0.999

      Loader {
        id: mascotLoader
        x: root.room
        y: root.room
        sourceComponent: root.kind === "veyra" ? veyraComponent : root.kind === "neri" ? neriComponent : aurenComponent
        onLoaded: root.bindMascot(item)
      }

      MouseArea {
        id: area
        x: root.room + root.mascot.hitbox.x + root.mascot.padX * root.mascot.u
        y: root.room + root.mascot.hitbox.y + root.mascot.padTop * root.mascot.u
        width: root.mascot.hitbox.width
        height: root.mascot.hitbox.height
        hoverEnabled: true
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        cursorShape: root.dragging ? Qt.ClosedHandCursor : Qt.PointingHandCursor
        property point pressAt: Qt.point(0, 0)
        property point startAt: Qt.point(0, 0)
        property point grabAt: Qt.point(0, 0)        // where on the mascot it is held
        property bool caught: false                  // pressed in the middle of a dance: a click only ends the dance
        onEntered: root.hovered = true
        onExited: root.hovered = false
        onPressed: (mouse) => {
          caught = root.mascot.dancing
          root.mascot.stopDance()
          pressAt = mapToGlobal(mouse.x, mouse.y)
          startAt = Qt.point(root.posX, root.posY)
          grabAt = Qt.point(area.x - root.room + mouse.x, area.y - root.room + mouse.y)
        }
        onPositionChanged: (mouse) => {
          if (!(mouse.buttons & Qt.LeftButton)) return
          var g = mapToGlobal(mouse.x, mouse.y)
          var dx = g.x - pressAt.x, dy = g.y - pressAt.y
          if (!root.dragging && dx * dx + dy * dy <= 36) return
          root.dragging = true
          root.moveTo(root.clamp(startAt.x + dx, startAt.y + dy))
        }
        onReleased: (mouse) => {
          if (root.dragging) { root.dragging = false; root.save(); return }
          if (caught) return
          if (mouse.button === Qt.LeftButton) root.clicked()
          else root.mascot.poke()
        }
        onCanceled: if (root.dragging) { root.dragging = false; root.save() }
        onWheel: (wheel) => {
          if (wheel.angleDelta.y === 0) return
          var f = wheel.angleDelta.y > 0 ? 1.1 : 1 / 1.1
          auren.savePlace(root.posX, root.posY, Math.max(0.6, Math.min(2.2, root.size * f)), false)
        }
      }
    }
  }

  function answer(yes) { auren.ctl(yes ? "yes" : "no") }

  function clicked() {
    if (mood === "off") {
      auren.startDaemon()
      mascot.poke()
    } else if (mood === "speaking" || mood === "thinking" || mood === "working") {
      auren.ctl("cancel")
    } else if (mood === "idle" || mood === "listening") {
      auren.ctl("talk")
    } else {
      mascot.poke()
    }
  }

  // ---- the speech bubble (as in shell.qml, with this Mac's talk key) ---------------------------------
  property string lastCaption: ""
  property real captionUntil: 0
  readonly property string bubbleText: {
    if (prefs.bubble === false || dragging) return ""
    var d = st.detail || ""
    switch (mood) {
      case "listening":
        if (st.remind) return (d || "Still listening…") + "\nPress " + key + " to send"
        return d || (st.fresh ? "Fresh start · listening…" : "Listening…")
                    + (st.autosend ? "\nPause or press again to send" : "\nPress again to send")
      case "thinking": return (st.transcript || d || "Thinking…") + "\nPress " + key + " to stop"
      case "working": return (d || "Working…") + "\nPress " + key + " to stop"
      case "speaking": return d
      case "error": return d ? "Oops: " + d : "Something went wrong"
      case "starting": return "Waking up…"
    }
    if (awaiting) return (st.question || "Waiting for your answer") + "\nOr " + key + ", then say yes or no"
    if (mood === "idle" && d === "heard nothing" && now - (st.since || 0) < 3) return "Didn't catch that"
    if (mood === "idle" && d === "cancelled" && now - (st.since || 0) < 2.5) return "Stopped"
    if (mood === "idle" && now < captionUntil) return lastCaption
    if (hovered && hoverHint.shown && !mascot.dancing) return mood === "off" ? "Auren is off: click to start" : "Click to talk · drag · scroll to resize"
    return ""
  }
  readonly property var bubbleHints: ["Press again to send", "Pause or press again to send", "Press " + key + " to send",
                                      "Press " + key + " to stop", "Or " + key + ", then say yes or no"]
  readonly property string bubbleHint: {
    for (var i = 0; i < bubbleHints.length; i++)
      if (bubbleText.endsWith("\n" + bubbleHints[i])) return bubbleHints[i]
    return ""
  }
  readonly property string bubbleBody: bubbleHint ? bubbleText.slice(0, bubbleText.length - bubbleHint.length - 1) : bubbleText
  readonly property bool bubbleMuted: mood === "thinking" || mood === "working" || mood === "starting"
                                     || (mood === "listening" && !st.detail && !st.remind) || (hovered && !active && !awaiting)
  property string spokeLast: ""
  onStChanged: {
    Qt.callLater(root.danceIfAsked)
    if (st.state === "speaking" && st.detail) spokeLast = st.detail
    if (st.state === "idle" && spokeLast) {
      lastCaption = spokeLast
      captionUntil = Date.now() / 1000 + 2.5
      spokeLast = ""
    }
  }
  Timer { id: hoverHint; property bool shown: false; interval: 700; running: root.hovered; onRunningChanged: if (running) shown = false; onTriggered: shown = true }

  Window {
    id: bubbleWin
    transientParent: null
    title: "Auren bubble"
    visible: win.visible && root.bubbleText !== ""
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
           | Qt.NoDropShadowWindowHint | (root.awaiting ? 0 : Qt.WindowTransparentForInput)
    color: "transparent"
    onVisibleChanged: if (visible) auren.pin(bubbleWin)
    onFlagsChanged: if (visible) Qt.callLater(() => auren.pin(bubbleWin))   // new flags reset the window's level

    readonly property real mascotCenter: root.posX + root.mascot.implicitWidth / 2
    readonly property real tall: card.height + tail.height
    // Set after the layout pass, not bound: on macOS reading the bubble's height mid-layout fed back into
    // itself (a binding loop in the mascot log, even with a delayed Binding)
    property bool above: false
    function placeAbove() { above = root.posY + root.mascot.bubbleAnchorY - tall > root.desk.y }
    onTallChanged: Qt.callLater(placeAbove)
    Connections { target: win; function onYChanged() { Qt.callLater(bubbleWin.placeAbove) } }
    Connections { target: root.mascot; ignoreUnknownSignals: true; function onBubbleAnchorYChanged() { Qt.callLater(bubbleWin.placeAbove) } }
    Connections {
      target: root
      function onDeskChanged() { Qt.callLater(bubbleWin.placeAbove) }
      function onMascotChanged() { Qt.callLater(bubbleWin.placeAbove) }
    }
    Component.onCompleted: Qt.callLater(placeAbove)
    readonly property QtObject margins: QtObject { readonly property real left: bubbleWin.x }
    x: Math.max(root.desk.x + 6, Math.min(root.desk.x + root.desk.width - width - 6, mascotCenter - width / 2))
    y: above ? root.posY + root.mascot.bubbleAnchorY - tall : root.posY + root.mascot.implicitHeight - root.mascot.u
    width: card.width
    height: tall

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
            font.family: "Menlo"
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
                  font.family: "Menlo"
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
}
