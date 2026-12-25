"""Exercise actual FileView load ordering in an isolated mascot, when Wayland/Quickshell are available."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

# It puts a real Quickshell on the developer's display: only when asked (AUREN_REAL_DESKTOP=1).
pytestmark = [
    pytest.mark.skipif(not shutil.which("qs") or not os.environ.get("WAYLAND_DISPLAY"),
                       reason="requires Quickshell and a Wayland session"),
    pytest.mark.skipif(not os.environ.get("AUREN_REAL_DESKTOP"),
                       reason="opens a real Quickshell on the display: AUREN_REAL_DESKTOP=1 to run it"),
    pytest.mark.usefixtures("real_desktop"),
]


@pytest.mark.parametrize(("preferences_exist", "saved_output"), [
    (True, "legacy"),
    (False, "connected"),
    (True, "disconnected"),
])
def test_position_waits_for_preferences_loading_or_failing(tmp_path, preferences_exist, saved_output):
    source = Path(__file__).resolve().parents[1] / "mascot"
    shell = tmp_path / "shell"
    shutil.copytree(source, shell)
    qml = (shell / "shell.qml").read_text()
    # Hold the preferences read until saved state and the default character have loaded. This
    # deterministically exercises the ordering that a slower preferences read can produce.
    qml = qml.replace(
        "  id: root",
        '  id: root\n  property bool auditLoadPreferences: Quickshell.env("AUREN_TEST_RESTART") === "1"',
        1,
    )
    qml = qml.replace(
        '    path: root.configDir + "/mascot.json"',
        '    path: root.auditLoadPreferences ? root.configDir + "/mascot.json" : ""',
        1,
    )
    start = qml.index("  function clicked() {")
    end = qml.index("  // ---- the speech bubble", start)
    qml = qml[:start] + "  function clicked() {}\n\n" + qml[end:]  # never contact the real daemon
    qml = qml.replace('    target: "mascot"', '''    target: "mascot"
    function startupAudit(): string {
      return JSON.stringify({ ready: root.positionReady, placeReady: root.placeReady,
        loadedCharacter: mascotLoader.item !== null, visible: win.visible,
        height: root.viewportHeight, characterHeight: mascot.implicitHeight,
        kind: root.kind, x: root.posX, y: root.posY, screen: root.selectedScreen.name,
        screens: Quickshell.screens.map(s => ({ name: s.name, height: s.height })),
        renderedOnSelection: mascotLoader.parent === win.mascotLayer && win.mascotLayer.parent === win.contentItem,
        opacity: win.mascotLayer.opacity, layered: win.mascotLayer.layer.enabled,
        grabX: Math.round((mascot.grabX + mascot.padX) * root.u),
        grabY: Math.round((mascot.grabY + mascot.padTop) * root.u),
        bubbleScreen: bubbleWin.screen?.name ?? "" })
    }
    function loadAuditPreferences(y: real, screen: string): string {
      place.screen = screen
      place.y = y
      root.auditLoadPreferences = true
      return "ok"
    }
    function wakeAudit(): string {
      root.st = { state: "idle" }
      root.daemonAlive = true
      root.quietSince = root.now
      return "ok"
    }
    function moveAudit(sourceName: string, destinationName: string): string {
      const source = Quickshell.screens.find(s => s.name === sourceName)
      const destination = Quickshell.screens.find(s => s.name === destinationName)
      const sourceArea = outputs.instances.find(w => w.modelData.name === sourceName).dragArea
      sourceArea.grabOffset = Qt.point(45, 45)
      root.moveMascot(source, destination.x - source.x + 15, destination.y - source.y + 15, sourceArea.grabOffset)
      return "ok"
    }
    function dropAudit(): string { root.finishDrag(); return "ok" }
''', 1)
    (shell / "shell.qml").write_text(qml)
    env = dict(os.environ)
    for key, folder in (("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state"),
                        ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache")):
        env[key] = str(tmp_path / folder)
        (tmp_path / folder / "auren").mkdir(parents=True)
    env["AUREN_RUNTIME_DIR"] = str(tmp_path / "runtime")
    if preferences_exist:
        (tmp_path / "config/auren/mascot.json").write_text(json.dumps({"mascot": "veyra", "bubble": False}))
    state_file = tmp_path / "state/auren/mascot.json"
    state_file.write_text(json.dumps({"x": 0, "y": 0, "size": 1, "hidden": False}))

    with (tmp_path / "qs.log").open("w") as log:
        proc = subprocess.Popen(["qs", "-p", str(shell)], env=env, stdout=log, stderr=log)
        try:
            def call(name, *args):
                return subprocess.check_output(
                    ["qs", "-p", str(shell), "ipc", "call", "--", "mascot", name, *map(str, args)],
                    text=True, stderr=subprocess.DEVNULL, timeout=3,
                )

            def audit():
                return json.loads(call("startupAudit"))

            def wait_for(predicate):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    assert proc.poll() is None, (tmp_path / "qs.log").read_text()
                    try:
                        value = predicate()
                    except (subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError):
                        value = False
                    if value:
                        return value
                    time.sleep(0.02)
                pytest.fail("mascot startup timed out: " + (tmp_path / "qs.log").read_text())

            before = wait_for(lambda: (s if (s := audit())["placeReady"] and s["loadedCharacter"] and s["height"] else False))
            time.sleep(0.05)  # let pending callLater restoration attempts run
            assert not audit()["ready"] and not audit()["visible"]
            screens = before["screens"]
            selected = screens[-1] if saved_output == "connected" else screens[0]
            saved_name = {"legacy": "", "connected": selected["name"], "disconnected": "__unplugged__"}[saved_output]
            desired_y = selected["height"] - 108  # Veyra's bottom-edge position at size 1
            call("loadAuditPreferences", desired_y, saved_name)
            after = wait_for(lambda: (s if (s := audit())["ready"] and s["visible"] else False))
            assert after["kind"] == ("veyra" if preferences_exist else "auren")
            expected_y = min(desired_y, after["height"] - after["characterHeight"])
            assert after["y"] == expected_y
            assert after["screen"] == selected["name"]
            wait_for(lambda: (saved := json.loads(state_file.read_text()))["y"] == expected_y
                     and saved["screen"] == selected["name"])

            if saved_output == "legacy" and len(screens) > 1:
                # Exercise production positioning across the actual output layout with a fixed
                # gesture origin. These calls feed coordinates directly and generate no input events.
                origin = selected["name"]
                # Cross outputs while the character is fading back in from the offline state.
                wait_for(lambda: audit()["opacity"] == 0.4)
                call("wakeAudit")
                wait_for(lambda: 0.4 < audit()["opacity"] < 0.9)
                for step, destination in enumerate([*screens[1:], screens[0], screens[-1]]):
                    call("moveAudit", origin, destination["name"])
                    moved = audit()
                    assert (moved["x"], moved["y"]) == (-30, -30)
                    if step == 0:
                        assert moved["layered"]
                    assert moved["screen"] == destination["name"]
                    assert moved["bubbleScreen"] == destination["name"]
                    assert moved["renderedOnSelection"]
                    assert json.loads(state_file.read_text())["screen"] == origin
                wait_for(lambda: not audit()["layered"])
                assert "Cannot use same item on different windows" not in (tmp_path / "qs.log").read_text()
                call("dropAudit")
                released = audit()
                assert (released["grabX"], released["grabY"]) == (45, 45)
                wait_for(lambda: (saved := json.loads(state_file.read_text()))["screen"] == screens[-1]["name"]
                         and (saved["x"], saved["y"]) == (0, 0))

                proc.terminate()
                proc.wait(timeout=3)
                proc = subprocess.Popen(["qs", "-p", str(shell)], env={**env, "AUREN_TEST_RESTART": "1"},
                                        stdout=log, stderr=log)
                restarted = wait_for(lambda: (s if (s := audit())["ready"] and s["visible"] else False))
                assert restarted["screen"] == screens[-1]["name"]
                assert (restarted["x"], restarted["y"]) == (0, 0)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
