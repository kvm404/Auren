import QtQuick
import QtTest
import "../../mascot/mascots/common"

// When Neri makes a sound (Cries): never into an open microphone or over Auren, and seldom enough to live with.
Item {
  width: 200; height: 200

  Component { id: maker; Cries { on: true; outputDelay: 0; property real now: 0; function clock() { return now } } }

  TestCase {
    name: "MascotCries"
    when: windowShown

    property var heard: []
    function make(props) {
      heard = []
      var c = createTemporaryObject(maker, parent, props || {})
      c.cry.connect((clip) => heard.push(clip))
      return c
    }
    function pass(c, seconds, dx = 0) {
      for (var i = 0; i < Math.round(seconds * 100); i++) { c.now += 0.01; c.tick(0.01, dx, 0) }
    }
    function typeFor(c, seconds) {
      for (var i = 0; i < seconds; i++) { c.work(0.2, 1); pass(c, 1) }
    }
    function kinds() { return heard.map((clip) => clip.replace(/-\d$/, "")) }

    function test_silent_while_the_microphone_is_open_or_auren_talks() {
      for (var props of [{ mood: "listening" }, { mood: "speaking" }, { talking: true }, { on: false }]) {
        var c = make(props)
        c.pet()
        c.dragging = true
        pass(c, 2, 80)
        pass(c, 2, -80)
        c.dragging = false
        compare(heard, [])
      }
    }
    function test_a_cry_is_cut_off_when_the_microphone_opens() {
      var c = make(), cuts = [0]
      c.hush.connect(() => cuts[0]++)
      c.pet()
      pass(c, 0.4)
      c.begin("pet")
      pass(c, 0.05)
      verify(c.loud > 0.9)
      compare(heard, ["pet"])
      c.mood = "listening"
      compare(cuts[0], 1)
      compare(c.loud, 0)
      verify(!c.busy)
    }
    function test_anticipation_can_be_interrupted() {
      for (var prop of ["talking", "on"]) {
        var c = make()
        c.pet()
        pass(c, 0.15)
        compare(heard, [])
        c[prop] = prop === "talking"
        pass(c, 0.8)
        compare(heard, [])
        verify(!c.busy)
      }
    }
    function test_player_sets_the_clock_and_the_gaps_close_her_mouth() {
      var c = make()
      c.say("question")
      pass(c, 0.23)
      compare(c.loud, 0)
      c.begin("question")
      pass(c, 0.03)
      compare(Math.round(c.loud * 100), 100)
      pass(c, 0.14)
      compare(c.loud, 0)
      pass(c, 0.19)
      verify(c.loud > 0.8)
      c.voice = "mochi"
      verify(!c.busy)
      c.pet()
      pass(c, 0.26)
      compare(heard, ["question"])
      pass(c, 0.02)
      compare(heard, ["question", "pet"])
    }
    function test_output_delay_and_late_signal_after_hush() {
      var c = make({ outputDelay: 0.012 })
      c.begin("pet")
      pass(c, 0.01)
      compare(c.loud, 0)
      pass(c, 0.05)
      verify(c.loud > 0.9)
      c.talking = true
      c.begin("pet")
      pass(c, 0.05)
      compare(c.loud, 0)
      verify(!c.busy)
    }
    function test_work_needs_a_move() {
      var c = make()
      c.mood = "working"
      pass(c, 15)
      compare(heard, [])
      c.work(0.2, 1)
      pass(c, 0.14)
      compare(heard, [])
      pass(c, 0.02)
      compare(heard, ["work-1"])
    }
    function test_she_mutters_now_and_then_while_working() {
      var c = make()
      c.mood = "thinking"
      c.mood = "working"
      pass(c, 3)
      compare(heard, [])
      typeFor(c, 57)
      verify(heard.length >= 3 && heard.length <= 6, heard.length + " in a minute")
      for (var i = 0; i < heard.length; i++) {
        verify(/^work-[123]$/.test(heard[i]), heard[i])
        verify(i === 0 || heard[i] !== heard[i - 1])
      }
      var before = heard.length
      typeFor(c, 240)
      verify(heard.length - before <= 10, "later " + (heard.length - before) + " in four minutes")
    }
    function test_done_only_after_real_work_that_was_not_stopped() {
      var c = make({ mood: "working" })
      pass(c, 1)
      c.mood = "idle"
      wait(20)
      compare(heard, [])
      c.mood = "thinking"
      c.mood = "working"
      pass(c, 3.5)
      c.mood = "speaking"
      c.mood = "idle"
      wait(20)
      pass(c, 0.4)
      compare(heard, ["done"])
      c.mood = "thinking"
      c.mood = "working"
      pass(c, 3.5)
      c.mood = "idle"
      c.stopped = true
      wait(20)
      pass(c, 0.4)
      compare(heard, ["done"])
    }
    function test_a_question_an_error_and_waking_up() {
      var c = make({ mood: "starting" })
      c.mood = "idle"
      wait(20)
      pass(c, 0.4)
      c.mood = "thinking"
      c.mood = "idle"
      c.awaiting = true
      wait(20)
      c.mood = "error"
      compare(heard, ["hello", "question", "oops"])
      c.awaiting = false
      c.mood = "idle"
      wait(20)
      c.awaiting = true                  // asked while already idle
      wait(20)
      compare(heard, ["hello", "question", "oops", "question"])
    }
    function test_a_request_from_a_phone_makes_no_noise_at_the_desk() {
      var c = make({ elsewhere: true })
      c.mood = "thinking"
      c.mood = "working"
      typeFor(c, 30)
      c.mood = "error"
      c.mood = "idle"
      wait(20)
      compare(heard, [])
    }
    function test_picked_up_carried_and_put_down() {
      var c = make()
      c.dragging = true
      pass(c, 5)                         // held still
      compare(heard, ["lift"])
      pass(c, 2, 30)
      compare(heard, ["lift"])
      pass(c, 0.1, -20)
      compare(heard, ["lift", "carry-1"])
      var soft = c.gain
      for (var i = 0; i < 8; i++) pass(c, 1, i % 2 ? -80 : 80)
      compare(heard[2], "carry-2")
      verify(c.gain > soft)
      c.dragging = false
      compare(heard[heard.length - 1], "drop")
      var rides = kinds().filter((k) => k === "carry").length
      verify(rides >= 2 && rides <= 4, rides + " in eight seconds")
    }
    function test_tickling_and_yawning() {
      var c = make()
      for (var i = 0; i < 3; i++) { c.pet(); pass(c, 0.5) }
      compare(heard, ["pet", "pet", "giggle"])
      c.asleep = true
      c.asleep = false
      c.asleep = true
      compare(heard, ["pet", "pet", "giggle", "sleepy"])
    }
    function test_a_dance_starts_with_a_giggle_and_ends_proudly_unless_stopped() {
      var c = make()
      c.dancing = true
      c.dancing = false
      compare(heard, ["giggle"])
      c.dancing = true
      c.danced = true
      c.dancing = false
      compare(heard, ["giggle", "giggle", "done"])
    }
  }
}
