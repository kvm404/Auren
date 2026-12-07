package app.auren.phone

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HandsTest {
    private val apps = listOf("Calculator", "Chrome", "Google Maps", "Maps Go", "WhatsApp", "YouTube Music", "YouTube")

    @Test
    fun `an app is found by its whole name first, then how it starts, then a word in it`() {
        assertEquals("YouTube", apps[matchApp("youtube", apps)!!])
        assertEquals("Maps Go", apps[matchApp("maps", apps)!!])
        assertEquals("Google Maps", apps[matchApp("google", apps)!!])
        assertEquals("YouTube Music", apps[matchApp("music", apps)!!])
        assertEquals("WhatsApp", apps[matchApp(" WhatsApp ", apps)!!])
        assertNull(matchApp("telegram", apps))
        assertNull(matchApp("  ", apps))
    }

    @Test
    fun `a missing app suggests ones that look alike`() {
        assertEquals(listOf("YouTube Music", "YouTube"), closeMatches("you tube", apps))
        assertTrue(closeMatches("telegram", apps).isEmpty())
    }

    @Test
    fun `screen text loses line breaks and icon-font glyphs`() {
        assertEquals("20° smoky", clean("\ue33d 20°\nsmoky \uDB80\uDD40"))
    }

    @Test
    fun `Auren's hands are refused on an app Focus Lock covers, and only then`() {
        val session = FocusState(active = true, id = "f1", startedAt = 1000.0, endsAt = 4600.0, status = "active",
            apps = listOf("com.instagram.android", "com.android.dialer"))
        val labels = mapOf("com.instagram.android" to "Instagram")
        fun refusal(pkg: String?, s: FocusState = session, now: Double = 1500.0) =
            lockedRefusal(pkg, { s.blocked(it, now) }, { labels[it] ?: it })
        assertEquals("Instagram is locked by Focus Lock", refusal("com.instagram.android"))
        assertNull(refusal("com.whatsapp"))                                         // not in the session
        assertNull(refusal("com.android.dialer"))                                   // never locked
        assertNull(refusal(null))                                                   // a node with no package
        assertNull(refusal(""))
        assertNull(refusal("com.instagram.android", session.copy(graceUntil = 1800.0)))      // in grace
        assertNull(refusal("com.instagram.android", now = 4600.0))                  // the session is over
        assertEquals("Instagram is locked by Focus Lock", refusal("com.instagram.android", session.copy(status = "abandoned")))
    }

    @Test
    fun `a control action parses and its answer names it`() {
        val m = Incoming.parse("""{"type":"control","id":"ab12","action":"tap","n":3,"expect":"Send"}""") as Incoming.Control
        assertEquals("ab12", m.id)
        assertEquals(3, m.body.getInt("n"))
        val out = JSONObject(Outgoing.controlResult("ab12", JSONObject().put("ok", true).put("screen", "Home")))
        assertEquals("control.result", out.getString("type"))
        assertEquals("ab12", out.getString("id"))
        assertEquals("""{"type":"control.ready","on":true}""", Outgoing.controlReady(true))
    }
}
