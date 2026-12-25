import QtQuick
import QtTest
import "../../mascot/mascots/auren"
import "../../mascot/mascots/veyra"
import "../../mascot/mascots/neri"

// Every mascot's mouth takes the shape it is told (jaw, lips), not the loudness, and moves fast enough to shut
// between syllables.
Item {
  width: 400; height: 400

  Auren { id: auren; mood: "speaking"; level: 0.8; jaw: 0; lips: 0.5 }
  Veyra { id: veyra; mood: "speaking"; level: 0.8; jaw: 0; lips: 0.5 }
  Neri { id: neri; mood: "speaking"; level: 0.8; jaw: 0; lips: 0.5 }

  TestCase {
    name: "MascotLips"
    when: windowShown

    function test_the_mouth_follows_jaw_and_lips_data() {
      return [{ tag: "auren", m: auren, open: "mouthOpen", wide: "lipsNow" },
              { tag: "veyra", m: veyra, open: "mouthOpen", wide: "lipsNow" },
              { tag: "neri", m: neri, open: "mouthO", wide: "mouthW" }]
    }
    function test_the_mouth_follows_jaw_and_lips(d) {
      tryVerify(() => d.m.wSpeak > 0.99)
      wait(300)
      verify(d.m[d.open] < 0.05)            // loud, but "mm": shut
      d.m.jaw = 1
      tryVerify(() => d.m[d.open] > 0.9, 400)
      d.m.lips = 1
      tryVerify(() => d.m[d.wide] > 0.9, 500)
      d.m.lips = 0
      tryVerify(() => d.m[d.wide] < 0.1, 500)
      d.m.jaw = 0
      tryVerify(() => d.m[d.open] < 0.1, 400)
    }
  }
}
