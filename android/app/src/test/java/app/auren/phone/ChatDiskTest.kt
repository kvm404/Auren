package app.auren.phone

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.util.concurrent.CountDownLatch
import kotlin.concurrent.thread

class ChatDiskTest {
    @get:Rule val tmp = TemporaryFolder()

    @Test
    fun `chat lines, steps, draft, sessionId, pending and recent asks round-trip`() {
        val disk = ChatDisk(tmp.root.resolve("chat.json"))
        val lines = listOf(
            Line("q1", Who.YOU, "Brief me", waiting = false, at = 1000L, delivery = Delivery.ANSWERED),
            Line("r-q1", Who.AUREN, "All quiet.", at = 1005L,
                steps = listOf(ActivityStep("s1", "done", "Checking reminders", "memory_search", 1.0))),
            Line("q2", Who.YOU, "Check status", waiting = true, at = 2000L, delivery = Delivery.WAITING),
        )
        val pending = mapOf("q2" to """{"type":"ask","id":"q2","text":"Check status"}""")
        val saved = ChatState(
            owner = "fp1/dev1",
            sessionId = "sess-1",
            lines = lines,
            draft = "half typed",
            recentAsks = listOf("Brief me", "Check status"),
            pending = pending,
        )
        disk.save(saved)

        val loaded = ChatDisk(tmp.root.resolve("chat.json")).load("fp1/dev1")
        assertEquals("sess-1", loaded.sessionId)
        assertEquals("half typed", loaded.draft)
        assertEquals(listOf("Brief me", "Check status"), loaded.recentAsks)
        assertEquals(pending, loaded.pending)
        assertEquals(3, loaded.lines.size)
        assertEquals(Delivery.ANSWERED, loaded.lines[0].delivery)
        assertEquals("memory_search", loaded.lines[1].steps.single().tool)
        assertTrue(loaded.lines[2].waiting)
        assertEquals(Delivery.WAITING, loaded.lines[2].delivery)
    }

    @Test
    fun `clear removes persisted chat file synchronously`() {
        val file = tmp.root.resolve("chat.json")
        val disk = ChatDisk(file)
        disk.save(ChatState("fp1/dev1", "sess-1", listOf(Line("q1", Who.YOU, "hi"))))
        assertTrue(file.exists())
        disk.clear()
        assertEquals(ChatState("fp1/dev1"), disk.load("fp1/dev1"))
        assertTrue(!file.exists())
    }

    @Test
    fun `another pairing never opens with the old pc's chat`() {
        val disk = ChatDisk(tmp.root.resolve("chat.json"))
        disk.save(ChatState("pc-a/dev-1", "s1", listOf(Line("q1", Who.YOU, "secret")), "draft", listOf("secret")))
        assertEquals(ChatState("pc-b/dev-2"), disk.load("pc-b/dev-2"))
        assertEquals(ChatState(""), disk.load(""))
    }

    @Test
    fun `concurrent saves leave valid atomic json and no temp files`() {
        val disk = ChatDisk(tmp.root.resolve("chat.json"))
        val go = CountDownLatch(1)
        val threads = (1..12).map { n ->
            thread {
                go.await()
                repeat(15) { i ->
                    disk.save(ChatState("a/1", "s$n", listOf(Line("l$i", Who.YOU, "msg $n-$i")), "d$i", listOf("r$i")))
                }
            }
        }
        go.countDown()
        threads.forEach { it.join() }
        val loaded = disk.load("a/1")
        assertEquals(1, loaded.lines.size)
        assertEquals(listOf("chat.json"), tmp.root.list()!!.toList())
    }
}
