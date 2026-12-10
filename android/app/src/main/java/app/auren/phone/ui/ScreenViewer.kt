package app.auren.phone.ui

import android.Manifest
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.SurfaceTexture
import android.os.SystemClock
import android.view.Surface
import android.view.TextureView
import android.view.accessibility.AccessibilityManager
import androidx.activity.compose.LocalActivity
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.displayCutout
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsIgnoringVisibility
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.changedToDown
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.LinkKind
import app.auren.phone.Remote
import app.auren.phone.ScreenStream
import app.auren.phone.ScreenViewport
import app.auren.phone.Talk
import app.auren.phone.Who
import kotlin.math.roundToInt
import kotlinx.coroutines.delay

/** The live screens' own matte palette: no glow, no outlines, just tone. */
/** The live screens' own matte palette: aliased directly to Au so there is zero color drift. */
internal object Live {
    val Bg = Au.Night
    val Surface = Au.Glass
    val Raised = Au.Raised
    val Press = Au.Interactive
    val Text = Au.Text
    val Muted = Au.Muted
    val Faint = Au.Faint
    val Accent = Au.Accent
    val Red = Au.Red
}

/**
 * The PC's screen, live, with Auren still at hand: hold the orb to talk, or turn hands-free on, and its words
 * show in the caption bar under the stream. The stream runs while this screen is visible: it stops when the
 * app goes to the background or the screen closes, so the PC never records for nobody.
 */
@OptIn(ExperimentalLayoutApi::class)  // systemBarsIgnoringVisibility
@Composable
fun ScreenViewerScreen(
    onClose: () -> Unit,
    onOpenLive: () -> Unit,
    askMic: (() -> Unit) -> Unit,
    monitor: String? = null,
) {
    val status by ScreenStream.status.collectAsStateWithLifecycle()
    WatchScreen(active = true, monitor = monitor)
    val link by Remote.link.collectAsStateWithLifecycle()
    val st by Remote.state.collectAsStateWithLifecycle()
    val talk by Remote.talk.collectAsStateWithLifecycle()
    val level by Remote.level.collectAsStateWithLifecycle()
    val speaking by Remote.speaker.speaking.collectAsStateWithLifecycle()
    val conversation by Remote.conversation.collectAsStateWithLifecycle()
    val connected = link.kind == LinkKind.CONNECTED
    val caption = rememberCaption()
    val miniMood = moodOf(st.state, st.awaiting, connected).let { m ->
        when {
            m == Mood.OFF || m == Mood.AWAITING || m == Mood.ERROR -> m
            speaking -> Mood.SPEAKING
            talk != null && m == Mood.IDLE -> Mood.LISTENING
            else -> m
        }
    }
    // Landscape speaks in Live mode's bubble: the same words, typed out the same way, for replies from now on.
    val lines by Remote.lines.collectAsStateWithLifecycle()
    val liveSteps by Remote.liveSteps.collectAsStateWithLifecycle()
    val initialReplyId = rememberSaveable { lines.lastOrNull { it.who == Who.AUREN }?.id.orEmpty() }
    val sessionReply = lines.lastOrNull { it.who == Who.AUREN }?.takeIf { it.id != initialReplyId && it.text.isNotBlank() }
    var goneReply by rememberSaveable { mutableStateOf("") }  // landscape's pill: the reply it has put away
    val bubble = bubbleCaptionOf(st, miniMood, liveSteps.lastOrNull()?.label, sessionReply, caption)
    // Landscape's pill keeps the whole reply up while it's spoken (Live shows the sentence being heard) and
    // reveals it in step with the voice; the PC's sentence events pace it.
    val pill = if (bubble?.kind == CaptionKind.SPEAKING && sessionReply != null) Caption(CaptionKind.SPEAKING, sessionReply.text) else bubble
    val readAloud by Remote.readAloud.collectAsStateWithLifecycle()

    val landscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    Immersive(landscape)
    var chrome by remember(landscape) { mutableStateOf(true) }  // landscape: the controls over the stream show
    var poke by remember { mutableIntStateOf(0) }       // a touch: the controls stay a while longer
    var menuOpen by remember { mutableStateOf(false) }
    val ctx = LocalContext.current
    val explore = remember(ctx) { ctx.getSystemService(AccessibilityManager::class.java)?.isTouchExplorationEnabled == true }
    LaunchedEffect(landscape, chrome, poke, menuOpen) {
        if (landscape && chrome && !menuOpen && !explore) {
            delay(CHROME_MS)
            chrome = false
        }
    }

    // One Box and one ScreenVideo in both orientations: the video keeps its place in the composition, so a
    // rotation only resizes the TextureView instead of tearing down its surface and the decoder with it.
    Box(
        Modifier.fillMaxSize().background(if (landscape) Color.Black else Live.Bg)
            .pointerInput(Unit) {
                awaitPointerEventScope {                // sees every touch first, takes none
                    while (true) {
                        if (awaitPointerEvent(PointerEventPass.Initial).changes.any { it.changedToDown() }) poke++
                    }
                }
            },
    ) {
        Column(if (landscape) Modifier.fillMaxSize() else Modifier.fillMaxSize().systemBarsPadding()) {
            if (!landscape) {
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    RoundButton("Back", onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, null, tint = Live.Text) }
                    MonitorPill(status, Modifier.weight(1f))
                    Pill("Live", onOpenLive, contentLabel = "Open Live mode")
                }
            }
            ScreenVideo(
                status,
                Modifier.weight(1f).fillMaxWidth(),
                onTap = if (landscape) ({ chrome = !chrome }) else null,
            )
            if (!landscape) {
                Row(
                    Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    MiniVisor(miniMood, level, Modifier.size(44.dp), blindfold = st.blindfold)
                    Spacer(Modifier.width(12.dp))
                    CaptionLine(caption, st.ask, Modifier.weight(1f))
                }
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 16.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    HandsFreeButton(conversation, connected, askMic)
                    MicOrb(connected, talk, level, askMic, size = 68.dp)
                    Spacer(Modifier.size(52.dp))
                }
            }
        }
        if (landscape) {
            // Over the stream: translucent backings, opaque text. The cutout and the (hidden) bars' places
            // are kept clear, ignoring visibility so a swipe that shows the bars doesn't move the controls.
            Box(
                Modifier.fillMaxSize()
                    .windowInsetsPadding(WindowInsets.displayCutout.union(WindowInsets.systemBarsIgnoringVisibility))
                    .padding(12.dp),
            ) {
                Fade(chrome, Modifier.align(Alignment.TopStart)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        RoundButton("Back", onClose, fill = Scrim) {
                            Icon(Icons.AutoMirrored.Filled.ArrowBack, null, tint = Live.Text)
                        }
                        MonitorPill(status, fill = Scrim, onMenu = { menuOpen = it })
                    }
                }
                Fade(chrome, Modifier.align(Alignment.TopEnd)) {
                    Pill("Live", onOpenLive, fill = Scrim, contentLabel = "Open Live mode")
                }
                // The voice controls, in the right thumb's reach. The orb never hides; hands-free stays while on.
                Column(
                    Modifier.align(Alignment.BottomEnd),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Fade(chrome || conversation) {
                        HandsFreeButton(conversation, connected, askMic, size = 48.dp, idleFill = Scrim)
                    }
                    MicOrb(connected, talk, level, askMic, size = 60.dp, idleAlpha = 0.8f)
                }
                PillBubble(
                    pill,
                    replyKeyOf(bubble, sessionReply),
                    st.ask,
                    talking = miniMood == Mood.SPEAKING,
                    heard = st.detail.takeIf { st.state == "speaking" && it.isNotBlank() },
                    voiceDue = readAloud,
                    hint = chrome,
                    gone = goneReply,
                    onGone = { goneReply = it },
                    face = { MiniVisor(miniMood, level, Modifier.size(30.dp), blindfold = st.blindfold) },
                    modifier = Modifier.align(Alignment.BottomCenter).padding(horizontal = 92.dp).widthIn(max = 520.dp),
                )
            }
        }
    }
}

/** Landscape hides the status and navigation bars (a swipe from an edge shows them for a moment). */
@Composable
private fun Immersive(on: Boolean) {
    val view = LocalView.current
    val window = LocalActivity.current?.window ?: return
    DisposableEffect(on, window) {
        val bars = WindowCompat.getInsetsController(window, view)
        if (on) {
            bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            bars.hide(WindowInsetsCompat.Type.systemBars())
        }
        onDispose { if (on) bars.show(WindowInsetsCompat.Type.systemBars()) }
    }
}

/** Fades in and out; gone means gone, so a hidden control can't be tapped or focused. */
@Composable
private fun Fade(visible: Boolean, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    AnimatedVisibility(visible, modifier, enter = fadeIn(tween(180)), exit = fadeOut(tween(180))) { content() }
}

/**
 * Landscape's caption: the translucent pill with Auren's face, moving as Live mode's bubble does. It pops up
 * with what was heard, the work, a Yes/No or the reply. A reply is revealed word by word in step with the voice
 * ([SpokenPace]): a little ahead of it, the lines already spoken dimmed, the newest kept in view as it scrolls
 * up. With no voice it types out at Live mode's pace. [GONE_MS] after a reply is shown and [talking] is over,
 * it slides away. [hint] (the controls showing)
 * keeps it up with the idle hint when there is nothing to say. [gone] is the reply already put away, kept by
 * the caller so a rotation to portrait and back doesn't bring it up again.
 */
@Composable
private fun PillBubble(
    caption: Caption?,
    typeKey: String,
    ask: String,
    talking: Boolean,
    heard: String?,
    voiceDue: Boolean,
    hint: Boolean,
    gone: String,
    onGone: (String) -> Unit,
    face: @Composable () -> Unit,
    modifier: Modifier = Modifier,
) {
    val isReply = caption?.kind == CaptionKind.SPEAKING && typeKey.isNotEmpty()
    val text = caption?.text.orEmpty()
    var typed by remember(typeKey, text) { mutableIntStateOf(if (isReply) 0 else text.length) }
    var dim by remember(typeKey, text) { mutableIntStateOf(0) }    // the spoken lines before the one being read
    val talkingNow by rememberUpdatedState(talking)
    val heardNow by rememberUpdatedState(heard)
    val voiceDueNow by rememberUpdatedState(voiceDue)
    LaunchedEffect(typeKey, text) {
        if (!isReply) return@LaunchedEffect
        val step = (text.length / 90).coerceIn(1, 3)   // Live mode's pace, toward the goal
        val start = SystemClock.uptimeMillis()
        var spokeAt = -1L                              // when the voice started on this reply
        var quietAt = -1L                              // when it last went quiet
        var anchor = 0                                 // where the voice was at anchorAt
        var anchorAt = 0L
        var sentence: IntRange? = null                 // the sentence the PC says it is speaking
        var said: String? = null
        while (typed < text.length) {
            val now = SystemClock.uptimeMillis()
            if (talkingNow) {
                if (spokeAt < 0) { spokeAt = now; anchorAt = now }
                quietAt = -1L
                val h = heardNow
                if (h != null && h != said) {
                    said = h
                    SpokenPace.locate(text, h, sentence?.first ?: 0)?.let { sentence = it; anchor = it.first; anchorAt = now }
                }
            } else if (spokeAt >= 0 && quietAt < 0) quietAt = now
            val goal = when {
                spokeAt >= 0 && quietAt >= 0 && now - quietAt > QUIET_MS -> { dim = 0; text.length }   // spoken, or stopped
                spokeAt >= 0 -> {
                    val at = SpokenPace.at(anchor, now - anchorAt, sentence, text.length)
                    dim = SpokenPace.lineStart(text, at)
                    SpokenPace.reveal(text, at, sentence)
                }
                now - start > (if (voiceDueNow) VOICE_WAIT_MS else NO_VOICE_MS) -> text.length         // no voice: type
                else -> SpokenPace.reveal(text, 0, null)                                               // the voice starts
            }
            if (typed < goal) typed = (typed + step).coerceAtMost(goal)
            delay(22L)
        }
        dim = 0
    }
    LaunchedEffect(typeKey, typed >= text.length, talking) {
        if (isReply && typed >= text.length && !talking) {
            delay(GONE_MS)
            onGone(typeKey)
        }
    }
    val shown = caption?.takeUnless { isReply && typeKey == gone }
    // What the pill last showed (null: the hint), kept so it leaves with those words. Not state: only read
    // while it slides away.
    val last = remember { arrayOfNulls<Caption>(1) }
    if (shown != null) last[0] = shown else if (hint) last[0] = null
    val say = shown ?: last[0]
    val pinned = say?.kind == CaptionKind.AWAITING
    AnimatedVisibility(
        shown != null || hint,
        modifier,
        enter = fadeIn() + slideInVertically { it / 4 },
        exit = fadeOut() + slideOutVertically { it / 4 },
    ) {
        Row(
            Modifier.clip(RoundedCornerShape(18.dp))
                .background(Color.Black.copy(alpha = if (pinned) 0.88f else 0.78f))
                .animateContentSize()
                .padding(start = 8.dp, end = 14.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            face()
            Spacer(Modifier.width(10.dp))
            when {
                say == null -> Text("Hold to talk, or go hands-free", color = Live.Faint, fontSize = 14.sp)
                say.kind == CaptionKind.AWAITING -> CaptionLine(say, ask)
                else -> if (say === shown && isReply) PillWords(say, text.take(typed), dim.coerceAtMost(typed)) else PillWords(say, say.text)
            }
        }
    }
}

/**
 * What was heard, small, over Auren's words; a long reply scrolls up as it's revealed, a few lines showing, the
 * newest at the bottom. The first [dim] characters (lines already spoken) are dimmed.
 */
@Composable
private fun PillWords(c: Caption, words: String, dim: Int = 0) {
    val muted = c.kind == CaptionKind.THINKING || (c.kind == CaptionKind.LISTENING && c.text == "Listening…")
    val scroll = rememberScrollState()
    // On the measured height, not the text: a word that wraps onto a new line scrolls it into view.
    LaunchedEffect(scroll.maxValue) { if (scroll.maxValue > 0) scroll.animateScrollTo(scroll.maxValue) }
    Column {
        if (c.heard.isNotBlank()) {
            Text(c.heard, color = Live.Muted, fontSize = 13.sp, fontStyle = FontStyle.Italic,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Box(Modifier.heightIn(max = 64.dp).verticalScroll(scroll)) {
            Text(
                if (dim <= 0) AnnotatedString(words) else buildAnnotatedString {
                    withStyle(SpanStyle(color = Live.Muted)) { append(words.take(dim)) }
                    append(words.drop(dim))
                },
                color = when {
                    c.kind == CaptionKind.ERROR -> Live.Red
                    muted -> Live.Muted
                    else -> Live.Text
                },
                fontStyle = if (muted) FontStyle.Italic else FontStyle.Normal,
                fontSize = 15.sp,
                lineHeight = 21.sp,
            )
        }
    }
}

private const val GONE_MS = 2_000L
private const val QUIET_MS = 700L          // the voice quiet this long: it's done (it pauses between sentences)
private const val VOICE_WAIT_MS = 4_000L   // the phone reads aloud: how long its voice gets to start
private const val NO_VOICE_MS = 1_500L     // otherwise: how long the PC's voice gets before the reply types out

/**
 * Where a reply's reveal stands while it's spoken. The voice reads about 16-17 characters a second, pauses
 * included (measured on the phone: 399 characters in 25.4 s, 229 in 13.2 s); [CPS] is a touch faster, so the
 * text drifts ahead of the voice rather than behind it, and [LEAD] shows the next word or two. When the PC
 * says which sentence it's speaking, that resets the estimate and holds it inside the sentence.
 */
internal object SpokenPace {
    const val CPS = 18
    const val LEAD = 24

    /** The character the voice is at: [anchor] plus [elapsedMs] at [CPS], kept inside [sentence] if known. */
    fun at(anchor: Int, elapsedMs: Long, sentence: IntRange?, length: Int): Int {
        val est = anchor + (elapsedMs * CPS / 1000).toInt()
        return (if (sentence == null) est else est.coerceIn(sentence.first, sentence.last + 1)).coerceIn(0, length)
    }

    /** How much to show with the voice [at]: [LEAD] further, to the end of a word, at most [LEAD] past [sentence]. */
    fun reveal(text: String, at: Int, sentence: IntRange?): Int {
        var goal = at + LEAD
        if (sentence != null) goal = goal.coerceAtMost(sentence.last + 1 + LEAD)
        goal = goal.coerceIn(0, text.length)
        while (goal < text.length && !text[goal].isWhitespace()) goal++
        return goal
    }

    /** Where the sentence holding [at] starts: what comes before it has been spoken. */
    fun lineStart(text: String, at: Int): Int {
        var i = at.coerceIn(0, text.length) - 1
        while (i > 0 && !(text[i].isWhitespace() && text[i - 1] in ".!?")) i--
        return i.coerceAtLeast(0)
    }

    /** [heard] in [text], from [from] on (sentences come in order), else anywhere; null if it isn't there. */
    fun locate(text: String, heard: String, from: Int): IntRange? {
        val h = heard.trim()
        if (h.isEmpty()) return null
        val i = text.indexOf(h, from).takeIf { it >= 0 } ?: text.indexOf(h).takeIf { it >= 0 } ?: return null
        return i until i + h.length
    }
}

/** The backing of a control over the stream: dark enough for white on a white PC screen, the stream still shows. */
private val Scrim = Color.Black.copy(alpha = 0.45f)
private const val CHROME_MS = 4_000L

/**
 * Keeps the PC's screen streaming while [active] and the app is in the foreground. ON_STOP (the app goes to
 * the background, the phone locks) and leaving the composition both close /v1/screen.
 */
@Composable
internal fun WatchScreen(active: Boolean, monitor: String? = null) {
    val owner = LocalLifecycleOwner.current
    val wanted by rememberUpdatedState(monitor)
    val token = remember { Any() }
    LaunchedEffect(active, monitor) {
        if (active && !monitor.isNullOrBlank()) ScreenStream.switchMonitor(monitor)
    }
    DisposableEffect(owner, active) {
        if (!active) return@DisposableEffect onDispose { }
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START ->
                    ScreenStream.acquire(token, wanted?.ifEmpty { null } ?: ScreenStream.status.value.monitor.ifEmpty { null })
                Lifecycle.Event.ON_STOP -> ScreenStream.release(token)
                else -> Unit
            }
        }
        owner.lifecycle.addObserver(observer)       // a started owner sends ON_START right away
        onDispose {
            owner.lifecycle.removeObserver(observer)
            ScreenStream.release(token)
        }
    }
}

/**
 * The stream itself: the video fits the space with its own shape, pinch zooms, one finger pans the zoomed
 * picture, and a double tap zooms in or back out; a single tap calls [onTap]. A wait, an error or a stop shows
 * over it.
 */
@Composable
internal fun ScreenVideo(
    status: ScreenStream.Status,
    modifier: Modifier = Modifier,
    onExpand: (() -> Unit)? = null,
    onTap: (() -> Unit)? = null,
) {
    val tapNow by rememberUpdatedState(onTap)
    val density = LocalDensity.current
    var box by remember { mutableStateOf(IntSize.Zero) }
    val vw = status.width.takeIf { it > 0 } ?: 16
    val vh = status.height.takeIf { it > 0 } ?: 9
    var vp by remember { mutableStateOf(ScreenViewport(1f, 1f, vw, vh)) }
    vp = vp.resized(box.width.toFloat().coerceAtLeast(1f), box.height.toFloat().coerceAtLeast(1f), vw, vh)
    val vpNow by rememberUpdatedState(vp)

    Box(
        modifier.clipToBounds().background(Color.Black).onSizeChanged { box = it }
            .pointerInput(Unit) {
                detectTransformGestures { centroid, pan, zoom, _ ->
                    vp = vpNow.zoom(zoom, centroid.x, centroid.y, pan.x, pan.y)
                }
            }
            .pointerInput(Unit) {
                detectTapGestures(onTap = { tapNow?.invoke() }, onDoubleTap = { vp = vpNow.toggle(it.x, it.y) })
            }
            .semantics {
                contentDescription = "The PC's screen, live. Pinch to zoom."
                if (onTap != null) onClick(label = "Show or hide the controls") { onTap(); true }
            },
    ) {
        Box(
            Modifier.fillMaxSize().graphicsLayer {
                transformOrigin = TransformOrigin(0f, 0f)
                scaleX = vp.scale
                scaleY = vp.scale
                translationX = vp.offsetX
                translationY = vp.offsetY
            },
        ) {
            AndroidView(
                factory = { ctx -> TextureView(ctx).apply { surfaceTextureListener = SurfaceLink() } },
                modifier = Modifier.offset { IntOffset(vp.fitLeft.roundToInt(), vp.fitTop.roundToInt()) }
                    .size(with(density) { vp.fitWidth.toDp() }, with(density) { vp.fitHeight.toDp() }),
            )
        }
        StreamState(status)
        if (onExpand != null && status.showing) {
            Box(Modifier.align(Alignment.TopEnd).padding(10.dp)) {
                RoundButton("Full screen", onExpand, size = 36.dp, fill = Color.Black.copy(alpha = 0.55f)) {
                    ExpandGlyph(Live.Text)
                }
            }
        }
    }
}

/** A wait, an error or a stop, over the video. */
@Composable
private fun BoxScope.StreamState(status: ScreenStream.Status) {
    val waiting = status.phase == ScreenStream.Phase.Connecting ||
        (status.phase == ScreenStream.Phase.Live && !status.showing)
    val over = status.phase == ScreenStream.Phase.Error || status.phase == ScreenStream.Phase.Idle
    AnimatedVisibility(waiting || over, Modifier.matchParentSize(), enter = fadeIn(), exit = fadeOut()) {
        Column(
            Modifier.fillMaxSize().background(if (over) Live.Bg else Color.Transparent).padding(24.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(14.dp, Alignment.CenterVertically),
        ) {
            if (waiting) {
                CircularProgressIndicator(Modifier.size(26.dp), color = Live.Muted, strokeWidth = 2.dp)
                Text(status.message.ifEmpty { "Waiting for the first frame…" }, color = Live.Muted, fontSize = 14.sp)
            } else {
                ScreenGlyph(Live.Faint, Modifier.size(40.dp))
                Text(
                    if (status.phase == ScreenStream.Phase.Error) "The screen isn't showing" else "The stream stopped",
                    color = Live.Text, fontSize = 16.sp, fontWeight = FontWeight.Medium,
                )
                if (status.message.isNotEmpty()) {
                    Text(status.message.replaceFirstChar { it.uppercase() }, color = Live.Muted, fontSize = 14.sp)
                }
                Pill("Watch again", { ScreenStream.restart(status.monitor.ifEmpty { null }) }, icon = Icons.Filled.Refresh)
            }
        }
    }
}

/** Hands the TextureView's surface to the stream; the decoder lets go of it before it is released. */
private class SurfaceLink : TextureView.SurfaceTextureListener {
    private var surface: Surface? = null

    override fun onSurfaceTextureAvailable(texture: SurfaceTexture, width: Int, height: Int) {
        surface = Surface(texture).also { ScreenStream.attach(it) }
    }

    override fun onSurfaceTextureSizeChanged(texture: SurfaceTexture, width: Int, height: Int) = Unit

    override fun onSurfaceTextureDestroyed(texture: SurfaceTexture): Boolean {
        surface?.let {
            ScreenStream.detach(it)
            it.release()
        }
        surface = null
        return true
    }

    override fun onSurfaceTextureUpdated(texture: SurfaceTexture) = Unit
}

/** The monitor being shown; a tap picks another when the PC has more than one. */
@Composable
private fun MonitorPill(
    status: ScreenStream.Status,
    modifier: Modifier = Modifier,
    fill: Color = Live.Surface,
    onMenu: (Boolean) -> Unit = {},
) {
    var open by remember { mutableStateOf(false) }
    LaunchedEffect(open) { onMenu(open) }
    val many = status.monitors.size > 1
    val name = status.monitor.ifEmpty { "PC screen" }
    Box(modifier, contentAlignment = Alignment.Center) {
        Row(
            Modifier.clip(CircleShape).background(fill)
                .then(if (many) Modifier.clickable(onClickLabel = "Choose a monitor") { open = true } else Modifier)
                .padding(horizontal = 14.dp, vertical = 9.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            LiveDot(status.phase == ScreenStream.Phase.Live && status.showing)
            Spacer(Modifier.width(8.dp))
            Text(name, color = Live.Text, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (many) Icon(Icons.Filled.KeyboardArrowDown, null, tint = Live.Muted, modifier = Modifier.size(18.dp))
        }
        DropdownMenu(open, { open = false }) {
            status.monitors.forEach { m ->
                DropdownMenuItem(
                    text = { Text("${m.name}  ·  ${m.width}×${m.height}") },
                    onClick = {
                        open = false
                        if (m.name != status.monitor) ScreenStream.switchMonitor(m.name)
                    },
                )
            }
        }
    }
}

@Composable
private fun LiveDot(on: Boolean) {
    val c = if (on) Live.Red else Live.Faint
    Canvas(Modifier.size(8.dp)) { drawCircle(c) }
}

/** One line of what Auren is doing or saying, next to the small mascot. */
@Composable
private fun CaptionLine(caption: Caption?, ask: String, modifier: Modifier = Modifier) {
    Column(modifier) {
        when {
            caption == null -> Text("Hold to talk, or go hands-free", color = Live.Faint, fontSize = 14.sp)
            caption.kind == CaptionKind.AWAITING -> {
                Text(caption.text, color = Live.Text, fontSize = 15.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Row(Modifier.padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill("Yes", { Remote.answer(true, ask) }, fill = Live.Accent, small = true)
                    Pill("No", { Remote.answer(false, ask) }, small = true)
                }
            }
            else -> {
                if (caption.heard.isNotBlank()) {
                    Text(caption.heard, color = Live.Muted, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        fontStyle = androidx.compose.ui.text.font.FontStyle.Italic)
                }
                Text(caption.text, color = if (caption.kind == CaptionKind.ERROR) Live.Red else Live.Text,
                    fontSize = 15.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}

// --- controls shared with Live mode -------------------------------------------------------------------------

@Composable
internal fun RoundButton(
    label: String,
    onClick: () -> Unit,
    size: Dp = 44.dp,
    fill: Color = Live.Surface,
    enabled: Boolean = true,
    content: @Composable () -> Unit,
) {
    Box(
        Modifier.size(size).clip(CircleShape).background(fill)
            .clickable(enabled = enabled, role = Role.Button, onClickLabel = label, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { content() }
}

@Composable
internal fun Pill(
    text: String,
    onClick: () -> Unit,
    fill: Color = Live.Surface,
    icon: ImageVector? = null,
    small: Boolean = false,
    contentLabel: String = text,
) {
    Row(
        Modifier.clip(CircleShape).background(fill)
            .clickable(role = Role.Button, onClickLabel = contentLabel, onClick = onClick)
            .padding(horizontal = if (small) 14.dp else 16.dp, vertical = if (small) 6.dp else 9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) {
            Icon(icon, null, tint = Live.Text, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(6.dp))
        }
        Text(text, color = Live.Text, fontSize = if (small) 13.sp else 14.sp, fontWeight = FontWeight.Medium)
    }
}

/**
 * Hold to talk: it listens while held and sends on release; a cancelled gesture drops the recording. A tap
 * while it listens (hands-free too) sends what it heard. Without the microphone permission it asks first.
 */
@Composable
internal fun MicOrb(
    enabled: Boolean,
    talk: Talk?,
    level: Float,
    askMic: (() -> Unit) -> Unit,
    size: Dp = 64.dp,
    idleAlpha: Float = 1f,
) {
    val on = talk != null
    val enabledNow by rememberUpdatedState(enabled)
    val talkNow by rememberUpdatedState(talk)
    val haptics = LocalHapticFeedback.current
    val ctx = LocalContext.current
    val lv by animateFloatAsState(if (on) level else 0f, tween(90), label = "lv")
    val onness by animateFloatAsState(if (on) 1f else 0f, tween(200), label = "on")
    Box(
        contentAlignment = Alignment.Center,
        modifier = Modifier.size(size + 20.dp)
            .semantics {
                role = Role.Button
                contentDescription = if (on) "Send voice message" else "Hold to talk"
                stateDescription = if (on) "Listening" else "Idle"
                onClick(label = if (on) "Send" else "Talk") {
                    if (talkNow != null) {
                        Remote.talkStop()
                        true
                    } else if (enabledNow) {
                        askMic { Remote.talkStart(handsFree = false) }
                        true
                    } else false
                }
            }
            .pointerInput(Unit) {
                awaitEachGesture {
                    val down = awaitFirstDown(requireUnconsumed = false)
                    if (talkNow != null) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        Remote.talkStop()
                        return@awaitEachGesture
                    }
                    if (!enabledNow) return@awaitEachGesture
                    if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) !=
                        PackageManager.PERMISSION_GRANTED
                    ) {
                        askMic {}                   // no recording starts after the dialog: the finger has lifted
                        return@awaitEachGesture
                    }
                    haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                    val mine = if (Remote.talkStart(handsFree = false)) Remote.talk.value?.id else null
                    var released = false
                    try {
                        while (true) {
                            val event = awaitPointerEvent()
                            val change = event.changes.firstOrNull { it.id == down.id } ?: event.changes.firstOrNull()
                            if (change == null || !change.pressed) {
                                released = change != null
                                break
                            }
                        }
                    } finally {
                        if (mine != null && Remote.talk.value?.id == mine) {
                            if (released) Remote.talkStop() else Remote.cancel()
                        }
                    }
                }
            },
    ) {
        Canvas(Modifier.fillMaxSize()) {
            val r = (this.size.minDimension / 2) * (size.toPx() / (size + 20.dp).toPx())
            if (on) drawCircle(Live.Accent.copy(alpha = 0.16f + 0.2f * lv), r * (1.08f + 0.22f * lv))
            drawCircle(
                when {
                    !enabled && !on -> Live.Raised
                    on -> Live.Accent.copy(alpha = 0.9f + 0.1f * onness)
                    else -> Live.Accent.copy(alpha = idleAlpha)
                },
                r,
            )
        }
        MicGlyph(if (enabled || on) Color.White else Live.Faint, Modifier.size(size * 0.36f))
    }
}

/** Hands-free on or off: a live conversation that listens again after each reply. */
@Composable
internal fun HandsFreeButton(
    conversation: Boolean,
    enabled: Boolean,
    askMic: (() -> Unit) -> Unit,
    size: Dp = 52.dp,
    idleFill: Color = Live.Surface,
) {
    RoundButton(
        if (conversation) "Turn hands-free off" else "Go hands-free",
        { if (conversation) Remote.stopConversation() else askMic { Remote.startConversation() } },
        size = size,
        fill = if (conversation) Live.Accent else idleFill,
        enabled = enabled || conversation,
    ) {
        WaveGlyph(if (enabled || conversation) Color.White else Live.Faint, Modifier.size(size * 0.42f))
    }
}

// --- glyphs (material-icons-core has no microphone, pause or captions) -------------------------------------

@Composable
internal fun MicGlyph(color: Color, modifier: Modifier = Modifier.size(22.dp)) {
    Canvas(modifier) {
        val w = size.width
        val s = Stroke(w * 0.09f, cap = StrokeCap.Round)
        drawRoundRect(color, Offset(w * 0.36f, w * 0.06f), Size(w * 0.28f, w * 0.5f), CornerRadius(w * 0.14f))
        drawArc(color, 0f, 180f, false, Offset(w * 0.22f, w * 0.26f), Size(w * 0.56f, w * 0.48f), style = s)
        drawLine(color, Offset(w * 0.5f, w * 0.74f), Offset(w * 0.5f, w * 0.92f), w * 0.09f)
    }
}

@Composable
internal fun WaveGlyph(color: Color, modifier: Modifier = Modifier.size(22.dp)) {
    Canvas(modifier) {
        val w = size.width
        val h = size.height
        listOf(0.35f, 0.7f, 1f, 0.6f, 0.3f).forEachIndexed { i, k ->
            val x = w * (0.1f + i * 0.2f)
            drawLine(color, Offset(x, h / 2 - h * 0.42f * k), Offset(x, h / 2 + h * 0.42f * k), w * 0.1f, StrokeCap.Round)
        }
    }
}

@Composable
internal fun PauseGlyph(color: Color, modifier: Modifier = Modifier.size(22.dp)) {
    Canvas(modifier) {
        val w = size.width
        val bar = Size(w * 0.22f, w * 0.7f)
        drawRoundRect(color, Offset(w * 0.2f, w * 0.15f), bar, CornerRadius(w * 0.06f))
        drawRoundRect(color, Offset(w * 0.58f, w * 0.15f), bar, CornerRadius(w * 0.06f))
    }
}

@Composable
internal fun CaptionsGlyph(color: Color, modifier: Modifier = Modifier.size(22.dp)) {
    Canvas(modifier) {
        val w = size.width
        val s = Stroke(w * 0.08f, cap = StrokeCap.Round)
        drawRoundRect(color, Offset(w * 0.06f, w * 0.18f), Size(w * 0.88f, w * 0.64f), CornerRadius(w * 0.12f), style = s)
        drawLine(color, Offset(w * 0.24f, w * 0.44f), Offset(w * 0.5f, w * 0.44f), w * 0.08f, StrokeCap.Round)
        drawLine(color, Offset(w * 0.58f, w * 0.44f), Offset(w * 0.76f, w * 0.44f), w * 0.08f, StrokeCap.Round)
        drawLine(color, Offset(w * 0.24f, w * 0.6f), Offset(w * 0.4f, w * 0.6f), w * 0.08f, StrokeCap.Round)
        drawLine(color, Offset(w * 0.48f, w * 0.6f), Offset(w * 0.76f, w * 0.6f), w * 0.08f, StrokeCap.Round)
    }
}

@Composable
internal fun ScreenGlyph(color: Color, modifier: Modifier = Modifier.size(22.dp)) {
    Canvas(modifier) {
        val w = size.width
        val s = Stroke(w * 0.08f, cap = StrokeCap.Round)
        drawRoundRect(color, Offset(w * 0.08f, w * 0.14f), Size(w * 0.84f, w * 0.56f), CornerRadius(w * 0.08f), style = s)
        drawLine(color, Offset(w * 0.5f, w * 0.7f), Offset(w * 0.5f, w * 0.84f), w * 0.08f)
        drawLine(color, Offset(w * 0.3f, w * 0.86f), Offset(w * 0.7f, w * 0.86f), w * 0.08f, StrokeCap.Round)
    }
}

@Composable
private fun ExpandGlyph(color: Color, modifier: Modifier = Modifier.size(16.dp)) {
    Canvas(modifier) {
        val w = size.width
        val t = w * 0.12f
        fun corner(x: Float, y: Float, dx: Float, dy: Float) {
            drawLine(color, Offset(x, y), Offset(x + dx * w * 0.32f, y), t, StrokeCap.Round)
            drawLine(color, Offset(x, y), Offset(x, y + dy * w * 0.32f), t, StrokeCap.Round)
        }
        corner(w * 0.08f, w * 0.08f, 1f, 1f)
        corner(w * 0.92f, w * 0.08f, -1f, 1f)
        corner(w * 0.08f, w * 0.92f, 1f, -1f)
        corner(w * 0.92f, w * 0.92f, -1f, -1f)
    }
}

/** What the captions show: the state's words, the last thing said held for a moment after it ends. */
@Composable
internal fun rememberCaption(): Caption? {
    val st by Remote.state.collectAsStateWithLifecycle()
    val steps by Remote.liveSteps.collectAsStateWithLifecycle()
    var held by remember { mutableStateOf("") }
    LaunchedEffect(st.state, st.detail) {
        when (st.state) {
            "speaking" -> if (st.detail.isNotBlank()) held = st.detail
            "listening", "thinking", "working", "error" -> held = ""
            else -> if (held.isNotEmpty()) {
                kotlinx.coroutines.delay(HOLD_MS)
                held = ""
            }
        }
    }
    return captionOf(st, steps.lastOrNull()?.label, held)
}

private const val HOLD_MS = 2_500L
