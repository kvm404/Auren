package app.auren.phone

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SpokenTest {
    private fun spans(text: String) = sentenceSpans(text).map { text.substring(it.first, it.last + 1) }

    @Test fun splitsSentencesAsThePcDoes() {
        assertEquals(listOf("Done.", "The build passed!", "Ship it?"), spans("  Done. The build passed!  Ship it?  "))
        assertEquals(listOf("v1.2 is out", ), spans("v1.2 is out"))     // no space after the dot: one sentence
        assertEquals(emptyList<String>(), spans("   "))
    }

    @Test fun followsEachSentenceByItsOwnSamples() {
        val text = "One two. Three four five."
        val (a, b) = sentenceSpans(text)
        val line = Timeline()
        assertEquals(0, line.heard(500))                // nothing made yet
        line.begin(a, 0)
        line.end(8_000)
        line.begin(b, 8_000)
        line.end(24_000)
        assertEquals(0, line.heard(0))
        assertEquals(4, line.heard(4_000))              // half of "One two." (8 chars)
        assertEquals(b.first, line.heard(8_000))        // the second sentence starts with its own audio
        assertEquals(b.first + 8, line.heard(16_000))   // half of "Three four five." (16 chars)
        assertEquals(text.length, line.heard(99_000))   // past the end: all of it
    }

    @Test fun estimatesASentenceStillBeingMadeAtTheUsualPace() {
        val text = "A sentence still being made by the voice."
        val line = Timeline()
        line.begin(sentenceSpans(text)[0], 1_000)
        val tenChars = (10 * Timeline.SAMPLES_PER_CHAR).toLong()
        assertEquals(10, line.heard(1_000 + tenChars))
        assertEquals(text.length, line.heard(10_000_000))     // never past its own end
    }

    @Test fun learnsThePaceFromTheSentencesHeard() {
        val text = "This first sentence is long enough. And this one is being made."
        val (a, b) = sentenceSpans(text)
        val line = Timeline()
        val fast = 800L                                 // samples per char: faster than the usual 1600
        line.begin(a, 0)
        line.end((a.last + 1 - a.first) * fast)
        val start = (a.last + 1 - a.first) * fast
        line.begin(b, start)
        assertEquals(b.first + 5, line.heard(start + 5 * fast))
    }

    @Test fun cuesAreSentencesAndLongOnesBreakAtAClause() {
        val text = "Short one. " +
            "This sentence runs on for quite a while, so the caption cuts it after the comma near its middle instead."
        val cues = cuesOf(text, max = 70)
        val shown = cues.map { text.substring(it.start, it.end) }
        assertEquals("Short one.", shown[0])
        assertEquals("This sentence runs on for quite a while,", shown[1])
        assertEquals("so the caption cuts it after the comma near its middle instead.", shown[2])
        cues.forEach { c -> assertTrue(c.end - c.start <= 70) }
        assertEquals(listOf("so", "the"), cues[2].words.take(2).map { it.text })
        assertEquals(text.indexOf("so the"), cues[2].words[0].start)
    }

    @Test fun aLongCueWithoutAClauseBreaksBeforeTheWordThatOverflows() {
        val text = (1..30).joinToString(" ") { "word$it" }
        val cues = cuesOf(text, max = 40)
        assertTrue(cues.size > 1)
        cues.forEach { assertTrue(it.end - it.start <= 40) }
        assertEquals(text.split(" "), cues.flatMap { c -> c.words.map { it.text } })
    }

    @Test fun aLongSentenceSplitsEvenlyNotLeavingAWordAlone() {
        // Seen on the emulator: cut greedily, this left "running." as a cue of its own.
        val text = "I haven't shared your screen yet, so I can't say what's on it or whether the tests are still running."
        val shown = cuesOf(text).map { text.substring(it.start, it.end) }
        assertEquals(listOf("I haven't shared your screen yet,", "so I can't say what's on it or whether the tests are still running."), shown)
        val plain = (1..30).joinToString(" ") { "word$it" }        // 200 chars, no clause: three even parts
        val lengths = cuesOf(plain, max = 90).map { it.end - it.start }
        assertEquals(3, lengths.size)
        assertTrue(lengths.max() - lengths.min() <= 12)
    }

    @Test fun aClauseNeverCostsAnExtraCue() {
        // Cut at the comma after word 14, the rest (94) would need two more cues; cut evenly, it fits in one.
        val text = (1..33).joinToString(" ") { if (it == 14) "word," else "word" }
        val lengths = cuesOf(text, max = 90).map { it.end - it.start }
        assertEquals(2, lengths.size)
        assertTrue(lengths.all { it <= 90 })
        // The cut at the comma comes first and doesn't fit; a later one that does still wins.
        val short = "abcdef, xx xx xxxxx"
        assertEquals(listOf("abcdef, xx", "xx xxxxx"), cuesOf(short, max = 10).map { short.substring(it.start, it.end) })
        // Counted by whole words, not characters: "a, b" leaves "crocodile kitten" for two cues, "a," for three.
        assertEquals(3, cuesOf("a, b crocodile kitten", max = 10).size)
    }

    @Test fun aSingleWordLongerThanACueStillShows() {
        val word = "x".repeat(120)
        assertEquals(listOf(word), cuesOf(word, max = 40).flatMap { c -> c.words.map { it.text } })
    }
}
