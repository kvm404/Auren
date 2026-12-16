import QtQuick
import QtTest
import "../../mascot/mascots/common"

// The pointer can be anywhere relative to the body: the bar panel measures it from its card, and the
// desktop mascot follows it across the screen. The eyes must stay on the face and point towards it.
// Both mascots take lookX/lookY from MascotBase.
Item {
  width: 400; height: 400

  MascotBase { id: base; hovered: true }
  MascotBase { id: watcher; watching: true }
  MascotBase { id: broken }

  TestCase {
    name: "MascotEyes"
    when: windowShown

    function look(m, x, y) {
      m.pointerX = x
      m.pointerY = y
      tryCompare(m, "lookX", Math.max(-1, Math.min(1, (x - 0.5) * 2)))
      tryCompare(m, "lookY", Math.max(-1, Math.min(1, (y - 0.5) * 2)))
    }
    function test_pointer_outside_the_body_keeps_eyes_in_range() {
      var d = { m: base }
      look(d.m, -0.4, 0.5)      // left of the body
      compare(d.m.lookX, -1)
      look(d.m, 3.5, 0.5)       // right of the body
      compare(d.m.lookX, 1)
      look(d.m, 0.5, -2)
      compare(d.m.lookY, -1)
      look(d.m, 0.5, 2)
      compare(d.m.lookY, 1)
      look(d.m, 0.25, 0.5)      // inside: unchanged
      fuzzyCompare(d.m.lookX, -0.5, 0.001)
    }
    function test_far_pointer_points_the_eyes_towards_it() {
      base.pointerX = 10.5      // far down-right, diagonally
      base.pointerY = 10.5
      tryVerify(() => Math.abs(base.lookX - Math.SQRT1_2) < 0.001 && Math.abs(base.lookY - Math.SQRT1_2) < 0.001)
    }
    function test_an_error_has_no_smile_on_it() {
      broken.cheer()
      verify(broken.happy)
      broken.mood = "error"
      verify(!broken.happy)
      compare(broken.eyeShape, "sad")
      broken.poke()                     // a click still makes it hop, not smile
      verify(!broken.happy)
    }
    function test_watching_follows_only_when_idle_or_speaking() {
      watcher.pointerX = -5     // far left
      watcher.pointerY = 0.5
      watcher.mood = "idle"
      tryCompare(watcher, "lookX", -1)
      watcher.mood = "speaking"
      tryCompare(watcher, "lookX", -1)
      watcher.mood = "thinking"         // keeps its own look: up
      tryCompare(watcher, "lookY", -0.9)
      watcher.mood = "idle"
      watcher.drowsy = true             // faded: doesn't watch
      verify(!watcher.followPointer)
      watcher.drowsy = false
      verify(watcher.followPointer)
      watcher.watching = false          // pointer still: back to glancing
      verify(!watcher.followPointer)
    }
  }
}
