// Focus Lock on the desktop: the lock overlay over a blocked window, and the "started, undo?" toast.
//
// Reads `focus` from state.json (focus.py, Engine.view(pc=True)): `blocked` is the active window the desktop
// gate locked, with its monitor and its place on it. Grace, Not now and Undo go through auren-ctl
// (focus-grace N ID, focus-not-now, focus-undo ID: the session's id, so a tap that lands after it ended does
// nothing). There is no stop: a session never ends early. Blindfold hides Auren, not Focus Lock: the lock
// stays while it's on.
// The look is the mascot bubble's (shell.qml): the theme's colours, a monospace card with an accent edge.
// Words: docs/plans/focus-copy.md, sections 1 and 5.
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland

Scope {
  id: overlay

  property var focusState: null      // state.json `focus` (null: the daemon doesn't send one)
  property bool live: false          // the daemon runs: otherwise nothing shows (no one would lift it)
  property real now: Date.now() / 1000
  property string ctl: ""
  property color bg: "#101315"
  property color fg: "#cacccc"
  property color accent: "#D77757"

  readonly property var f: focusState || ({})
  readonly property bool active: live && f.active === true
  readonly property var blocked: active && f.blocked ? f.blocked : null
  readonly property int bankMinutes: f.bank ? Math.floor((f.bank.seconds || 0) / 60) : 0
  readonly property int maxGrace: Math.min(5, bankMinutes)
  readonly property real undoLeft: active ? (f.undoUntil || 0) - now : 0
  // the grace stepper: what was picked, held inside what the bank allows now
  property int pick: 1
  readonly property int grace: Math.max(1, Math.min(pick, maxGrace))

  function minuteWord(n) { return n === 1 ? "minute" : "minutes" }
  function ordinal(n) {
    var s = (n % 100 >= 10 && n % 100 <= 20) ? "th" : ({ 1: "st", 2: "nd", 3: "rd" })[n % 10] || "th"
    return n + s
  }
  function remaining(seconds) {
    if (seconds <= 0) return "0 min"
    if (seconds < 60) return "<1 min"
    var m = Math.ceil(seconds / 60), h = Math.floor(m / 60)
    return h > 0 ? h + " h" + (m % 60 ? " " + (m % 60) + " min" : "") : m + " min"
  }
  // The keyboard: held while the lock covers a window, so no shortcut reaches the window under it. Not now
  // (or Escape) lets go of it first: Hyprland refuses to focus another window while an exclusive layer holds
  // the keyboard, so asking with the grab up could leave the lock stuck. Then it asks (after `handoff`, for
  // the release to reach the compositor). Focus moved: the gate sees another window and the lock goes. Still
  // the same window under the lock after `rearm`: focus didn't move, and the keyboard is held again.
  property var handing: null           // the address of the blocked window Not now is handing focus away from
  readonly property bool holdKeys: blocked !== null && handing !== blocked.address
  function notNow() {
    if (blocked === null) return
    handing = blocked.address
    rearm.stop()
    handoff.restart()
  }
  Timer { id: handoff; interval: 80; onTriggered: { overlay.run(["focus-not-now"]); rearm.restart() } }
  Timer { id: rearm; interval: 1500; onTriggered: overlay.handing = null }
  // ---- end of the overlay's state (tests/test_focus_overlay.py renders the card with the lines above)
  function run(args) { if (overlay.ctl) Quickshell.execDetached([overlay.ctl].concat(args)) }
  function screenNamed(name) {
    const all = Quickshell.screens
    for (let i = 0; i < all.length; i++) if (all[i].name === name) return all[i]
    return all.length ? all[0] : null
  }

  // ---- the lock: covers the blocked window exactly -------------------------------------------------
  PanelWindow {
    id: lockWin
    // the screen is worked out here, not read back from the window: `visible` reading `screen` loops
    readonly property var target: overlay.blocked ? overlay.screenNamed(overlay.blocked.monitor) : null
    visible: target !== null
    screen: target
    color: "transparent"
    WlrLayershell.namespace: "auren-focus-lock"
    WlrLayershell.layer: WlrLayer.Overlay
    // While it covers a window it holds the keyboard (holdKeys: Escape is Not now; Hyprland's own binds still
    // work). It lets go when the lock goes (another window active, grace started, the session over, the daemon
    // gone) and while Not now hands focus away.
    WlrLayershell.keyboardFocus: overlay.holdKeys ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
    exclusionMode: ExclusionMode.Ignore
    anchors { left: true; top: true }
    margins {
      left: overlay.blocked ? Math.max(0, overlay.blocked.x) : 0
      top: overlay.blocked ? Math.max(0, overlay.blocked.y) : 0
    }
    implicitWidth: overlay.blocked ? Math.max(1, overlay.blocked.w) : 1
    implicitHeight: overlay.blocked ? Math.max(1, overlay.blocked.h) : 1

    Rectangle {
      id: scrim
      objectName: "scrim"
      anchors.fill: parent
      color: Qt.rgba(overlay.bg.r, overlay.bg.g, overlay.bg.b, 0.94)
      focus: true
      Keys.onEscapePressed: overlay.notNow()
      MouseArea { anchors.fill: parent; onClicked: scrim.forceActiveFocus() }   // swallow clicks on the window

      Rectangle {
        id: lockCard
        objectName: "lockCard"
        anchors.centerIn: parent
        width: Math.min(360, parent.width - 32)
        height: lockColumn.implicitHeight + 28
        radius: 10
        color: Qt.rgba(overlay.bg.r, overlay.bg.g, overlay.bg.b, 0.97)
        border.color: Qt.rgba(overlay.accent.r, overlay.accent.g, overlay.accent.b, 0.8)
        border.width: 1

        readonly property string windowName: overlay.blocked ? overlay.blocked.window : ""
        readonly property real sessionLength: Math.max(1, (overlay.f.endsAt || 0) - (overlay.f.startedAt || 0))
        readonly property real secondsLeft: (overlay.f.endsAt || 0) - overlay.now

        Column {
          id: lockColumn
          x: 16
          y: 14
          width: parent.width - 32
          spacing: 6

          Text {
            text: "FOCUS LOCK"
            color: overlay.accent
            font.family: "monospace"
            font.pixelSize: 11
            font.bold: true
            font.letterSpacing: 1.5
          }
          Text {
            objectName: "headline"
            width: parent.width
            text: lockCard.windowName + " is locked for now."
            color: overlay.fg
            font.family: "monospace"
            font.pixelSize: 15
            font.bold: true
            wrapMode: Text.Wrap
          }
          Text {
            objectName: "reasonLine"
            width: parent.width
            text: overlay.remaining(lockCard.secondsLeft) + " left · " + (overlay.f.reason || "")
            color: Qt.rgba(overlay.fg.r, overlay.fg.g, overlay.fg.b, 0.75)
            font.family: "monospace"
            font.pixelSize: 13
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
          }
          // how far the session has come: a hairline in the accent
          Rectangle {
            width: parent.width
            height: 2
            radius: 1
            color: Qt.rgba(overlay.fg.r, overlay.fg.g, overlay.fg.b, 0.12)
            Rectangle {
              height: parent.height
              radius: 1
              color: overlay.accent
              width: parent.width * Math.max(0, Math.min(1, 1 - lockCard.secondsLeft / lockCard.sessionLength))
            }
          }
          Item { width: 1; height: 4 }
          Text {
            objectName: "bankLine"
            text: "Grace bank: " + overlay.bankMinutes + " min available"
            color: overlay.fg
            font.family: "monospace"
            font.pixelSize: 13
          }

          // grace: the stepper and Use, or the no-grace line
          Text {
            visible: overlay.maxGrace >= 1
            text: "Unlock window for (1–5 min)"
            color: Qt.rgba(overlay.fg.r, overlay.fg.g, overlay.fg.b, 0.75)
            font.family: "monospace"
            font.pixelSize: 12
          }
          Row {
            visible: overlay.maxGrace >= 1
            spacing: 8
            Step { objectName: "less"; label: "−"; enabled: overlay.grace > 1; onPressed: overlay.pick = overlay.grace - 1 }
            Text {
              objectName: "picked"
              width: 20
              height: 24
              text: String(overlay.grace)
              color: overlay.fg
              horizontalAlignment: Text.AlignHCenter
              verticalAlignment: Text.AlignVCenter
              font.family: "monospace"
              font.pixelSize: 13
              font.bold: true
            }
            Step { objectName: "more"; label: "+"; enabled: overlay.grace < overlay.maxGrace; onPressed: overlay.pick = overlay.grace + 1 }
            Item { width: 4; height: 1 }
            Button {
              objectName: "useButton"
              label: "Use " + overlay.grace + " " + overlay.minuteWord(overlay.grace)
              filled: true
              onPressed: overlay.run(["focus-grace", String(overlay.grace), String(overlay.f.id)])
            }
          }
          Text {
            objectName: "noGrace"
            visible: overlay.maxGrace < 1
            width: parent.width
            text: "No grace minutes left. " + lockCard.windowName + " unlocks when the session ends."
            color: overlay.fg
            font.family: "monospace"
            font.pixelSize: 13
            wrapMode: Text.Wrap
          }

          Item { width: 1; height: 2 }
          Row {
            width: parent.width
            spacing: 8
            Button { objectName: "notNow"; label: "Not now"; onPressed: overlay.notNow() }
          }
          Text {
            objectName: "triesLine"
            visible: (overlay.f.tries || 0) > 0
            text: overlay.ordinal(overlay.f.tries || 0) + " try this session."
            color: Qt.rgba(overlay.fg.r, overlay.fg.g, overlay.fg.b, 0.55)
            font.family: "monospace"
            font.pixelSize: 12
          }
          Text {
            objectName: "projectionLine"
            visible: (overlay.f.projection || 0) > 0 && overlay.f.status === "active"
            text: "Finish this session: +" + overlay.f.projection + " grace " + overlay.minuteWord(overlay.f.projection)
            color: Qt.rgba(overlay.fg.r, overlay.fg.g, overlay.fg.b, 0.55)
            font.family: "monospace"
            font.pixelSize: 12
          }
        }
      }
    }
    // ---- end of the lock card
  }

  // ---- the first 10 seconds: Focus Lock started, undo --------------------------------------------------
  PanelWindow {
    id: undoWin
    visible: overlay.active && overlay.undoLeft > 0
    color: "transparent"
    WlrLayershell.namespace: "auren-focus-undo"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    exclusionMode: ExclusionMode.Ignore
    anchors { top: true }
    margins { top: 12 }
    implicitWidth: toast.width
    implicitHeight: toast.height

    Rectangle {
      id: toast
      objectName: "undoToast"
      width: toastRow.implicitWidth + 24
      height: 40
      radius: 10
      color: Qt.rgba(overlay.bg.r, overlay.bg.g, overlay.bg.b, 0.97)
      border.color: Qt.rgba(overlay.accent.r, overlay.accent.g, overlay.accent.b, 0.8)
      border.width: 1
      Row {
        id: toastRow
        anchors.centerIn: parent
        spacing: 12
        Text {
          objectName: "undoLine"
          anchors.verticalCenter: parent.verticalCenter
          text: "Focus Lock started. " + Math.max(0, Math.ceil(overlay.undoLeft)) + "s to undo."
          color: overlay.fg
          font.family: "monospace"
          font.pixelSize: 13
        }
        Button { objectName: "undo"; label: "Undo"; filled: true; onPressed: overlay.run(["focus-undo", String(overlay.f.id)]) }
      }
    }
    // ---- end of the toast
  }

  // ---- the buttons: the bubble's, 24 high, radius 6, the accent's edge; filled for the one that acts
  component Button: Rectangle {
    id: button
    property string label: ""
    property bool filled: false
    signal pressed()
    width: Math.max(56, buttonText.implicitWidth + 20)
    height: 24
    radius: 6
    color: filled ? (hover.containsMouse ? Qt.lighter(overlay.accent, 1.1) : overlay.accent)
                  : (hover.containsMouse ? Qt.rgba(overlay.accent.r, overlay.accent.g, overlay.accent.b, 0.15) : "transparent")
    border.color: overlay.accent
    border.width: 1
    Text {
      id: buttonText
      anchors.centerIn: parent
      text: button.label
      color: button.filled ? overlay.bg : overlay.fg
      font.family: "monospace"
      font.pixelSize: 12
      font.bold: true
    }
    MouseArea {
      id: hover
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: button.pressed()
    }
  }

  component Step: Rectangle {
    id: step
    property string label: ""
    signal pressed()
    width: 24
    height: 24
    radius: 6
    opacity: enabled ? 1 : 0.35
    color: stepArea.containsMouse && enabled ? Qt.rgba(overlay.accent.r, overlay.accent.g, overlay.accent.b, 0.15) : "transparent"
    border.color: overlay.accent
    border.width: 1
    Text {
      anchors.centerIn: parent
      text: step.label
      color: overlay.fg
      font.family: "monospace"
      font.pixelSize: 13
      font.bold: true
    }
    MouseArea {
      id: stepArea
      anchors.fill: parent
      hoverEnabled: true
      enabled: step.enabled
      cursorShape: Qt.PointingHandCursor
      onClicked: step.pressed()
    }
  }
}
