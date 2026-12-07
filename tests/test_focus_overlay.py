"""Render the production Focus Lock overlay (mascot/FocusOverlay.qml) in Qt: the copy, the grace stepper and
the auren-ctl commands its buttons run. Quickshell's windows are left out, as in test_mascot_bubble.py, so the
same checks run headless."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

QT_RUNNER = "/usr/lib/qt6/bin/qmltestrunner"
if not Path(QT_RUNNER).is_file():
    QT_RUNNER = shutil.which("qmltestrunner")

NOW = 1_765_090_000

CHECKS = r"""
  TestCase {
    name: "FocusOverlay"
    when: windowShown
    function session(extra) {
      var s = { active: true, id: "f00d1234", now: %(now)d, reason: "Finish the DBMS assignment", startedAt: %(now)d - 1080,
                endsAt: %(now)d + 2520, undoUntil: 0, tries: 2, status: "active", projection: 2,
                bank: { seconds: 900 },
                blocked: { window: "YouTube", address: "0x5a", monitor: "", x: 0, y: 0, w: 900, h: 600 } }
      for (var k in extra) s[k] = extra[k]
      return s
    }
    function settle() { wait(0); waitForPolish(lockColumn); waitForPolish(toastRow) }   // clicks land where things are
    function init() {
      handoff.stop(); rearm.stop(); overlay.handing = null
      overlay.ran = []; overlay.pick = 1; overlay.focusState = session({}); settle()
    }
    function find(name) { return findChild(lockWin, name) || findChild(toastBox, name) }

    function test_the_lock_reads_as_the_copy() {
      verify(overlay.blocked !== null)
      compare(find("headline").text, "YouTube is locked for now.")
      compare(find("reasonLine").text, "42 min left · Finish the DBMS assignment")
      compare(find("bankLine").text, "Grace bank: 15 min available")
      compare(find("useButton").label, "Use 1 minute")
      compare(find("triesLine").text, "2nd try this session.")
      compare(find("projectionLine").text, "Finish this session: +2 grace minutes")
      verify(!find("noGrace").visible)
      var card = find("lockCard")
      verify(card.height <= lockWin.height && card.width <= lockWin.width, "the card fits the window")
    }
    function test_grace_steps_from_one_to_five_and_uses_what_was_picked() {
      verify(!find("less").enabled)
      for (var i = 0; i < 7; i++) mouseClick(find("more"))
      compare(find("picked").text, "5"); verify(!find("more").enabled)
      compare(find("useButton").label, "Use 5 minutes")
      mouseClick(find("less"))
      mouseClick(find("useButton"))
      compare(overlay.ran, [["focus-grace", "4", "f00d1234"]])
    }
    function test_the_stepper_stops_at_the_bank() {
      overlay.focusState = session({ bank: { seconds: 3 * 60 + 59 } }); settle()
      for (var i = 0; i < 5; i++) mouseClick(find("more"))
      compare(find("picked").text, "3")
      overlay.focusState = session({ bank: { seconds: 120 } }); settle()   // the bank shrank: the pick follows
      compare(find("useButton").label, "Use 2 minutes")
    }
    function test_no_grace_left() {
      overlay.focusState = session({ bank: { seconds: 59 } }); settle()
      verify(find("noGrace").visible)
      compare(find("noGrace").text, "No grace minutes left. YouTube unlocks when the session ends.")
      verify(!find("useButton").visible)
    }
    function test_not_now_lets_go_of_the_keyboard_before_it_asks_and_holds_it_again_if_focus_stayed() {
      compare(lockWin.keyboard, "exclusive")
      mouseClick(find("notNow"))
      compare(lockWin.keyboard, "none")                                   // let go first...
      compare(overlay.ran, [])
      tryVerify(function() { return overlay.ran.length === 1 }, 1000)     // ...then asked
      compare(overlay.ran, [["focus-not-now"]])
      verify(overlay.blocked !== null && overlay.blocked.address === "0x5a")
      compare(lockWin.keyboard, "none")                                   // still let go while focus moves
      // Hyprland didn't move focus: the same window is still under the lock, so it holds the keyboard again
      tryVerify(function() { return lockWin.keyboard === "exclusive" }, 3000)
    }
    function test_escape_is_not_now_and_the_lock_goes_when_focus_moves() {
      find("scrim").forceActiveFocus(); keyClick(Qt.Key_Escape)
      compare(lockWin.keyboard, "none")
      tryVerify(function() { return overlay.ran.length === 1 }, 1000)
      compare(overlay.ran, [["focus-not-now"]])
      overlay.focusState = session({ blocked: null }); settle()            // the gate: another window is active
      wait(1700)                                                          // past the re-arm
      compare(lockWin.keyboard, "none")
      overlay.focusState = session({ blocked: { window: "Reddit", address: "0x6b", monitor: "", x: 0, y: 0,
                                                w: 900, h: 600 } }); settle()
      compare(lockWin.keyboard, "exclusive")                              // a window blocked later: held
    }
    function test_another_window_blocked_during_the_handoff_is_held_at_once() {
      mouseClick(find("notNow"))
      compare(lockWin.keyboard, "none")
      overlay.focusState = session({ blocked: { window: "Reddit", address: "0x6b", monitor: "", x: 0, y: 0,
                                                w: 900, h: 600 } }); settle()
      compare(lockWin.keyboard, "exclusive")
    }
    function test_the_undo_toast() {
      overlay.focusState = session({ undoUntil: %(now)d + 7, blocked: null }); settle()
      verify(overlay.undoLeft > 0 && overlay.blocked === null)
      compare(find("undoLine").text, "Focus Lock started. 7s to undo.")
      mouseClick(find("undo"))
      compare(overlay.ran, [["focus-undo", "f00d1234"]])
    }
    function test_nothing_shows_when_not_live_or_idle() {
      overlay.live = false; settle()
      verify(overlay.blocked === null && overlay.undoLeft <= 0)
      overlay.live = true
      overlay.focusState = { active: false, bank: { seconds: 900 } }; settle()
      verify(overlay.blocked === null)
    }
    function test_the_keyboard_is_held_only_while_a_window_is_covered() {
      compare(lockWin.keyboard, "exclusive")
      overlay.focusState = session({ blocked: null }); settle()            // another window, or grace started
      compare(lockWin.keyboard, "none")
      overlay.focusState = session({}); settle()
      compare(lockWin.keyboard, "exclusive")
      overlay.focusState = { active: false, bank: { seconds: 900 } }; settle()   // the session ended
      compare(lockWin.keyboard, "none")
      overlay.focusState = session({}); overlay.live = false; settle()     // the daemon is gone
      compare(lockWin.keyboard, "none")
      overlay.live = true; settle()
    }
    function test_ordinals_and_time_left() {
      var want = { 1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 11: "11th", 12: "12th", 13: "13th", 21: "21st", 112: "112th" }
      for (var n in want) compare(overlay.ordinal(Number(n)), want[n])
      compare(overlay.remaining(30), "<1 min"); compare(overlay.remaining(3600), "1 h")
      compare(overlay.remaining(5430), "1 h 31 min")
    }
  }
"""


def scene(qml: str) -> str:
    """The overlay's state and helpers, its lock card and toast, and its buttons, from the production file."""
    def cut(start: str, end: str) -> str:
        return qml[qml.index(start):qml.index(end)]
    state = cut("  property var focusState:", "  // ---- end of the overlay's state")
    card = cut("    Rectangle {\n      id: scrim", "    // ---- end of the lock card")
    toast = cut("    Rectangle {\n      id: toast", "    // ---- end of the toast")
    # the lock window's keyboard binding, as written, with Quickshell's enum and the screen stood in for
    keyboard = re.search(r"\n    WlrLayershell\.keyboardFocus: (.+)\n", cut("    id: lockWin", "    Rectangle {")).group(1)
    keyboard = keyboard.replace("WlrKeyboardFocus.", "kb.")
    buttons = qml[qml.index("  // ---- the buttons"):qml.rindex("}")]
    return ("import QtQuick\nimport QtTest\nItem {\n  width: 900; height: 700\n"
            "  Item {\n    id: overlay\n" + state.replace("property bool live: false", "property bool live: true")
            .replace("property real now: Date.now() / 1000", f"property real now: {NOW}")
            + "    property var ran: []\n    function run(args) { ran.push(args) }\n" + buttons + "  }\n"
            "  Item {\n    id: lockWin\n    width: 900; height: 600\n"
            "    readonly property var kb: ({ Exclusive: \"exclusive\", None: \"none\", OnDemand: \"ondemand\" })\n"
            "    readonly property var target: overlay.blocked ? ({}) : null\n"
            f"    readonly property string keyboard: {keyboard}\n" + card + "  }\n"
            "  Item {\n    id: toastBox\n    y: 610; width: 900; height: 60\n" + toast + "  }\n"
            + CHECKS % {"now": NOW} + "}\n")


@unittest.skipUnless(QT_RUNNER, "requires the Qt QML test runner")
class TestFocusOverlay(unittest.TestCase):
    def test_copy_stepper_and_commands(self):
        qml = (Path(__file__).resolve().parents[1] / "mascot/FocusOverlay.qml").read_text()
        with tempfile.TemporaryDirectory(prefix="auren-focus-overlay-test-") as folder:
            (Path(folder) / "tst_focus_overlay.qml").write_text(scene(qml))
            result = subprocess.run(
                [QT_RUNNER, "-input", folder],
                capture_output=True,
                text=True,
                timeout=20,
                env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def test_blindfold_does_not_lift_the_lock():
    shell = (Path(__file__).resolve().parents[1] / "mascot/shell.qml").read_text()
    wiring = shell[shell.index("  FocusOverlay {"):]
    wiring = wiring[:wiring.index("  }")]
    assert re.search(r"\n    live: root\.daemonAlive\s", wiring) and "blindfold" not in wiring


if __name__ == "__main__":
    unittest.main()
