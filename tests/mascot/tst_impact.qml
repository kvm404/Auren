import QtQuick
import QtTest
import "../../mascot"
import "../../mascot/mascots/common"
import "../../mascot/mascots/auren"
import "../../mascot/mascots/veyra"
import "../../mascot/mascots/neri"

Item {
  Component { id: robot; Auren { sleepAnimation: false } }
  Component { id: fox; Veyra {} }
  Component { id: jelly; Neri { voiceBox: Cries {} } }
  MascotFlight {
    id: flight
    screens: [{ x: 0, y: 0, width: 800, height: 600 }, { x: 800, y: 0, width: 600, height: 400 }]
  }
  MascotFlight {
    id: stacked
    screens: [{ x: 0, y: 0, width: 800, height: 600 }, { x: 200, y: 600, width: 600, height: 400 }]
  }
  SignalSpy { id: hits; target: flight; signalName: "bumped" }

  SignalSpy { id: finishes; target: flight; signalName: "throwFinished" }

  TestCase {
    name: "MascotImpact"

    function test_brace_at_projected_contact() {
      // Right edge at 752. The opening ends at y=361 for the body's centre.
      flight.release(722, 380, 1000, -1000)
      compare(flight.brace, 0)
      flight.release(722, 340, 1000, 1000)
      verify(flight.brace > 0)
      compare(flight.px, 722)
      compare(flight.py, 340)
      compare(flight.vx, 1000)
      compare(flight.vy, 1000)
      flight.grab()
      compare(flight.brace, 0)
      stacked.release(230, 531, 1000, 1000)
      compare(stacked.brace, 0)
      stacked.release(260, 531, -1000, 1000)
      verify(stacked.brace > 0)
      stacked.halt()
      flight.release(106, 200, -1000, 0) // drag keeps it just beyond 60 ms
      compare(flight.brace, 0)
      flight.step(0.02)
      verify(flight.brace > 0)
      flight.halt()
      compare(flight.brace, 0)
    }

    function test_seam_clearance() {
      hits.clear()
      flight.release(722, 393, 1000, -1000)
      for (let i = 0; i < 5; i++) {
        compare(flight.brace, 0)
        flight.step(0.02)
      }
      verify(flight.px > 800)
      compare(hits.count, 0)
      flight.release(722, 320, 1000, 1000)
      verify(flight.brace > 0)
      for (let i = 0; i < 3; i++) flight.step(0.02)
      compare(hits.count, 1)
      flight.halt()
    }

    function test_no_brace_past_open_seam() {
      const screens = flight.screens
      flight.screens = [screens[0], { x: 800, y: -200, width: 1280, height: 1000 }]
      flight.release(740, 80, 1700, -900)
      const brace = flight.brace
      flight.halt()
      flight.screens = screens
      compare(brace, 0)
    }

    function test_gaze_after_throw() {
      for (const component of [robot, fox, jelly]) {
        const m = createTemporaryObject(component, parent, { flying: true, flung: true, speedX: 50, speedY: 31 })
        m.bump(1000, 0)
        m.bump(0, 1100)
        m.tick(0.31)
        m.tick(1.61)
        m.flung = false
        verify(Math.abs(m.lookX) <= 1 && Math.abs(m.lookY) <= 1)
      }
    }

    function test_neri_release() {
      const n = createTemporaryObject(jelly, parent, { flying: true, speedX: 1500 })
      n.s.pull[0] = 2.5
      n.step(0.01)
      const before = n.pullK
      n.flung = true
      n.happyE = 1
      compare(n.eyeHappy, 0)
      n.tick(0.02)
      verify(n.pullK > 0 && n.pullK < before)
      for (let i = 0; i < 25; i++) {
        n.placeX += 5
        n.tick(0.02)
      }
      verify(n.happyE > 0.5 && n.eyeHappy === 0)
      n.flung = false
      verify(n.pullK < 0.001)
    }

    function test_stretch_and_brace() {
      const m = createTemporaryObject(robot, parent, { flying: true, speedX: 1800, speedY: -2400 })
      compare(m.elongation, 0)
      m.flung = true
      const x = m.centerX, y = m.centerY
      const p = m.mapToItem(parent, x + 30, y - 40)
      const q = m.mapToItem(parent, x + 40, y + 30)
      fuzzyCompare(p.x, x + 32.4, 0.001)
      fuzzyCompare(p.y, y - 43.2, 0.001)
      fuzzyCompare(q.x, x + 40, 0.001)
      fuzzyCompare(q.y, y + 30, 0.001)
      m.brace = 1
      compare(m.eyeShape, "wide")
      compare(m.elongation, 0)
      compare(m.transform[2].xScale, 0.98)
      m.bump(0, -2000)
      compare(m.transform[2].xScale, 1)
      compare(m.transform[0].yScale, 0.8)
      m.off = true
      compare(m.ready, 0)
    }

    function test_look_at_latest_edge_then_ahead() {
      for (const component of [robot, fox, jelly]) {
        const m = createTemporaryObject(component, parent, { mood: "thinking", flung: true, speedX: 300, speedY: 400 })
        m.tick(0.02)
        fuzzyCompare(m.lookX, 0.6, 0.001)
        m.bump(-800, 0)
        m.tick(0.04)
        m.bump(0, -800)
        m.tick(0.09)
        compare(m.lookX, 0)
        compare(m.lookY, -1)
        if (component === jelly) compare(m.eyeY, -1)
        m.tick(0.07)
        fuzzyCompare(m.lookY, 0.8, 0.001)
        if (component === jelly) fuzzyCompare(m.eyeY, 0.8, 0.001)
      }
    }

    function test_recovery_and_follow_through() {
      const a = createTemporaryObject(robot, parent)
      const v = createTemporaryObject(fox, parent)
      const n = createTemporaryObject(jelly, parent)
      verify(a.wave(0.1) < v.wave(0.1))
      verify(n.wave(0.135) < a.wave(0.135))
      for (const m of [a, v, n]) {
        m.bump(2200, -1100)
        m.tick(0.07)
        verify(m.followX > 0)
        fuzzyCompare(m.followY, -0.5 * m.followX, 0.001)
        m.tick(0.14)
        verify(m.followX < 0 && m.followY > 0)
        m.tick(0.07)
        compare(m.followX, 0)
        compare(m.followY, 0)
        compare(m.impactWave, 0)
      }
    }

    function test_shallow_graze() {
      const m = createTemporaryObject(fox, parent)
      m.bump(-100, 0)
      m.speedY = 80
      m.bump(-10, 0)
      verify(!m.impacting)
      flight.release(50, 200, -100, 1500)
      verify(flight.brace > 0)
      flight.halt()
      m.speedY = 1500
      m.bump(-100, 0)
      compare(m.lidBlink(-1, 0), 0.9)
      m.bump(0, 1200)
      m.bump(-100, 0)
      verify(m.squint && m.inwardTuck > 0)
      m.tick(0.1)
      m.bump(-100, 0)
      verify(m.surprise > 0)
    }

    function test_graze() {
      for (const component of [robot, fox, jelly]) {
        const m = createTemporaryObject(component, parent, { speedY: 1300 })
        m.bump(-300, 0)
        verify(m.graze && !m.reacting && !m.squint)
        compare(m.lidBlink(-1, 0), 0.9)
        compare(m.lidBlink(1, 0), 0)
        if (component === jelly) compare(m.eyeOpen, Qt.vector2d(0.1, 1))
        m.tick(0.12)
        compare(m.flinch, 0)
        compare(m.surprise, 0)
        m.speedX = 1500
        m.bump(0, 300)
        compare(m.lidBlink(-1, 0), 0.5)
        compare(m.lidBlink(1, 0), 0.5)
        m.bump(300, 300)
        verify(m.squint)
        m.bump(640, 0)
        verify(m.squint)
        m.speedY = 100
        m.bump(300, 0)
        verify(m.squint)
      }
    }

    function test_dizzy_faces() {
      const a = createTemporaryObject(robot, parent)
      const v = createTemporaryObject(fox, parent)
      const n = createTemporaryObject(jelly, parent)
      for (const m of [a, v, n]) {
        m.bump(900, 0)
        m.bump(-900, 0)
        m.tick(0.31)
        verify(m.dizzy)
      }
      verify(a.ledSize(-1) !== a.ledSize(1))
      verify(v.earL > v.earR + 15)
      verify(n.dizzyHz < v.dizzyHz && v.dizzyHz < a.dizzyHz)
      verify(n.mouthO > 0 && n.mouthO < 0.28)
      n.voiceBox.pending = "oops"
      compare(n.mouthO, 0)
    }

    function test_throw_finish_and_cancel() {
      finishes.clear()
      flight.release(300, 200, 200, 0)
      flight.step(0.016)
      flight.release(300, 200, 1000, 0)
      flight.grab()
      flight.step(0.016)
      flight.release(300, 200, 1000, 0)
      flight.halt()
      compare(finishes.count, 0)
      flight.release(300, 200, 1000, 0)
      flight.vx = 46
      flight.step(0.016)
      flight.step(0.016)
      compare(finishes.count, 1)
      verify(!flight.flung && !flight.resting)
      flight.halt()
      for (const component of [robot, fox, jelly]) {
        const m = createTemporaryObject(component, parent)
        m.finishThrow()
        m.tick(0.18)
        verify(m.lively && m.landing > 0.99)
        m.tick(0.18)
        verify(!m.finishing && !m.landing)
        m.finishThrow()
        m.tick(0.1)
        m.resetImpact()
        verify(!m.finishing && !m.landing)
        m.finishThrow()
        m.off = true
        verify(!m.finishing)
      }
    }

    function test_walls_data() {
      return [
        { tag: "left", x: 50, y: 200, vx: -1200, vy: 500, dx: -1200, dy: 0 },
        { tag: "blocked", x: 750, y: 380, vx: 1200, vy: 0, dx: 1200, dy: 0 },
        { tag: "open", x: 750, y: 200, vx: 1200, vy: 0, dx: 0, dy: 0 },
        { tag: "top", x: 300, y: 40, vx: 500, vy: -1200, dx: 0, dy: -1200 },
        { tag: "bottom", x: 300, y: 560, vx: 0, vy: 1200, dx: 0, dy: 1200 },
        { tag: "corner", x: 50, y: 560, vx: -1500, vy: 1200, dx: -1500, dy: 1200 }
      ]
    }
    function test_walls(d) {
      hits.clear()
      flight.release(d.x, d.y, d.vx, d.vy)
      flight.step(0.016)
      const drag = Math.exp(-1.9 * 0.016)
      compare(hits.count, d.dx || d.dy ? 1 : 0)
      if (hits.count) {
        fuzzyCompare(hits.signalArguments[0][0], d.dx * drag, 0.001)
        fuzzyCompare(hits.signalArguments[0][1], d.dy * drag, 0.001)
      }
      fuzzyCompare(flight.vx, d.vx * drag * (d.dx ? -0.55 : 1), 0.001)
      fuzzyCompare(flight.vy, d.vy * drag * (d.dy ? -0.55 : 1), 0.001)
      flight.halt()
    }

    function test_edge_pivot_and_recovery() {
      const m = createTemporaryObject(robot, parent)
      const scale = m.transform[0]
      m.squashA = 0.3
      m.bump(-1000, 0)
      compare(scale.origin.x, m.padX * m.u + m.hitbox.x)
      compare(scale.xScale, 0.9)
      verify(scale.yScale > 1 && m.lively)
      for (let i = 0; i < 5; i++) m.bump(3800, -1200)
      compare(scale.origin.x, m.padX * m.u + m.hitbox.x + m.hitbox.width)
      fuzzyCompare(scale.origin.y, m.padTop * m.u + m.hitbox.y, 0.001)
      compare(scale.xScale, 0.75)
      compare(scale.yScale, 0.88)
      m.tick(0.1)
      verify(scale.xScale > 1 && scale.yScale > 1)
      m.tick(0.085)
      verify(scale.xScale < 1 && scale.xScale > 0.95)
      m.tick(0.095)
      compare(scale.xScale, 1)
      compare(scale.yScale, 1)
      compare(m.squashA, 0.3)
      verify(!m.impacting)
    }

    function test_near_corner_recovery() {
      const m = createTemporaryObject(robot, parent)
      const scale = m.transform[0]
      m.bump(-1000, 0)
      m.tick(0.016)
      const x = scale.xScale
      m.bump(0, 2000)
      compare(scale.xScale, x)
      compare(scale.origin.x, m.padX * m.u + m.hitbox.x)
      compare(scale.yScale, 0.8)
      compare(m.hardHits, 2)
      m.tick(0.084)
      fuzzyCompare(scale.xScale, 1.035, 0.00001)
      m.tick(0.181)
      compare(scale.xScale, 1)
      verify(scale.yScale < 1)
      m.tick(0.016)
      compare(scale.yScale, 1)
      verify(!m.impacting)

      m.bump(0, -1000)
      verify(scale.xScale > 1)
      m.tick(0.016)
      const y = scale.yScale
      m.bump(1200, 0)
      compare(scale.yScale, y)
      m.resetImpact()
      compare(scale.xScale, 1)
      compare(scale.yScale, 1)
      m.bump(-1000, 0)
      compare(scale.yScale, 1.035)
    }

    function test_dizzy_once_after_second_hard_rebound() {
      const m = createTemporaryObject(robot, parent)
      m.bump(899, 899)
      m.bump(-900, 1500)
      m.tick(0.3)
      verify(!m.dizzy && !m.lively)
      m.bump(0, 900)
      m.tick(0.05)
      m.bump(1200, 0)
      verify(!m.dizzy)
      m.tick(0.051)
      verify(m.dizzy)
      m.tick(1.61)
      verify(!m.dizzy)
      m.bump(2000, 0)
      m.tick(0.3)
      verify(!m.dizzy)
      m.resetImpact()
      m.bump(1200, 0)
      m.tick(0.2)
      verify(!m.dizzy)
      m.bump(0, 1400)
      m.resetImpact()
      m.tick(0.12)
      verify(!m.dizzy && !m.impacting)
      m.bump(1200, 0)
      m.bump(1200, 0)
      m.tick(0.12)
      verify(m.dizzy)
      m.off = true
      verify(!m.impacting && !m.dizzy && !m.lively)
      m.off = false
      compare(m.hardHits, 0)
    }

    function test_leds_and_protected_moods() {
      const m = createTemporaryObject(robot, parent)
      m.happy = true
      m.blink = 1
      m.bump(1000, 0)
      compare(m.ledShape, "squeeze")
      m.tick(0.1)
      compare(m.ledShape, "round")
      compare(m.ledBlink, 0)
      const wide = m.surprise
      m.tick(0.12)
      compare(m.ledBlink, 1)
      m.bump(1000, 0)
      m.tick(0.1)
      verify(m.surprise !== wide && m.dizzy)
      m.tick(0.12)
      verify(m.ledBlink < 1)
      m.asleep = true
      compare(m.ledShape, "closed")
      m.asleep = false
      m.happy = false
      m.awaiting = true
      compare(m.ledShape, "normal")
      verify(!m.dizzy)
      m.awaiting = false
      m.mood = "error"
      compare(m.ledShape, "sad")
      m.off = true
      m.bump(3000, 0)
      compare(m.ledShape, "closed")
      verify(!m.impacting)
    }

    function test_paws_and_ears() {
      const m = createTemporaryObject(fox, parent)
      m.blink = 1
      m.happy = true
      const lift = m.pawLift(1)
      m.bump(0, -1800)
      compare(m.eyeShape, "closed")
      compare(m.inwardTuck, 0.65)
      compare(m.pawLift(1), lift)
      m.tick(0.1)
      compare(m.tuck, 0)
      verify(m.earBase < -6)
      compare(m.eyeShape, "wide")
      compare(m.eyeBlink, 0)
    }

    function test_speaking_paws_clear_the_widest_mouth() {
      const m = createTemporaryObject(fox, parent, { mood: "speaking", lv: 1 })
      tryVerify(() => m.wSpeak > 0.99)
      const lift = m.pawLift(1)
      m.bump(0, -1800)
      verify(9.7 - 0.9 - m.inwardTuck > 8 + 1.3 / 2)
      compare(m.pawLift(1), lift)
      compare(m.earSpring, 14)
    }

    function test_equal_hits_vary_squint_and_wide_eyes() {
      const v = createTemporaryObject(fox, parent)
      const n = createTemporaryObject(jelly, parent)
      for (const m of [v, n]) {
        m.bump(800, 0)
        m.tick(0.065)
      }
      compare(v.eyeShape, "wide")
      compare(n.eyeOpen, Qt.vector2d(1, 1))
      for (const m of [v, n]) m.tick(0.035)
      const blink = v.eyeBlink
      const open = n.eyeOpen.x
      for (const m of [v, n]) {
        m.tick(0.2)
        m.bump(800, 0)
        m.tick(0.065)
      }
      compare(v.eyeShape, "closed")
      compare(n.eyeOpen, Qt.vector2d(0, 0))
      for (const m of [v, n]) m.tick(0.035)
      compare(v.eyeShape, "wide")
      verify(v.eyeBlink > blink && v.eyeBlink < 1)
      verify(n.eyeOpen.x < open && n.eyeOpen.x > 0)
    }

    function test_neri_keeps_her_voice() {
      const m = createTemporaryObject(jelly, parent)
      m.happyE = 1
      m.blink = 1
      m.bump(0, 2000)
      compare(m.eyeOpen, Qt.vector2d(0, 0))
      compare(m.eyeHappy, 0)
      m.tick(0.1)
      compare(m.eyeOpen, Qt.vector2d(1, 1))
      compare(m.mouthO, 0.28)
      compare(m.mouthW, 0)
      m.bump(1000, 0)
      m.tick(0.3)
      m.happyE = 1
      verify(m.dizzy && !m.impacting)
      compare(m.eyeHappy, 0)
      m.bump(1000, 0)
      m.tick(0.1)
      m.voiceBox.pending = "oops"
      compare(m.mouthO, 0)
      m.voiceBox.pending = ""
      m.voiceBox.on = true
      m.voiceBox.begin("oops")
      m.voiceBox.loud = 0.65
      compare(m.mouthO, 0.65)
      compare(m.mouthW, 0.16)
      m.voiceBox.finish()
      m.mood = "speaking"
      m.mouthPose = 0.7
      m.mouthWPose = 0.8
      compare(m.mouthO, 0.7)
      compare(m.mouthW, 0.8)
      m.off = true
      verify(!m.impacting && m.hardHits === 0)
    }
  }
}
