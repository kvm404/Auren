package app.auren.phone

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FocusTest {
    // The PC's clock runs 100 s ahead of the phone's: the session started at PC time 1000 and runs an hour.
    private val offset = 100.0
    private val s = FocusState(
        active = true, id = "f1", reason = "Finish the DBMS assignment", startedAt = 1000.0, endsAt = 4600.0, now = 1000.0,
        apps = listOf("com.instagram.android", "com.google.android.youtube", "com.android.dialer"),
        undoUntil = 1010.0, status = "active", bank = Bank(seconds = 900, earned = 600), projection = 2, offset = offset,
    )

    /** The phone's clock when the PC's reads [pc]. */
    private fun at(pc: Double) = pc - offset

    @Test
    fun `a running session locks its apps and nothing else`() {
        assertTrue(s.blocked("com.instagram.android", at(1500.0)))
        assertFalse(s.blocked("com.whatsapp", at(1500.0)))
        assertFalse(s.blocked("", at(1500.0)))
    }

    @Test
    fun `the time left comes from the PC's clock through the offset`() {
        assertEquals(3100.0, s.timeLeft(at(1500.0)), 1e-9)
        // On the phone's own clock 1500 is PC time 1600: 3000 s left, not 3100.
        assertEquals(3000.0, s.timeLeft(1500.0), 1e-9)
    }

    @Test
    fun `the session ends at endsAt, done or not`() {
        assertTrue(s.running(at(4599.0)))
        assertFalse(s.running(at(4600.0)))
        assertFalse(s.blocked("com.instagram.android", at(4600.0)))
        assertEquals(0.0, s.timeLeft(at(5000.0)), 0.0)
        assertFalse(s.copy(status = "done").running(at(1500.0)))
        assertFalse(s.copy(active = false).running(at(1500.0)))
    }

    @Test
    fun `an abandoned session still locks to its end`() {
        assertTrue(s.copy(status = "abandoned").blocked("com.instagram.android", at(1500.0)))
    }

    @Test
    fun `grace opens every locked app until it runs out`() {
        val g = s.copy(graceUntil = 1800.0)
        assertTrue(g.inGrace(at(1500.0)))
        assertFalse(g.blocked("com.instagram.android", at(1500.0)))
        assertEquals(300.0, g.graceLeft(at(1500.0)), 1e-9)
        assertTrue(g.blocked("com.instagram.android", at(1800.0)))
        assertEquals(0.0, g.graceLeft(at(1800.0)), 0.0)
    }

    @Test
    fun `undo is there for the first ten seconds only`() {
        assertTrue(s.undoAvailable(at(1005.0)))
        assertEquals(5.0, s.undoLeft(at(1005.0)), 1e-9)
        assertFalse(s.undoAvailable(at(1010.0)))
        assertEquals(0.0, s.undoLeft(at(1011.0)), 0.0)
    }

    @Test
    fun `a grace takes 1 to 5 whole minutes, at most what the bank holds`() {
        assertEquals(5, s.graceMax(at(1500.0)))
        assertEquals(2, s.copy(bank = Bank(seconds = 179)).graceMax(at(1500.0)))
        assertEquals(0, s.copy(bank = Bank(seconds = 59)).graceMax(at(1500.0)))
        assertEquals(0, s.copy(graceUntil = 1800.0).graceMax(at(1500.0)))      // one at a time
        assertEquals(0, s.graceMax(at(4700.0)))                                 // over
    }

    @Test
    fun `never locked wins over the session's list`() {
        // The dialer is in apps, but Focus Lock never locks it; nor what the PC or this phone exempts.
        assertFalse(s.blocked("com.android.dialer", at(1500.0)))
        assertFalse(s.copy(neverLock = listOf("com.instagram.android")).blocked("com.instagram.android", at(1500.0)))
        assertFalse(s.blocked("com.instagram.android", at(1500.0), exempt = setOf("com.instagram.android")))
        assertTrue(Focus.neverLocked("com.google.android.apps.authenticator2", FocusState(), emptySet()))
        assertTrue(Focus.neverLocked("app.auren.phone", FocusState(), emptySet()))
    }

    @Test
    fun `the next change is the soonest of undo, grace and the end, on the phone's clock`() {
        assertEquals(at(1010.0), s.nextChange(at(1005.0))!!, 1e-9)
        assertEquals(at(4600.0), s.nextChange(at(1500.0))!!, 1e-9)
        assertEquals(at(1800.0), s.copy(graceUntil = 1800.0).nextChange(at(1500.0))!!, 1e-9)
        assertNull(s.nextChange(at(4600.0)))
    }

    @Test
    fun `projection is floor of earned plus the session over 1500`() {
        assertEquals(2, Focus.projection(60, Bank(earned = 600)))            // (600 + 3600) / 1500 = 2.8
        assertEquals(1, Focus.projection(25, Bank(earned = 0)))              // 1500 / 1500
        assertEquals(0, Focus.projection(25, Bank(earned = 0, earnEvery = 1501)))
        assertEquals(10, Focus.projection(240, Bank(earned = 600)))          // 15000 / 1500
    }

    @Test
    fun `the custom length steps by 5 within 25 to 240`() {
        assertEquals(30, Focus.step(25, 1))
        assertEquals(25, Focus.step(25, -1))
        assertEquals(240, Focus.step(240, 1))
        assertEquals(235, Focus.step(240, -1))
        assertEquals(30, Focus.step(27, 1))           // snapped to the step below first
    }

    @Test
    fun `words for the overlay`() {
        assertEquals(listOf("1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "101st", "111th"),
            listOf(1, 2, 3, 4, 11, 12, 13, 21, 22, 101, 111).map(Focus::ordinal))
        assertEquals("minute", Focus.minuteWord(1))
        assertEquals("minutes", Focus.minuteWord(2))
        assertEquals("minutes", Focus.minuteWord(0))
        assertEquals("Sprint", Focus.pickName(25))
        assertEquals("Deep", Focus.pickName(60))
        assertEquals("Block", Focus.pickName(90))
    }

    @Test
    fun `the countdown rounds up and shows hours past an hour`() {
        assertEquals("0:00", Focus.clock(0.0))
        assertEquals("0:01", Focus.clock(0.2))
        assertEquals("4:05", Focus.clock(245.0))
        assertEquals("59:59", Focus.clock(3599.0))
        assertEquals("1:00:00", Focus.clock(3600.0))
        assertEquals("1:02:03", Focus.clock(3723.0))
        assertEquals("0:00", Focus.clock(-5.0))
        assertEquals("45 seconds", Focus.spoken(45.0))
        assertEquals("1 second", Focus.spoken(1.0))
        assertEquals("3 minutes", Focus.spoken(180.0))
        assertEquals("1 minute", Focus.spoken(60.0))
    }

    @Test
    fun `banking and payments apps are guessed from the package and the name`() {
        assertTrue(Focus.financeGuess("com.sbi.lotusintouch", "YONO Lite SBI"))
        assertTrue(Focus.financeGuess("net.one97.paytm", "Paytm"))
        assertTrue(Focus.financeGuess("com.phonepe.app", "PhonePe"))
        assertTrue(Focus.financeGuess("com.google.android.apps.nbu.paisa.user", "Google Pay"))
        assertTrue(Focus.financeGuess("com.example.x", "HDFC Bank"))
        assertTrue(Focus.financeGuess("in.amazon.mShop.android.shopping.pay", ""))
        assertFalse(Focus.financeGuess("com.instagram.android", "Instagram"))
        assertFalse(Focus.financeGuess("com.google.android.youtube", "YouTube"))
        assertFalse(Focus.financeGuess("com.example.display", "Display Settings"))
        assertFalse(Focus.financeGuess("com.google.android.play.games", "Play Games"))
    }

    @Test
    fun `what the phone saves reads back the same, offset included`() {
        val full = s.copy(topic = "Joins", graceUntil = 1800.0, tries = 3, defaultApps = listOf("a", "b"),
            defaultMinutes = listOf(30, 45), neverLock = listOf("x"))
        assertEquals(full, FocusState.from(full.toJson()))
    }

    @Test
    fun `an inactive state keeps the bank and the defaults`() {
        val o = JSONObject("""{"type":"focus.state","active":false,"bank":{"seconds":1200,"earned":300,"perUse":300,"earnEvery":1500},
            "projection":0,"defaults":{"apps":["com.instagram.android"],"minutes":[25,60,90]},"neverLock":["com.android.dialer"]}""")
        val st = FocusState.from(o)
        assertFalse(st.active)
        assertFalse(st.running(0.0))
        assertEquals(20, st.bank.minutes)
        assertEquals(listOf("com.instagram.android"), st.defaultApps)
        assertEquals(listOf(25, 60, 90), st.defaultMinutes)
        assertEquals(listOf("com.android.dialer"), st.neverLock)
        assertEquals("", st.id)
    }

    @Test
    fun `a session's length in minutes`() {
        assertEquals(60, s.minutes)
    }

    // --- the clock the phone trusts (FocusClock) ---

    // The state arrived at PC time 1500, wall clock 1400 (offset 100), 50 s after boot 7.
    private val clock = FocusClock(pcAt = 1500.0, elapsedAt = 50_000, boot = 7, offset = offset)

    /** The phone time FocusEngine.now() gives, [secs] real seconds after the state arrived, with the wall clock at [wall]. */
    private fun later(secs: Long, wall: Double, boot: Int = 7) = clock.phoneNow(wall, 50_000 + secs * 1000, boot)

    @Test
    fun `within a boot, moving the phone's clock changes nothing`() {
        val honest = later(600, wall = 2000.0)
        assertEquals(at(2100.0), honest, 1e-9)
        for (wall in listOf(2000.0 + 86_400 * 365, 2000.0 + 3100, 0.0, 2000.0 - 86_400)) {     // a year on, past the end, 1970, a day back
            val p = later(600, wall)
            assertEquals(honest, p, 1e-9)
            assertTrue(s.running(p))
            assertTrue(s.blocked("com.instagram.android", p))
            assertEquals(2500.0, s.timeLeft(p), 1e-9)
            assertEquals(s.copy(graceUntil = 2200.0).graceLeft(honest), s.copy(graceUntil = 2200.0).graceLeft(p), 1e-9)
        }
        // And the real end still ends it, whatever the wall clock says.
        assertFalse(s.running(later(3100, wall = 0.0)))
        assertTrue(s.expired(later(3100, wall = 0.0)))
    }

    @Test
    fun `after a reboot the wall clock and the cached end take over`() {
        // A new boot number: elapsed time restarted, so it can't be trusted; the wall clock plus the offset is.
        val p = later(10, wall = 3000.0, boot = 8)
        assertEquals(at(3100.0), p, 1e-9)
        assertTrue(s.blocked("com.instagram.android", p))
        // The lock holds until the wall clock reaches the cached endsAt in its terms (endsAt - offset).
        assertTrue(s.running(later(10, wall = 4600.0 - offset - 1, boot = 8)))
        assertFalse(s.running(later(10, wall = 4600.0 - offset, boot = 8)))
        // An unknown boot number, or elapsed time running backwards, also falls back to the wall clock.
        assertEquals(at(3100.0), clock.copy(boot = -1).phoneNow(3000.0, 60_000, -1), 1e-9)
        assertEquals(at(3100.0), clock.phoneNow(3000.0, 1_000, 7), 1e-9)
        // No anchor yet (an old focus.json): the wall clock, as before.
        assertEquals(at(3100.0), FocusClock(offset = offset).phoneNow(3000.0, 60_000, 7), 1e-9)
    }

    @Test
    fun `the clock reads back the same from disk`() {
        assertEquals(clock, FocusClock.from(clock.toJson()))
        assertEquals(FocusClock(), FocusClock.from(null))
    }

    // --- the timer (FocusEngine.schedule wakes at nextChange(now, 30) and acts on expired) ---

    @Test
    fun `the timer wakes 30 s before grace ends, at its end, and at the session's end`() {
        val g = s.copy(graceUntil = 1800.0)
        assertEquals(at(1770.0), g.nextChange(at(1500.0), 30.0)!!, 1e-9)
        assertEquals(at(1800.0), g.nextChange(at(1770.0), 30.0)!!, 1e-9)
        assertEquals(at(4600.0), g.nextChange(at(1800.0), 30.0)!!, 1e-9)
        assertEquals(at(4600.0), s.nextChange(at(1500.0), 30.0)!!, 1e-9)        // no grace: no warning
    }

    @Test
    fun `an abandoned session's lock lifts at its end like an active one's`() {
        for (status in listOf("active", "abandoned")) {
            val a = s.copy(status = status)
            // The timer is armed for the end, the lock holds until then and lifts at it.
            assertEquals(at(4600.0), a.nextChange(at(4000.0), 30.0)!!, 1e-9)
            assertFalse(a.expired(at(4599.0)))
            assertTrue(a.blocked("com.instagram.android", at(4599.0)))
            assertTrue(a.expired(at(4600.0)))
            assertFalse(a.blocked("com.instagram.android", at(4600.0)))
            assertNull(a.nextChange(at(4600.0), 30.0))
        }
        assertFalse(s.copy(status = "done").expired(at(4600.0)))
        assertFalse(s.copy(active = false).expired(at(4600.0)))
    }
}
