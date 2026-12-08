package app.auren.phone

import app.auren.phone.ui.CaptionKind
import app.auren.phone.ui.SpokenPace
import app.auren.phone.ui.captionOf
import okhttp3.Request
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ScreenTest {
    private fun frame(flags: Int, payload: ByteArray): ByteArray {
        val n = payload.size
        return byteArrayOf(flags.toByte(), (n ushr 24).toByte(), (n ushr 16).toByte(), (n ushr 8).toByte(), n.toByte()) + payload
    }

    private fun bytes(vararg b: Int) = ByteArray(b.size) { b[it].toByte() }

    @After
    fun tearDown() {
        ScreenStream.stop()
        ScreenStream.openSocket = { m, max, listener -> Remote.screenSocket(m, max, listener) }
    }

    @Test
    fun `overlapping stream owners keep one socket until the last releases`() {
        var opened = 0
        var closed = 0
        val ownerA = Any()
        val ownerB = Any()
        ScreenStream.openSocket = { _, _, _ ->
            opened += 1
            object : WebSocket {
                override fun request(): Request = Request.Builder().url("http://localhost/v1/screen").build()
                override fun queueSize(): Long = 0L
                override fun send(text: String): Boolean = true
                override fun send(bytes: ByteString): Boolean = true
                override fun close(code: Int, reason: String?): Boolean {
                    closed += 1
                    return true
                }
                override fun cancel() = Unit
            }
        }
        ScreenStream.acquire(ownerA, null)
        ScreenStream.acquire(ownerB, null)
        assertEquals(1, opened)
        assertEquals(0, closed)

        ScreenStream.release(ownerA)
        assertEquals(0, closed)

        ScreenStream.release(ownerB)
        assertEquals(1, closed)
        assertEquals(ScreenStream.Phase.Idle, ScreenStream.status.value.phase)

        ScreenStream.restart(null)
        assertEquals(1, opened) // no active owner -> restart does not acquire a leaked socket
    }

    @Test
    fun `a screen offer starts or stops, and anything else is ignored`() {
        assertEquals(Incoming.ScreenOffer("a1", "start", "DP-1"),
            Incoming.parse("""{"type":"screen.offer","id":"a1","action":"start","monitor":"DP-1"}"""))
        assertEquals(Incoming.ScreenOffer("", "stop", ""), Incoming.parse("""{"type":"screen.offer","action":"stop"}"""))
        assertNull(Incoming.parse("""{"type":"screen.offer","action":"maybe"}"""))
    }

    @Test
    fun `screen info, error and stopped`() {
        val info = ScreenMessage.parse("""{"type":"screen.info","monitor":"HDMI-A-1","width":1920,"height":1080,
            "codec":"h264","monitors":[{"name":"eDP-1","width":2880,"height":1800,"focused":false},
            {"name":"HDMI-A-1","width":1920,"height":1080,"focused":true},{"width":1}]}""")
        assertEquals(ScreenMessage.Info(listOf(ScreenMonitor("eDP-1", 2880, 1800), ScreenMonitor("HDMI-A-1", 1920, 1080, true)),
            "HDMI-A-1", 1920, 1080, "h264"), info)
        assertEquals(ScreenMessage.Error("Blindfold is on"), ScreenMessage.parse("""{"type":"screen.error","error":"Blindfold is on"}"""))
        assertEquals(ScreenMessage.Stopped("Pixel started watching"),
            ScreenMessage.parse("""{"type":"screen.stopped","reason":"Pixel started watching"}"""))
        assertNull(ScreenMessage.parse("not json"))
        assertNull(ScreenMessage.parse("""{"type":"hello"}"""))
    }

    @Test
    fun `switch and stop`() {
        val s = JSONObject(ScreenOutgoing.switch("DP-2"))
        assertEquals("screen.switch", s.getString("type"))
        assertEquals("DP-2", s.getString("monitor"))
        assertEquals("screen.stop", JSONObject(ScreenOutgoing.stop()).getString("type"))
    }

    @Test
    fun `frames carry flags, a big-endian size and the payload`() {
        val key = ScreenFrame.parse(frame(ScreenFrame.KEY, bytes(0, 0, 0, 1, 0x65, 9)))!!
        assertTrue(key.isKey && !key.isConfig && !key.isFormat)
        assertArrayEquals(bytes(0, 0, 0, 1, 0x65, 9), key.data)

        val fmt = ScreenFrame.parse(frame(ScreenFrame.FORMAT, bytes(0x07, 0x80, 0x04, 0x38)))!!
        assertEquals(1920 to 1080, fmt.size())
        assertNull(key.size())

        // A big payload: the size's high bytes count.
        val big = ByteArray(70_000) { 1 }
        assertEquals(70_000, ScreenFrame.parse(frame(0, big))!!.data.size)

        assertNull(ScreenFrame.parse(bytes(2, 0, 0, 0)))                       // short header
        assertNull(ScreenFrame.parse(bytes(2, 0, 0, 0, 5, 1, 2)))              // says 5, has 2
        assertNull(ScreenFrame.parse(bytes(2, 0xff, 0, 0, 0, 1)))              // a size it can't have
        assertNull(ScreenFrame.parse(frame(ScreenFrame.FORMAT, bytes(0, 0, 4, 0x38)))!!.size())
    }

    @Test
    fun `the sps and pps of a config frame, each with a 4-byte start code`() {
        val sps = bytes(0x67, 0x64, 0, 0x28)
        val pps = bytes(0x68, 0xee, 0x3c, 0x80)
        val data = bytes(0, 0, 0, 1) + sps + bytes(0, 0, 1) + pps
        val (a, b) = codecConfig(data)!!
        assertArrayEquals(bytes(0, 0, 0, 1) + sps, a)
        assertArrayEquals(bytes(0, 0, 0, 1) + pps, b)
        assertEquals(listOf(4, 11), nalStarts(data))
        assertNull(codecConfig(bytes(0, 0, 0, 1) + sps))
        assertNull(codecConfig(bytes(0, 0, 0, 1)))
    }

    @Test
    fun `the viewport fits, zooms around the fingers and keeps the video on the view`() {
        val vp = ScreenViewport(1000f, 1000f, 1920, 1080)
        assertEquals(1000f, vp.fitWidth, 0.01f)
        assertEquals(562.5f, vp.fitHeight, 0.01f)
        assertEquals(218.75f, vp.fitTop, 0.01f)

        val z = vp.zoom(2f, 500f, 500f)
        assertEquals(2f, z.scale)
        assertEquals(-500f, z.offsetX, 0.01f)                 // the point under the fingers stays there
        assertEquals(6f, vp.zoom(100f, 0f, 0f).scale)          // never past 6x
        assertEquals(1f, vp.zoom(0.1f, 0f, 0f).scale)          // never under 1x

        val far = z.pan(10_000f, 0f)
        assertEquals(0f, far.offsetX, 0.01f)                   // the left edge stops at the view's edge
        // 2x height is 1125 > 1000: vertical pan is clamped to the video's edges.
        assertEquals(-2 * 218.75f, z.pan(0f, 10_000f).offsetY, 0.01f)

        val back = z.toggle(0f, 0f)
        assertEquals(1f, back.scale)
        assertEquals(2.5f, vp.toggle(500f, 500f).scale)
        assertTrue(vp.resized(1000f, 1000f, 1920, 1080) === vp)
        assertEquals(1f, z.resized(800f, 1000f, 1920, 1080).scale)
    }

    @Test
    fun `the live caption follows the state`() {
        val idle = AurenState(state = "idle")
        assertNull(captionOf(idle, null, ""))
        assertEquals("Listening…", captionOf(idle.copy(state = "listening"), null, "")!!.text)
        assertEquals("open the", captionOf(idle.copy(state = "listening", detail = "open the"), null, "")!!.text)

        val thinking = captionOf(idle.copy(state = "working", transcript = "what's on my screen", tool = "look"), "Looking at the screen", "")!!
        assertEquals(CaptionKind.THINKING, thinking.kind)
        assertEquals("Looking at the screen", thinking.text)
        assertEquals("what's on my screen", thinking.heard)
        assertEquals("look", captionOf(idle.copy(state = "working", tool = "look"), null, "")!!.text)
        assertEquals("Thinking…", captionOf(idle.copy(state = "thinking"), "", "")!!.text)

        assertEquals("It's sunny.", captionOf(idle.copy(state = "speaking", detail = "It's sunny."), null, "")!!.text)
        assertEquals("It's sunny.", captionOf(idle, null, "It's sunny.")!!.text)       // held after it ends

        val q = captionOf(idle.copy(state = "working", awaiting = true, question = "Send it?"), "x", "")!!
        assertEquals(CaptionKind.AWAITING, q.kind)
        assertEquals("Send it?", q.text)
        assertEquals("Oops: no network", captionOf(idle.copy(state = "error", detail = "no network"), null, "")!!.text)
    }

    @Test fun spokenReplyIsRevealedJustAheadOfTheVoiceOnWholeWords() {
        val text = "The build is on your phone now. Open the screen view and send a message to try it out."
        val at = SpokenPace.at(0, 1_000, null, text.length)            // a second in: 18 characters
        assertEquals(SpokenPace.CPS, at)
        val shown = SpokenPace.reveal(text, at, null)
        assertTrue(shown in at + SpokenPace.LEAD until text.length)      // ahead, but not the whole reply
        assertTrue(text[shown].isWhitespace())                           // never half a word
        assertEquals(text.length, SpokenPace.reveal(text, text.length - 3, null))
    }

    @Test fun thePcsSentenceHoldsTheRevealNearTheVoice() {
        val text = "Hello. Hello. That one was the second hello, and this sentence is long enough to matter."
        val second = SpokenPace.locate(text, "Hello.", 1)!!              // sentences come in order
        assertEquals(7 until 13, second)
        // The estimate runs past the sentence the voice is still in: held at its end, shown at most a lead past.
        assertEquals(13, SpokenPace.at(second.first, 10_000, second, text.length))
        assertTrue(SpokenPace.reveal(text, 13, second) <= 13 + SpokenPace.LEAD + "matter.".length)
        assertNull(SpokenPace.locate(text, "Not in the reply.", 0))
    }

    @Test fun linesAlreadySpokenEndWhereTheCurrentSentenceStarts() {
        val text = "First line here. Second line is being read."
        assertEquals(0, SpokenPace.lineStart(text, 5))
        assertEquals(16, SpokenPace.lineStart(text, 25))                 // the space after "here."
    }
}
