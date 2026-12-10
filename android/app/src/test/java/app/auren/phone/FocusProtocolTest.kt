package app.auren.phone

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The Focus Lock and phone-feature messages of docs/plans/focus-and-phone.md. */
class FocusProtocolTest {
    private fun fields(text: String): Map<String, Any> = JSONObject(text).let { o -> o.keys().asSequence().associateWith { o.get(it) } }

    @Test
    fun `focus state parses the contract's example`() {
        val m = Incoming.parse("""{"type": "focus.state",
            "active": true, "id": "f1a2", "kind": "focus", "reason": "Finish the DBMS assignment", "topic": "",
            "startedAt": 1765090000.0, "endsAt": 1765093600.0, "now": 1765090123.4,
            "apps": ["com.instagram.android", "com.google.android.youtube"],
            "graceUntil": 0, "undoUntil": 1765090010.0, "tries": 2, "status": "active",
            "bank": {"seconds": 900, "earned": 600, "perUse": 300, "earnEvery": 1500},
            "projection": 2,
            "defaults": {"apps": ["com.instagram.android"], "minutes": [25, 60, 90]},
            "neverLock": ["com.android.dialer"]}""") as Incoming.FocusUpdate
        val s = m.state
        assertTrue(s.active)
        assertEquals("f1a2", s.id)
        assertEquals("Finish the DBMS assignment", s.reason)
        assertEquals(1765093600.0, s.endsAt, 0.0)
        assertEquals(1765090123.4, s.now, 0.0)
        assertEquals(listOf("com.instagram.android", "com.google.android.youtube"), s.apps)
        assertEquals(0.0, s.graceUntil, 0.0)
        assertEquals(2, s.tries)
        assertEquals(Bank(900, 600, 300, 1500), s.bank)
        assertEquals(2, s.projection)
        assertEquals(listOf(25, 60, 90), s.defaultMinutes)
        assertEquals(listOf("com.android.dialer"), s.neverLock)
        assertEquals(0.0, s.offset, 0.0)            // set by FocusEngine when it arrives, never read from the PC
    }

    @Test
    fun `focus state tolerates nulls and missing fields`() {
        val s = (Incoming.parse("""{"type":"focus.state","active":true,"id":null,"reason":null,"endsAt":"soon"}""")
            as Incoming.FocusUpdate).state
        assertEquals("", s.id)
        assertEquals("", s.reason)
        assertEquals(0.0, s.endsAt, 0.0)
        assertFalse(s.running(0.0))
        assertEquals(Bank(), s.bank)
        assertEquals(Focus.QUICK, s.defaultMinutes)
    }

    @Test
    fun `phone req carries its id, op and args`() {
        val m = Incoming.parse("""{"type":"phone.req","id":"c0ffee","op":"notifications.list","args":{"sinceMinutes":240,"limit":50}}""")
            as Incoming.PhoneReq
        assertEquals("c0ffee", m.id)
        assertEquals("notifications.list", m.op)
        assertEquals(240, m.args.getInt("sinceMinutes"))
        val bare = Incoming.parse("""{"type":"phone.req","id":"x","op":"status"}""") as Incoming.PhoneReq
        assertEquals(0, bare.args.length())
        assertNull(Incoming.parse("""{"type":"phone.req","op":"status"}"""))     // nothing to answer to
    }

    @Test
    fun `an alert parses with its actions`() {
        val m = Incoming.parse("""{"type":"alert","id":"a1","kind":"approval","title":"Approval needed",
            "body":"Codex asks to push to main. Fingerprint required.",
            "actions":[{"id":"approve","label":"Approve","biometric":true},{"id":"deny","label":"Deny"},{"label":"no id"}],
            "ask":"push to main?","ttl":600}""") as Incoming.Alert
        val a = m.alert
        assertEquals("a1", a.id)
        assertEquals("approval", a.kind)
        assertEquals("Approval needed", a.title)
        assertEquals(listOf(AlertButton("approve", "Approve", true), AlertButton("deny", "Deny", false)), a.actions)
        assertEquals("push to main?", a.ask)
        assertEquals(600, a.ttl)
        assertEquals("", a.challenge)
        val signed = (Incoming.parse("""{"type":"alert","id":"a2","kind":"approval","challenge":"Y2hhbGxlbmdl"}""") as Incoming.Alert).alert
        assertEquals("Y2hhbGxlbmdl", signed.challenge)
        assertNull(Incoming.parse("""{"type":"alert","title":"no id"}"""))
    }

    @Test
    fun `the approval signature covers the alert, the action and the challenge`() {
        assertEquals("auren-approval\na1\napprove\nY2hh", String(ApprovalKey.message("a1", "approve", "Y2hh"), Charsets.UTF_8))
    }

    @Test
    fun `alert clear names the alert`() {
        assertEquals(Incoming.AlertClear("a1"), Incoming.parse("""{"type":"alert.clear","id":"a1"}"""))
        assertNull(Incoming.parse("""{"type":"alert.clear"}"""))
    }

    @Test
    fun `the phone's focus requests have the contract's shapes`() {
        val start = JSONObject(Outgoing.focusStart("r1", 60, "Finish it", listOf("a", "b")))
        assertEquals("focus.start", start.getString("type"))
        assertEquals("r1", start.getString("id"))
        assertEquals(60, start.getInt("minutes"))
        assertEquals("Finish it", start.getString("reason"))
        assertEquals(listOf("a", "b"), start.getJSONArray("apps").let { a -> (0 until a.length()).map(a::getString) })
        assertEquals("focus", start.getString("kind"))
        assertEquals("", start.getString("topic"))

        // Every request about a running session names it (protocol-v2 §4).
        assertEquals(mapOf("type" to "focus.undo", "id" to "r2", "session" to "f1"), fields(Outgoing.focusUndo("r2", "f1")))
        assertEquals(mapOf("type" to "focus.extend", "id" to "r3", "minutes" to 15, "session" to "f1"),
            fields(Outgoing.focusExtend("r3", 15, "f1")))
        assertEquals(mapOf("type" to "focus.grace", "id" to "r4", "minutes" to 3, "session" to "f1"),
            fields(Outgoing.focusGrace("r4", 3, "f1")))
        assertEquals(mapOf("type" to "focus.grace.end", "id" to "r5", "session" to "f1"), fields(Outgoing.focusGraceEnd("r5", "f1")))
        val attempt = JSONObject(Outgoing.focusAttempt("r6", "com.instagram.android"))
        assertEquals("focus.attempt", attempt.getString("type"))
        assertEquals("com.instagram.android", attempt.getString("pkg"))
    }

    @Test
    fun `phone res, alert action and phone event have the contract's shapes`() {
        val res = JSONObject(Outgoing.phoneRes("c0ffee", JSONObject().put("ok", true).put("battery", 80)))
        assertEquals("phone.res", res.getString("type"))
        assertEquals("c0ffee", res.getString("id"))
        assertTrue(res.getBoolean("ok"))
        assertEquals(80, res.getInt("battery"))

        val act = JSONObject(Outgoing.alertAction("a1", "approve", true))
        assertEquals("alert.action", act.getString("type"))
        assertEquals("a1", act.getString("id"))
        assertEquals("approve", act.getString("action"))
        assertTrue(act.getBoolean("biometric"))
        assertFalse(act.has("signature"))
        assertEquals("c2ln", JSONObject(Outgoing.alertAction("a1", "approve", true, "c2ln")).getString("signature"))

        assertEquals(mapOf("type" to "key.register", "id" to "k1", "publicKey" to "cHVi", "alg" to "ES256"),
            fields(Outgoing.keyRegister("k1", "cHVi")))

        val ev = JSONObject(Outgoing.phoneEvent("ring.stopped"))
        assertEquals("phone.event", ev.getString("type"))
        assertEquals("ring.stopped", ev.getString("event"))
    }

    @Test
    fun `an alert's notification goes on a final ack and stays with the reason otherwise`() {
        for (final in listOf("ok", "approved", "denied", "refused", "refused: expired", "approved: pushed")) assertNull(final, ackProblem(final))
        assertEquals("Auren is busy. Try again in a moment.", ackProblem("busy"))
        assertEquals("Bad signature", ackProblem("error: bad signature"))
        assertEquals("Your PC couldn't take that.", ackProblem("error:"))
    }

    @Test
    fun `only the alert the PC holds now can be answered`() {
        val a = PhoneAlert("approval-abc", "approval", "Approval needed", "", listOf(AlertButton("approve", "Approve", true)),
            challenge = "c1")
        val renewed = a.copy(challenge = "c2")
        // The same alert and challenge: it answers. A newer challenge for the same id: the old copy is stale.
        assertEquals(Standing.LIVE, alertStanding(a, 0, a, cleared = false, now = 1000))
        assertEquals(Standing.STALE, alertStanding(renewed, 0, a, cleared = false, now = 1000))
        // Past its absolute deadline: stale, live or not.
        assertEquals(Standing.STALE, alertStanding(a, 999, a, cleared = false, now = 1000))
        assertEquals(Standing.LIVE, alertStanding(a, 1001, a, cleared = false, now = 1000))
        // Cleared by the PC: never back. Nothing known (the process restarted): the copy is taken until its deadline.
        assertEquals(Standing.STALE, alertStanding(null, 0, a, cleared = true, now = 1000))
        assertEquals(Standing.ADOPT, alertStanding(null, 5000, a, cleared = false, now = 1000))
        assertEquals(Standing.STALE, alertStanding(null, 500, a, cleared = false, now = 1000))
    }
}
