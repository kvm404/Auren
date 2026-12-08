package app.auren.phone.ui

import android.os.SystemClock
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.SizeTransform
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameMillis
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.Cue
import app.auren.phone.LinkKind
import app.auren.phone.Remote
import app.auren.phone.Who
import app.auren.phone.cuesOf
import kotlinx.coroutines.delay
import kotlin.math.min

/**
 * A reply as it is said: [heard] gives how many of [text]'s characters have been said by now. [live] while it
 * is being said; afterwards it is held a moment, and [heard] no longer moves. [paced] when [heard] is only an
 * estimate (the PC's voice, a reply not read aloud), so once it ends the last of it is shown whole.
 */
internal class Voiced(val key: Any, val text: String, val live: Boolean, val paced: Boolean, val heard: () -> Int)

/**
 * The reply being said, wherever it is said: this phone reading it aloud (each word timed from its audio), the
 * PC reading one at the desk (each sentence as the PC starts it, the words within it paced), or, with reading
 * aloud off, a new reply shown at a reading pace. Once it ends it is held, still, for [HOLD_MS]; null when
 * nothing has been said lately.
 */
@Composable
internal fun rememberVoiced(): Voiced? {
    val reading by Remote.speaker.reading.collectAsStateWithLifecycle()
    val st by Remote.state.collectAsStateWithLifecycle()
    val lines by Remote.lines.collectAsStateWithLifecycle()
    val readAloud by Remote.readAloud.collectAsStateWithLifecycle()
    val link by Remote.link.collectAsStateWithLifecycle()

    val phone = reading?.let { r -> remember(r) { Voiced(r, r.text, live = true, paced = false) { Remote.speaker.heard(r.n) } } }

    // The PC's last state stays "speaking" when the link drops mid-sentence: only a connected PC is speaking.
    val deskText = if (st.state == "speaking" && link.kind == LinkKind.CONNECTED) st.reply.ifBlank { st.detail } else ""
    val pace = remember(deskText) { if (deskText.isBlank()) null else DeskPace(deskText, if (st.voice) 15f else 40f) }
    SideEffect { pace?.sentence(st.detail) }
    val desk = pace?.let { p -> remember(p) { Voiced(p, p.text, live = true, paced = true, p::heard) } }

    val newest = lines.lastOrNull { it.who == Who.AUREN }
    val seen = remember { newest?.id }              // the reply there on arrival isn't new
    var fresh by remember { mutableStateOf<Voiced?>(null) }
    LaunchedEffect(newest?.id) {
        fresh = null
        if (newest == null || newest.id == seen || readAloud) return@LaunchedEffect
        // Nor is history loaded from the PC: its replies keep the time they were made.
        if (System.currentTimeMillis() - newest.at > FRESH_MS) return@LaunchedEffect
        val t0 = SystemClock.elapsedRealtime()
        fresh = Voiced(newest.id, newest.text, live = true, paced = true) { ((SystemClock.elapsedRealtime() - t0) * READ_CPS / 1000).toInt() }
        delay(newest.text.length * 1000L / READ_CPS + 300)
        fresh = null
    }

    val now = phone ?: desk ?: fresh
    var held by remember { mutableStateOf<Voiced?>(null) }
    LaunchedEffect(now) {
        if (now != null) {
            held = now
            return@LaunchedEffect
        }
        val last = held ?: return@LaunchedEffect
        held = Voiced(last.key, last.text, live = false, last.paced) { 0 }
        delay(HOLD_MS)
        held = null
    }
    return now ?: held
}

/**
 * The PC reading [text] aloud at the desk. It names each sentence as its sound begins; within one, the words
 * go at [cps] characters a second, learned from how long the sentences before it took. Main thread only.
 */
private class DeskPace(val text: String, private var cps: Float) {
    private var said = ""
    private var from = 0
    private var length = 0
    private var at = -1L                            // when the current sentence began; -1 before the first

    fun sentence(s: String) {
        if (s.isBlank() || s == said) return
        // After the sentence before: "Say hello. Hello." mustn't find the second inside the first.
        val after = if (at < 0) 0 else from + length
        val i = text.indexOf(s, after).takeIf { it >= 0 } ?: text.indexOf(s).takeIf { it >= 0 } ?: return
        val t = SystemClock.elapsedRealtime()
        if (at >= 0 && i > from) {
            val took = (t - at) / 1000f
            if (took > 0.4f) cps = (cps + length / took) / 2
            cps = cps.coerceIn(8f, 40f)
        }
        said = s
        from = i
        length = s.length
        at = t
    }

    fun heard(): Int =
        if (at < 0) 0 else from + min(length, ((SystemClock.elapsedRealtime() - at) * cps / 1000).toInt())
}

/**
 * Live subtitles: the words appear as they are said, each rising into place, the newest lit in the accent's
 * light before it settles to white. A sentence (or a part of a long one) at a time: when the voice moves on, the
 * old one slides up and away and the next rises in. A hairline under it shows how much of the reply is said.
 */
@Composable
internal fun SpokenCaption(v: Voiced, modifier: Modifier = Modifier) {
    val cues = remember(v.text) { cuesOf(v.text) }
    if (cues.isEmpty()) return
    val length = v.text.length
    var heard by remember(v.key) { mutableIntStateOf(0) }
    val source by rememberUpdatedState(v.heard)
    LaunchedEffect(v.key, v.live) {
        if (!v.live) {
            // A paced reply that ended in its last cue was said through: show the rest of it. One timed from
            // this phone's audio already shows each word heard, and one cut off (Stop, a new turn) keeps those.
            if (v.paced && heard >= cues.last().start) heard = length
            return@LaunchedEffect
        }
        while (true) {
            withFrameMillis { }
            val h = source().coerceAtMost(length)
            if (h > heard) heard = h                // never back: a word shown stays shown
        }
    }
    val cue = cues.indexOfLast { it.start < heard }.coerceAtLeast(0)
    val progress by animateFloatAsState(heard.toFloat() / length, spring(stiffness = Spring.StiffnessLow), label = "said")
    val track = Color.White.copy(alpha = 0.12f)
    val bar = Live.Accent
    val multi = cues.size > 1
    AnimatedContent(
        Shown(v.key, cue, cues[cue]),
        modifier
            .clearAndSetSemantics { contentDescription = v.text }
            .drawWithContent {
                drawContent()
                if (!multi) return@drawWithContent
                val h = 2.dp.toPx()
                val y = size.height - h
                drawRoundRect(track, Offset(0f, y), Size(size.width, h), CornerRadius(h))
                drawRoundRect(bar, Offset(0f, y), Size(size.width * progress, h), CornerRadius(h))
            }
            .padding(bottom = if (multi) 9.dp else 0.dp),
        transitionSpec = {
            // On through the reply, and on to the next reply: up. Only a cue coming back (never, today) goes down.
            val up = targetState.key != initialState.key || targetState.index > initialState.index
            (slideInVertically(spring(0.86f, 320f)) { if (up) it else -it } + fadeIn(tween(220, 40)))
                .togetherWith(slideOutVertically(tween(260)) { if (up) -it else it } + fadeOut(tween(180)))
                .using(SizeTransform(clip = true) { _, _ -> spring(0.9f, 420f) })
        },
        contentAlignment = Alignment.BottomStart,
        label = "cue",
    ) { s ->
        // The reply before this one, leaving: its cue as it was, whole.
        val mine = s.key == v.key
        CueWords(s.cue, if (mine) heard else Int.MAX_VALUE, live = mine && v.live)
    }
}

/** What the caption shows: cue [index] of the reply [key]. */
private data class Shown(val key: Any, val index: Int, val cue: Cue)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CueWords(cue: Cue, heard: Int, live: Boolean) {
    val newest = cue.words.indexOfLast { it.start < heard }
    // Every word of the cue is laid out from the start, unsaid ones unseen: lines break once, nothing shifts.
    FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalArrangement = Arrangement.spacedBy(1.dp)) {
        cue.words.forEachIndexed { i, w ->
            key(w.start) { SpokenWord(w.text, shown = i <= newest, now = live && i == newest) }
        }
    }
}

@Composable
private fun SpokenWord(text: String, shown: Boolean, now: Boolean) {
    val p = remember { Animatable(if (shown) 1f else 0f) }
    LaunchedEffect(shown) {
        p.animateTo(if (shown) 1f else 0f, if (shown) spring(0.62f, 380f) else snap())
    }
    val color by animateColorAsState(if (now) Glow else Live.Text, tween(if (now) 120 else 700), label = "word")
    val rise = with(LocalDensity.current) { 12.dp.toPx() }
    Text(
        text,
        color = color,
        style = WordStyle,
        modifier = Modifier.graphicsLayer {
            val f = p.value
            alpha = f.coerceIn(0f, 1f)
            translationY = (1f - f) * rise
            val s = 0.9f + 0.1f * f
            scaleX = s
            scaleY = s
            transformOrigin = TransformOrigin(0f, 1f)
        },
    )
}

/** The newest word's light: the accent, raised toward white so it reads on a dark scrim. */
private val Glow = Color(0xFFB4C8FF)
private val WordStyle = TextStyle(
    fontSize = 18.sp,
    lineHeight = 25.sp,
    fontWeight = FontWeight.Medium,
    letterSpacing = 0.1.sp,
    shadow = Shadow(Color.Black.copy(alpha = 0.6f), Offset(0f, 1f), 6f),
)

/** A reply not read aloud appears at about this many characters a second: brisk, still easy to follow. */
private const val READ_CPS = 32
private const val HOLD_MS = 3_500L
/** A reply made longer ago than this came with the history, not just now. */
private const val FRESH_MS = 15_000L
