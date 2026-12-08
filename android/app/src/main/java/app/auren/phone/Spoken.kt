package app.auren.phone

/**
 * Following a reply as it is read aloud, so the screen can show each word as it is said. Pure: the voice
 * feeds [Timeline] where each sentence's audio begins and ends; the captions ask it how far the listener has got.
 */

/** The sentences of [text], as character ranges [start, end): split after . ! ? and the space that follows,
 *  as the PC's voice splits them (voice.py `sentences`). Blank text has none. */
fun sentenceSpans(text: String): List<IntRange> {
    val spans = mutableListOf<IntRange>()
    var from = 0
    for (m in SENTENCE_END.findAll(text)) {
        addSpan(text, from, m.range.first, spans)
        from = m.range.last + 1
    }
    addSpan(text, from, text.length, spans)
    return spans
}

private fun addSpan(text: String, from: Int, to: Int, into: MutableList<IntRange>) {
    var a = from
    var b = to
    while (a < b && text[a].isWhitespace()) a++
    while (b > a && text[b - 1].isWhitespace()) b--
    if (a < b) into += a until b
}

private val SENTENCE_END = Regex("(?<=[.!?])\\s+")

/**
 * Where each sentence of one utterance sits in its audio, in samples from its start. A sentence's start is
 * known when its first audio is made, its end once all of it is: until then its length is estimated from the
 * pace of the sentences before it (or [SAMPLES_PER_CHAR]). Written by the voice's thread, read by the UI's.
 */
class Timeline {
    private class Piece(val chars: IntRange, val start: Long, val end: Long)

    @Volatile private var pieces: List<Piece> = emptyList()

    /** The sentence [chars] begins at sample [start]. */
    fun begin(chars: IntRange, start: Long) {
        pieces = pieces + Piece(chars, start, -1)
    }

    /** The sentence begun last ends at sample [end]. */
    fun end(end: Long) {
        val p = pieces.lastOrNull() ?: return
        pieces = pieces.dropLast(1) + Piece(p.chars, p.start, end)
    }

    /** How many characters have begun to be heard once [played] samples have played: a word counts as soon as
     *  its first letter's moment comes. 0 before the first sentence's audio. */
    fun heard(played: Long): Int {
        val ps = pieces
        val p = ps.lastOrNull { it.start <= played } ?: return 0
        val chars = p.chars.last + 1 - p.chars.first
        val length = if (p.end > p.start) p.end - p.start else (chars * pace(ps)).toLong()
        val f = ((played - p.start).toDouble() / length.coerceAtLeast(1)).coerceIn(0.0, 1.0)
        return p.chars.first + (f * chars).toInt().coerceAtMost(chars)
    }

    /** Samples per character in the sentences heard so far, or the usual pace. */
    private fun pace(ps: List<Piece>): Double {
        var samples = 0L
        var chars = 0
        for (p in ps) if (p.end > p.start) {
            samples += p.end - p.start
            chars += p.chars.last + 1 - p.chars.first
        }
        return if (chars >= 20) samples.toDouble() / chars else SAMPLES_PER_CHAR
    }

    companion object {
        /** About 15 characters a second: the voices' usual pace. */
        const val CHARS_PER_SECOND = 15
        /** [CHARS_PER_SECOND] at 24 kHz. */
        const val SAMPLES_PER_CHAR = 24_000.0 / CHARS_PER_SECOND
    }
}

/** One word of a caption: [text] at [start] in the reply. */
data class Word(val text: String, val start: Int)

/** What the caption shows at once: a sentence, or a part of a long one, and its words. */
data class Cue(val start: Int, val end: Int, val words: List<Word>)

/**
 * [text] in cues of at most about [max] characters: each sentence is one, and a long one is cut into even
 * parts, at a comma, semicolon, colon or dash near where an even cut would fall when there is one, so no
 * part is left with a word or two.
 */
fun cuesOf(text: String, max: Int = 90): List<Cue> {
    val cues = mutableListOf<Cue>()
    for (span in sentenceSpans(text)) {
        val words = WORD.findAll(text.substring(span.first, span.last + 1))
            .map { Word(it.value, span.first + it.range.first) }.toList()
        var from = 0
        while (from < words.size) {
            val rest = words.last().end() - words[from].start
            var to = words.size
            if (rest > max) {
                val parts = fewest(words, from, max)
                val target = rest.toDouble() / parts
                var best = Double.MAX_VALUE
                for (end in from + 1 until words.size) {
                    val length = words[end - 1].end() - words[from].start
                    if (length > max && end > from + 1) break
                    // Only cuts that keep the fewest cues: a comma never buys an extra one.
                    if (fewest(words, end, max) != parts - 1) continue
                    val clause = if (words[end - 1].text.last() in ",;:—–") target * 0.35 else 0.0
                    val cost = Math.abs(length - target) - clause
                    if (cost < best) {
                        best = cost
                        to = end
                    }
                }
            }
            cues += Cue(words[from].start, words[to - 1].end(), words.subList(from, to))
            from = to
        }
    }
    return cues
}

/** The fewest cues of at most [max] characters that [words] from [from] fit in: filling each in turn is fewest. */
private fun fewest(words: List<Word>, from: Int, max: Int): Int {
    var n = 0
    var i = from
    while (i < words.size) {
        var j = i + 1
        while (j < words.size && words[j].end() - words[i].start <= max) j++
        n++
        i = j
    }
    return n
}

private fun Word.end() = start + text.length
private val WORD = Regex("\\S+")
