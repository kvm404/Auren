package app.auren.phone

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** protocol-v2 §2 on the phone: a reply goes only to the notification the PC read. */
class PhoneFeaturesTest {
    @Test
    fun `a reply goes only to the notification the PC read`() {
        assertNull(replyProblem(livePostTime = 1_765_090_000_123, asked = 1_765_090_000_123, authRequired = false, keyguardLocked = true))
        // A newer notification under the same key (the conversation moved on), or no postTime at all.
        assertEquals("that notification changed: read them again", replyProblem(1_765_090_000_500, 1_765_090_000_123, false, false))
        assertEquals("that notification changed: read them again", replyProblem(1_765_090_000_123, null, false, false))
    }

    @Test
    fun `a reply that needs the phone unlocked waits for it`() {
        assertEquals("unlock the phone to reply to this one", replyProblem(5, 5, authRequired = true, keyguardLocked = true))
        assertNull(replyProblem(5, 5, authRequired = true, keyguardLocked = false))
        assertNull(replyProblem(5, 5, authRequired = false, keyguardLocked = true))
        // The changed notification is said first: unlocking wouldn't help.
        assertEquals("that notification changed: read them again", replyProblem(6, 5, authRequired = true, keyguardLocked = true))
    }

    @Test
    fun `a reply to another profile's notification is refused, its lock can't be read`() {
        val why = "this one is from another profile (like Work), and Auren can't tell if it's unlocked: reply on the phone"
        // Even with the phone unlocked and no authentication asked for: the work profile locks on its own.
        assertEquals(why, replyProblem(5, 5, authRequired = false, keyguardLocked = false, ownProfile = false))
        assertEquals(why, replyProblem(5, 5, authRequired = true, keyguardLocked = true, ownProfile = false))
        assertNull(replyProblem(5, 5, authRequired = false, keyguardLocked = false, ownProfile = true))
        assertEquals("that notification changed: read them again", replyProblem(6, 5, false, false, ownProfile = false))
    }
}
