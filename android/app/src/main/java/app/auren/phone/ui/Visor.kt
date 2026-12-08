package app.auren.phone.ui

import android.provider.Settings
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.FastOutLinearInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.LinearOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * What Auren is doing, as the mascot shows it. Mirrors the desktop moods in mascot/mascots/common/MascotBase.qml;
 * OFF is the desktop's `off` + `asleep` together (grey, sunk to the ground, thruster out, z's drifting).
 */
enum class Mood { IDLE, LISTENING, THINKING, WORKING, SPEAKING, AWAITING, ERROR, OFF }

fun moodOf(state: String, awaiting: Boolean, connected: Boolean): Mood = when {
    !connected -> Mood.OFF
    awaiting -> Mood.AWAITING
    else -> when (state) {
        "listening" -> Mood.LISTENING
        "thinking" -> Mood.THINKING
        "working" -> Mood.WORKING
        "speaking" -> Mood.SPEAKING
        "error" -> Mood.ERROR
        "off", "starting" -> Mood.OFF
        else -> Mood.IDLE
    }
}

fun Mood.label(): String = when (this) {
    Mood.IDLE -> "ready"
    Mood.LISTENING -> "listening"
    Mood.THINKING -> "thinking"
    Mood.WORKING -> "working"
    Mood.SPEAKING -> "speaking"
    Mood.AWAITING -> "waiting for you"
    Mood.ERROR -> "something broke"
    Mood.OFF -> "offline"
}

/** The accent a mood lights the room with (background glow, status pills, companion halo). */
fun Mood.tint(): Color = when (this) {
    Mood.LISTENING -> Au.Holo
    Mood.ERROR -> Au.Red
    Mood.OFF -> Au.Faint
    Mood.IDLE -> Au.CobaltLight
    else -> Au.Gold
}

/**
 * Which part of Auren's stage a view shows, in stage units (the desktop's 16 x 13 grid; the head is x 3..13,
 * y 2.2..9.8). FULL keeps room for the radio rings, the "?" and the z's; BUST is the head and hands for avatars.
 */
enum class Framing(val x0: Float, val y0: Float, val w: Float, val h: Float) {
    FULL(-4f, -5.8f, 24f, 19.2f),
    COMPANION(-2.2f, -4.6f, 20.4f, 17.6f),
    BUST(-0.7f, -1.0f, 17.4f, 13.4f),
}

/** A small head-and-hands Auren for top bars and pills. */
@Composable
fun MiniVisor(mood: Mood, level: Float, modifier: Modifier = Modifier, blindfold: Boolean = false) =
    Visor(mood, level, modifier.clipToBounds(), framing = Framing.BUST, blindfold = blindfold, interactive = false)

/**
 * Auren, the desktop hover-bot (mascot/mascots/auren/Auren.qml + AurenEye.qml + common/MascotBase.qml) redrawn in
 * Compose: the same 16 x 13 unit stage, colours, poses and oscillators. Every pose is a sum of oscillators on one
 * clock times mood weights that ease in and out, so moods blend instead of jumping.
 *
 * Only the draw phase reads the clock and weights, so a running mascot redraws each frame without recomposing.
 * Tapping him (when [interactive]) does the desktop poke: a squash, a hop and a happy ^ ^ wave.
 */
@Composable
fun Visor(
    mood: Mood,
    level: Float,
    modifier: Modifier = Modifier,
    framing: Framing = Framing.FULL,
    blindfold: Boolean = false,
    interactive: Boolean = true,
    onTap: (() -> Unit)? = null,
) {
    val rig = remember { Rig() }
    val scope = rememberCoroutineScope()
    val moodNow by rememberUpdatedState(mood)
    val levelNow by rememberUpdatedState(level)
    val ctx = LocalContext.current
    val still = remember {
        runCatching { Settings.Global.getFloat(ctx.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f }
            .getOrDefault(false)
    }

    val off = mood == Mood.OFF
    val asleep = off
    // ---- mood weights (MascotBase.qml), eased like the desktop's Behaviors ----
    val wBreath = animateFloatAsState(if (off) 0f else if (mood == Mood.IDLE || mood == Mood.SPEAKING) 1f else 0.4f, tween(400), label = "breath")
    val wTall = animateFloatAsState(if (mood == Mood.LISTENING) 1f else 0f, tween(220, easing = OutBack), label = "tall")
    val wListen = animateFloatAsState(if (mood == Mood.LISTENING) 1f else 0f, tween(250), label = "listen")
    val wSway = animateFloatAsState(if (mood == Mood.THINKING) 1f else 0f, tween(350), label = "sway")
    val wWork = animateFloatAsState(if (mood == Mood.WORKING) 1f else 0f, tween(250), label = "work")
    val wSpeak = animateFloatAsState(if (mood == Mood.SPEAKING) 1f else 0f, tween(250), label = "speak")
    val wAsk = animateFloatAsState(if (mood == Mood.AWAITING) 1f else 0f, tween(400, easing = OutBack), label = "ask")
    val wSleep = animateFloatAsState(if (asleep) 1f else 0f, tween(900), label = "sleep")
    val wError = animateFloatAsState(if (mood == Mood.ERROR) 1f else 0f, tween(250), label = "error")
    val wHappy = animateFloatAsState(if (rig.happy) 1f else 0f, tween(250), label = "happy")
    val wBlind = animateFloatAsState(if (blindfold && !off) 1f else 0f, tween(450), label = "blind")
    val wOff = animateFloatAsState(if (off) 1f else 0f, tween(600), label = "off")

    // ---- the clock: every frame while awake, ~15 fps while off (only the z's drift) ----
    LaunchedEffect(still) {
        if (still) return@LaunchedEffect
        var last = withFrameNanos { it }
        while (true) {
            if (moodNow == Mood.OFF) delay(60)
            val now = withFrameNanos { it }
            val dt = ((now - last) / 1e9f).coerceIn(0f, 0.1f)
            last = now
            rig.tick(dt, moodNow, levelNow)
        }
    }

    // ---- blinking: every 2.2–6.4 s, sometimes twice (never asleep, off or dizzy) ----
    LaunchedEffect(mood) {
        rig.blink.snapTo(0f)
        if (mood == Mood.OFF || mood == Mood.ERROR) return@LaunchedEffect
        delay(900)
        while (true) {
            rig.doBlink()
            if (Math.random() < 0.18) { delay(260); rig.doBlink() }
            delay((2200 + Math.random() * 4200).toLong())
        }
    }

    // ---- glancing around while idle ----
    LaunchedEffect(mood) {
        if (mood != Mood.IDLE) { rig.glanceX = 0f; rig.glanceY = 0f; return@LaunchedEffect }
        while (true) {
            delay((2500 + Math.random() * 5500).toLong())
            if (Math.random() < 0.45) { rig.glanceX = 0f; rig.glanceY = 0f }
            else { rig.glanceX = (Math.random() * 2 - 1).toFloat(); rig.glanceY = (Math.random() * 1.2 - 0.6).toFloat() }
        }
    }

    // ---- one-off moves: a hop when a reply starts, a happy face when it ends, a shake on errors ----
    var lastMood by remember { mutableStateOf(mood) }
    LaunchedEffect(mood) {
        val was = lastMood
        lastMood = mood
        if (was == mood) return@LaunchedEffect
        if (mood == Mood.SPEAKING) rig.poke(scope, happy = false)
        if (was == Mood.SPEAKING && mood == Mood.IDLE) rig.cheer(scope, 1100)
        if (was == Mood.OFF && mood == Mood.IDLE) rig.poke(scope, happy = true)
        if (mood == Mood.ERROR) rig.shake(scope)
    }

    val w = Weights(wBreath, wTall, wListen, wSway, wWork, wSpeak, wAsk, wSleep, wError, wHappy, wBlind, wOff)
    val tapMod = if (interactive) Modifier.pointerInput(Unit) {
        detectTapGestures { if (moodNow != Mood.OFF) rig.poke(scope, happy = true); onTap?.invoke() }
    } else Modifier

    Canvas(
        modifier
            .then(tapMod)
            .semantics { contentDescription = "Auren, ${mood.label()}" + if (blindfold) ", blindfolded" else "" },
    ) {
        val u = min(size.width / framing.w, size.height / framing.h)
        val ox = (size.width - framing.w * u) / 2f - framing.x0 * u
        val oy = (size.height - framing.h * u) / 2f - framing.y0 * u
        withTransform({
            translate(ox, oy)
            scale(u, u, pivot = Offset.Zero)
        }) {
            drawAuren(rig, w, off, 1f / u)
        }
    }
}

// Overshoot like Qt's Easing.OutBack.
private val OutBack = CubicBezierEasing(0.34f, 1.56f, 0.64f, 1f)

private class Weights(
    val breath: State<Float>, val tall: State<Float>, val listen: State<Float>, val sway: State<Float>,
    val work: State<Float>, val speak: State<Float>, val ask: State<Float>, val sleep: State<Float>,
    val error: State<Float>, val happy: State<Float>, val blind: State<Float>, val off: State<Float>,
)

/** The mascot's live state: the clock, the VU-meter loudness, blink, where the eyes look, and the one-off moves. */
private class Rig {
    var t by mutableFloatStateOf(0f)
    var lv by mutableFloatStateOf(0f)
    var lookX by mutableFloatStateOf(0f)
    var lookY by mutableFloatStateOf(0f)
    var glanceX = 0f
    var glanceY = 0f
    var happy by mutableStateOf(false)
    val blink = Animatable(0f)
    val hop = Animatable(0f)
    val squash = Animatable(0f)
    val shakeA = Animatable(0f)
    private var pokeJob: Job? = null
    private var happyJob: Job? = null
    private var shakeJob: Job? = null

    fun osc(hz: Float, phase: Float = 0f) = sin(2f * PI.toFloat() * (t * hz + phase))
    fun pulse(hz: Float, phase: Float = 0f) = 0.5f + 0.5f * osc(hz, phase)

    fun tick(dt: Float, mood: Mood, level: Float) {
        t += dt
        // The phone rarely hears the PC's voice, and ambient room noise shouldn't freeze the mouth bars:
        // always drive a speech cadence wave whenever speaking.
        val speechWave = (0.34f + 0.44f * pulse(2.9f) * pulse(1.27f, 0.3f) + 0.22f * pulse(6.1f, 0.15f)).coerceIn(0f, 1f)
        val heard = if (mood == Mood.SPEAKING) max(level, speechWave) else level
        lv = max(heard, lv - dt * 2.2f)
        val tx = when (mood) {
            Mood.THINKING -> if (osc(0.22f) > 0) 0.8f else -0.8f
            Mood.WORKING -> osc(0.35f) * 0.6f
            Mood.LISTENING, Mood.OFF -> 0f
            else -> glanceX
        }
        val ty = when (mood) {
            Mood.THINKING -> -0.9f
            Mood.WORKING -> 0.7f
            Mood.LISTENING -> -0.35f
            Mood.OFF -> 0f
            else -> glanceY
        }
        val k = 1f - exp(-dt / 0.06f)        // ~140 ms OutCubic, like the desktop's Behavior on lookX
        lookX += (tx - lookX) * k
        lookY += (ty - lookY) * k
    }

    suspend fun doBlink() {
        blink.animateTo(1f, tween(55, easing = LinearEasing))
        delay(40)
        blink.animateTo(0f, tween(90, easing = LinearEasing))
    }

    fun cheer(scope: kotlinx.coroutines.CoroutineScope, ms: Long = 1300) {
        happyJob?.cancel()
        happyJob = scope.launch { happy = true; delay(ms); happy = false }
    }

    /** MascotBase.qml pokeAnim: squash, spring up, land, settle. */
    fun poke(scope: kotlinx.coroutines.CoroutineScope, happy: Boolean) {
        if (happy) cheer(scope)
        pokeJob?.cancel()
        pokeJob = scope.launch {
            squash.animateTo(0.55f, tween(90, easing = LinearOutSlowInEasing))
            launch { squash.animateTo(-0.35f, tween(170, easing = LinearOutSlowInEasing)) }
            hop.animateTo(2.6f, tween(220, easing = LinearOutSlowInEasing))
            launch { squash.animateTo(0f, tween(160)) }
            hop.animateTo(0f, tween(230, easing = FastOutLinearInEasing))
            squash.animateTo(0.45f, tween(70, easing = LinearOutSlowInEasing))
            squash.animateTo(0f, tween(260, easing = OutBack))
        }
    }

    fun shake(scope: kotlinx.coroutines.CoroutineScope) {
        shakeJob?.cancel()
        shakeJob = scope.launch {
            repeat(3) {
                shakeA.animateTo(0.8f, tween(45, easing = LinearEasing))
                shakeA.animateTo(-0.8f, tween(90, easing = LinearEasing))
                shakeA.animateTo(0f, tween(45, easing = LinearEasing))
            }
        }
    }
}

private fun mix(a: Float, b: Float, w: Float) = a + (b - a) * w

private fun Color.darker(f: Float) = Color(red / f, green / f, blue / f, alpha)
private fun Color.lighter(f: Float) = Color((red * f).coerceAtMost(1f), (green * f).coerceAtMost(1f), (blue * f).coerceAtMost(1f), alpha)
private fun lerpC(a: Color, b: Color, w: Float) = Color(mix(a.red, b.red, w), mix(a.green, b.green, w), mix(a.blue, b.blue, w), mix(a.alpha, b.alpha, w))

// ---- palette (Auren.qml), with the off greys blended in by wOff ----
private val METAL = Color(0xFF4E73B8); private val METAL_OFF = Color(0xFF8A909C)
private val METAL_LIGHT = Color(0xFF7097DA); private val METAL_LIGHT_OFF = Color(0xFFA0A6B0)
private val METAL_DARK = Color(0xFF2F4B82); private val METAL_DARK_OFF = Color(0xFF666B75)
private val EDGE = Color(0xFF1E2F55); private val EDGE_OFF = Color(0xFF50545C)
private val GLASS = Color(0xFF0C1222)
private val GOLD = Color(0xFFF5B83D); private val GOLD_OFF = Color(0xFF9A9488)
private val LED = Color(0xFFFFD15C); private val LED_OFF = Color(0xFF5A5F6A)
private val RED = Color(0xFFFF5D5D)
private val HOLO = Color(0xFF7FDBFF)
private val CORE = Color(0xFFFFF6D6)
private val SPARK = Color(0xFFFFE27A)

/** Draws the whole stage in unit space (1 = one desktop unit); [px] is one screen pixel in units. */
private fun DrawScope.drawAuren(r: Rig, w: Weights, off: Boolean, px: Float) {
    val wBreath = w.breath.value; val wTall = w.tall.value; val wListen = w.listen.value; val wSway = w.sway.value
    val wWork = w.work.value; val wSpeak = w.speak.value; val wAsk = w.ask.value; val wSleep = w.sleep.value
    val wError = w.error.value; val wHappy = w.happy.value; val wBlind = w.blind.value; val wOff = w.off.value
    val lv = r.lv
    val squashA = r.squash.value
    val hopA = r.hop.value
    val happy = r.happy
    val asleep = wSleep > 0.5f

    val metal = lerpC(METAL, METAL_OFF, wOff)
    val metalLight = lerpC(METAL_LIGHT, METAL_LIGHT_OFF, wOff)
    val metalDark = lerpC(METAL_DARK, METAL_DARK_OFF, wOff)
    val edge = lerpC(EDGE, EDGE_OFF, wOff)
    val gold = lerpC(GOLD, GOLD_OFF, wOff)
    val led = if (wError > 0.5f) RED else lerpC(LED, LED_OFF, wOff)
    val tipColor = if (wError > 0.5f) RED else gold

    // ---- the pose (Auren.qml) ----
    val breath = r.pulse(if (asleep) 0.22f else 0.36f)
    val hover = hopA + wSpeak * lv * 0.7f + wTall * 0.4f + (1 - wSleep) * 0.3f * r.osc(0.42f) - wSleep * 1.0f
    val stretchY = 1 + 0.025f * breath * wBreath + 0.05f * wTall + 0.06f * lv * wSpeak - 0.15f * squashA - 0.03f * wSleep
    val stretchX = 1 - 0.02f * wTall - 0.03f * lv * wSpeak + 0.15f * squashA + 0.02f * wSleep
    val lean = wSway * 4 * r.osc(0.45f) + wAsk * 7 + wSpeak * lv * 2.5f * r.osc(0.8f)
    val antennaAngle = wSway * 6 * r.osc(0.9f) + wSpeak * lv * 8 * r.osc(1.7f) + wSleep * 28 - squashA * 12 + wError * 12 * r.osc(6f)
    val flame = (1 - wOff) * (1 - wSleep) * (0.75f + 0.25f * r.pulse(7f))

    fun hand(side: Int): Offset {
        val right = side > 0
        var x = if (right) 14.95f else 1.05f
        var y = 7.4f + 0.28f * r.osc(0.42f, if (right) 0.45f else 0.2f) * (1 - wSleep)
        x = mix(x, if (right) 14.0f else 2.0f, wSleep); y = mix(y, 10.3f, wSleep)
        if (right) { x = mix(x, 13.95f, wListen); y = mix(y, 5.3f, wListen) }
        if (right) { x = mix(x, 10.4f, wSway); y = mix(y, 9.7f + 0.15f * max(0f, r.osc(2f)), wSway) }
        val wx = if (right) 9.8f else 6.2f
        val wy = 10.7f - 0.45f * max(0f, r.osc(5f, if (right) 0.5f else 0f))
        x = mix(x, wx, wWork); y = mix(y, wy, wWork)
        x += side * wSpeak * lv * 0.4f
        y -= wSpeak * lv * 1.6f * r.pulse(1.1f, if (right) 0.5f else 0f)
        if (right) { x = mix(x, 12.4f, wAsk); y = mix(y, 1.9f + 0.2f * r.osc(2.5f), wAsk) }
        x = mix(x, if (right) 15.4f else 0.6f, wError); y = mix(y, 6.2f + 0.8f * r.osc(5f, if (right) 0.5f else 0f), wError)
        x = mix(x, if (right) 15.2f else 0.8f, wHappy); y = mix(y, 4.6f + 0.3f * r.osc(3f, if (right) 0.5f else 0f), wHappy)
        return Offset(x, y)
    }

    fun pill(color: Color, x: Float, y: Float, wd: Float, ht: Float, alpha: Float = 1f) {
        if (alpha <= 0.002f) return
        drawRoundRect(color, Offset(x, y), Size(wd, ht), CornerRadius(min(wd, ht) / 2), alpha = alpha.coerceIn(0f, 1f))
    }

    // shadow on the ground: smaller and fainter the higher he floats
    run {
        val k = max(0.5f, 1 - (hover + 1) * 0.12f)
        val sw = 7f * k
        drawOval(
            Brush.radialGradient(
                listOf(Color.Black.copy(alpha = if (off) 0.25f else 0.55f * k), Color.Transparent),
                center = Offset(8f, 12.5f), radius = sw / 2,
            ),
            topLeft = Offset(8f - sw / 2, 12.1f), size = Size(sw, 0.8f),
        )
    }

    withTransform({
        translate(r.shakeA.value, -hover)
        rotate(lean, Offset(8f, 9.8f))
    }) {
        // thruster glow: a soft wide halo with a bright core
        if (flame > 0.01f) {
            val layers = arrayOf(floatArrayOf(3.6f, 1.1f, 0.22f), floatArrayOf(2.4f, 0.75f, 0.4f), floatArrayOf(1.1f, 0.4f, 0.9f))
            // a little bloom under the flame so it lights the air (phone-only nicety)
            drawCircle(
                Brush.radialGradient(listOf(HOLO.copy(alpha = 0.22f * flame), Color.Transparent), Offset(8f, 10.6f), 2.6f),
                2.6f, Offset(8f, 10.6f),
            )
            for (l in layers) {
                val fw = l[0] * (0.85f + 0.15f * flame)
                val fh = l[1] * (0.7f + 0.3f * flame)
                pill(if (l[2] > 0.8f) Color.White else HOLO, 8f - fw / 2, 10.15f, fw, fh, l[2] * flame)
            }
        }
        pill(edge, 8f - 1.1f, 9.65f, 2.2f, 0.55f)        // the nozzle

        // the head, squashing and stretching
        withTransform({ scale(stretchX, stretchY, Offset(8f, 9.8f)) }) {
            // antenna, wobbling from its base
            withTransform({
                translate(8f, 2.3f)
                rotate(antennaAngle, Offset.Zero)
            }) {
                drawRect(edge, Offset(-0.18f, -2.3f), Size(0.36f, 2.4f))
                val tip = Offset(0f, -2.45f)
                if (wListen > 0.01f) for (i in 0 until 3) {
                    val p = (r.t * 1.1f + i / 3f) % 1f
                    val rad = 1.4f + p * (2.6f + 1.6f * lv)
                    drawCircle(gold, rad, tip, alpha = (wListen * (1 - p) * (0.3f + 0.7f * lv)).coerceIn(0f, 1f), style = Stroke(max(px, 0.22f)))
                }
                val g = if (off) 0f else 0.12f + wListen * (0.3f + 0.6f * lv) + wSpeak * 0.6f * lv +
                    wSway * 0.5f * r.pulse(1.6f) + wWork * 0.3f * r.pulse(3f) + wError * 0.5f
                val gr = (2.4f + 0.8f * lv) / 2
                if (g > 0f) {
                    drawCircle(Brush.radialGradient(listOf(tipColor.copy(alpha = min(0.5f, g * 0.6f)), Color.Transparent), tip, gr * 2.2f), gr * 2.2f, tip)
                    drawCircle(tipColor, gr, tip, alpha = min(0.8f, g))
                }
                drawCircle(tipColor, 0.65f, tip)
                drawCircle(tipColor.darker(1.4f), 0.65f - max(px, 0.12f) / 2, tip, style = Stroke(max(px, 0.12f)))
                drawCircle(CORE, 0.22f, tip + Offset(-0.15f, -0.15f), alpha = 0.55f * (1 - wOff))
                // thinking: two sparks orbiting the tip
                if (wSway > 0.01f) for (i in 0 until 2) {
                    val a = 2 * PI.toFloat() * (r.t * 0.8f + i / 2f)
                    drawCircle(gold, 0.25f, Offset(cos(a) * 1.7f, -2.45f + sin(a) * 0.65f), alpha = (wSway * (0.55f + 0.45f * sin(a))).coerceIn(0f, 1f))
                }
                // error: sparks flickering around the tip
                if (wError > 0.01f) {
                    val sparks = arrayOf(floatArrayOf(-1.4f, -3.4f, -35f), floatArrayOf(1.5f, -3.2f, 40f), floatArrayOf(0.2f, -4.2f, 0f))
                    sparks.forEachIndexed { i, s ->
                        if (r.osc(9f, i * 0.3f) > 0) rotate(s[2], Offset(s[0] + 0.125f, s[1] + 0.4f)) {
                            drawRect(SPARK, Offset(s[0], s[1]), Size(0.25f, 0.8f), alpha = wError)
                        }
                    }
                }
            }

            // ear pods (gold), brighter while listening
            for (ex in floatArrayOf(2.35f, 12.85f)) {
                val c = if (wListen > 0.01f) gold.lighter(1 + 0.25f * lv * wListen) else gold
                val bw = max(px, 0.12f)
                drawRoundRect(c, Offset(ex, 4.5f), Size(0.8f, 2.8f), CornerRadius(0.4f))
                drawRoundRect(gold.darker(1.5f), Offset(ex + bw / 2, 4.5f + bw / 2), Size(0.8f - bw, 2.8f - bw), CornerRadius(0.4f), style = Stroke(bw))
            }

            // head
            run {
                val bw = max(px, 0.2f)
                drawRoundRect(
                    Brush.verticalGradient(listOf(metalLight, metal, metalDark), 2.2f, 9.8f),
                    Offset(3f, 2.2f), Size(10f, 7.6f), CornerRadius(2.4f),
                )
                drawRoundRect(edge, Offset(3f + bw / 2, 2.2f + bw / 2), Size(10f - bw, 7.6f - bw), CornerRadius(2.4f - bw / 2), style = Stroke(bw))
                pill(Color.White, 4.4f, 2.75f, 5.2f, 0.45f, 0.28f)       // a highlight along the top
            }

            // visor
            run {
                val bw = max(px, 0.18f)
                drawRoundRect(GLASS, Offset(4f, 3.6f), Size(8f, 4.8f), CornerRadius(1.9f))
                if (wError > 0.001f) drawRoundRect(Color(0xFFFF3B3B), Offset(4f, 3.6f), Size(8f, 4.8f), CornerRadius(1.9f), alpha = 0.22f * wError)
                drawRoundRect(edge, Offset(4f + bw / 2, 3.6f + bw / 2), Size(8f - bw, 4.8f - bw), CornerRadius(1.9f - bw / 2), style = Stroke(bw))
                pill(Color.White, 4.6f, 4.05f, 1.7f, 0.32f, 0.16f)         // glass reflection
            }

            // eyes
            val shape = when {
                wOff > 0.5f -> Eye.CLOSED
                wError > 0.5f -> Eye.X
                happy -> Eye.HAPPY
                asleep -> Eye.CLOSED
                wListen > 0.5f -> Eye.WIDE
                wWork > 0.5f -> Eye.FOCUSED
                else -> Eye.NORMAL
            }
            if (wBlind < 0.99f) {
                val a = 1 - wBlind
                drawEye(Offset(6.45f, 5.75f), shape, led, r.blink.value, r.lookX, r.lookY, a)
                drawEye(Offset(9.55f, 5.75f), shape, led, r.blink.value, r.lookX, r.lookY, a)
            }

            // the LED mouth: a dim line, a smile when happy, an equalizer while speaking
            if (wSpeak < 0.05f && !happy) {
                pill(led, 8f - 0.65f, 7.45f - 0.11f, 1.3f, 0.22f, if (off) 0.3f else 0.5f)
            } else if (happy && wSpeak < 0.05f) {
                val p = Path().apply { moveTo(7.15f, 7.25f); quadraticTo(8f, 8.2f, 8.85f, 7.25f) }
                drawPath(p, led, style = Stroke(0.26f, cap = StrokeCap.Round))
            } else {
                val amp = ((lv * wSpeak - 0.15f) / 0.6f).coerceIn(0f, 1f)
                val x0 = 8f - (5 * 0.32f + 4 * 0.2f) / 2
                for (i in 0 until 5) {
                    val shapeK = if (i == 2) 1.0f else if (i % 2 == 1) 0.8f else 0.6f
                    val hh = min(1.45f, 0.2f + 1.25f * amp * shapeK * (0.35f + 0.65f * r.pulse(2.3f + i * 0.7f, i * 0.21f)))
                    pill(led, x0 + i * 0.52f, 7.45f - hh / 2, 0.32f, hh, wSpeak)
                }
            }

            // blindfold: a dark band tied across the visor (desktop Auren hides entirely in Blindfold mode)
            if (wBlind > 0.01f) drawBlindfold(wBlind, px)
        }

        // working: a hologram keyboard under the hands
        if (wWork > 0.01f) {
            val bw = max(px, 0.12f)
            drawRoundRect(
                Brush.radialGradient(listOf(HOLO.copy(alpha = 0.25f * wWork), Color.Transparent), Offset(8f, 11.5f), 4.6f),
                Offset(3.0f, 10.2f), Size(10f, 2.6f), CornerRadius(1.3f),
            )
            drawRoundRect(Color(0.5f, 0.86f, 1f, 0.22f * wWork), Offset(4.6f, 11f), Size(6.8f, 1f), CornerRadius(0.3f))
            drawRoundRect(Color(0.5f, 0.86f, 1f, 0.75f * wWork), Offset(4.6f + bw / 2, 11f + bw / 2), Size(6.8f - bw, 1f - bw), CornerRadius(0.3f), style = Stroke(bw))
            val kx0 = 8f - (7 * 0.55f + 6 * 0.35f) / 2
            for (i in 0 until 7) {
                pill(HOLO, kx0 + i * 0.9f, 11.5f - 0.15f, 0.55f, 0.3f, wWork * (0.45f + 0.55f * max(0f, r.osc(5f, i * 0.37f))))
            }
        }

        // floating hands, in front of the head
        for (side in intArrayOf(-1, 1)) {
            val p = hand(side)
            val bw = max(px, 0.18f)
            val tl = Offset(p.x - 1f, p.y - 0.9f)
            drawRoundRect(Brush.verticalGradient(listOf(metalLight, metal), tl.y, tl.y + 1.8f), tl, Size(2f, 1.8f), CornerRadius(0.9f))
            drawRoundRect(edge, tl + Offset(bw / 2, bw / 2), Size(2f - bw, 1.8f - bw), CornerRadius(0.9f - bw / 2), style = Stroke(bw))
            pill(gold, tl.x + 0.5f, tl.y + 1.8f - 0.28f - 0.25f, 1f, 0.28f, 0.9f)   // a gold band at the wrist
        }
    }

    // waiting for a yes or no: a tilted question mark
    if (wAsk > 0.01f) {
        val c = Offset(14.9f, -2.3f + r.osc(0.7f) * 0.35f - hover)
        rotate(12f, c) {
            val q = Path().apply {
                moveTo(c.x - 0.85f, c.y - 0.75f)
                cubicTo(c.x - 0.85f, c.y - 1.85f, c.x + 0.95f, c.y - 1.85f, c.x + 0.9f, c.y - 0.8f)
                cubicTo(c.x + 0.85f, c.y - 0.1f, c.x, c.y - 0.05f, c.x, c.y + 0.55f)
            }
            drawPath(q, GOLD, alpha = wAsk.coerceIn(0f, 1f), style = Stroke(0.55f, cap = StrokeCap.Round, join = StrokeJoin.Round))
            drawCircle(GOLD, 0.33f, Offset(c.x, c.y + 1.35f), alpha = wAsk.coerceIn(0f, 1f))
        }
    }

    // asleep: two z's drifting up and to the right (Zzz.qml: 2.6 s each, the second 1.4 s later)
    if (wSleep > 0.5f) for (i in 0 until 2) {
        val cyc = (r.t * 1000f) % 5200f
        val p = ((cyc - i * 1400f) / 2600f).let { if (it < 0f || it > 1f) -1f else it }
        if (p < 0f) continue
        val s = if (i == 1) 2.6f else 2f
        val x = 12.6f + p * 2.5f + 0.05f * s
        val y = 1.4f - p * 4f + 0.45f * s
        val zw = 0.5f * s
        val z = Path().apply { moveTo(x, y); lineTo(x + zw, y); lineTo(x, y + zw); lineTo(x + zw, y + zw) }
        drawPath(z, gold, alpha = (sin(PI.toFloat() * p) * wSleep).coerceIn(0f, 1f),
            style = Stroke(0.13f * s, cap = StrokeCap.Round, join = StrokeJoin.Round))
    }
}

private enum class Eye { NORMAL, WIDE, FOCUSED, SLEEPY, CLOSED, HAPPY, X }

/** AurenEye.qml: a glowing LED pill with a halo and a hot core, or ^ (happy), or x (dizzy). */
private fun DrawScope.drawEye(c: Offset, shape: Eye, led: Color, blink: Float, lookX: Float, lookY: Float, alpha: Float) {
    when (shape) {
        Eye.HAPPY -> {
            val p = Path().apply { moveTo(c.x - 0.75f, c.y + 0.35f); lineTo(c.x, c.y - 0.45f); lineTo(c.x + 0.75f, c.y + 0.35f) }
            drawPath(p, led, alpha = alpha, style = Stroke(0.38f, cap = StrokeCap.Round, join = StrokeJoin.Round))
        }
        Eye.X -> for (deg in floatArrayOf(45f, -45f)) rotate(deg, c) {
            drawRoundRect(led, Offset(c.x - 0.75f, c.y - 0.18f), Size(1.5f, 0.36f), CornerRadius(0.18f), alpha = alpha)
        }
        else -> {
            val w = when (shape) { Eye.WIDE -> 1.35f; Eye.FOCUSED -> 1.55f; Eye.SLEEPY -> 1.4f; Eye.CLOSED -> 1.5f; else -> 1.1f }
            val h0 = when (shape) { Eye.WIDE -> 2.1f; Eye.FOCUSED -> 0.7f; Eye.SLEEPY -> 0.55f; Eye.CLOSED -> 0.22f; else -> 1.75f }
            val h = max(0.2f, h0 * (1 - blink * 0.85f))
            val dx = lookX * 0.7f
            val dy = lookY * 0.45f + if (shape == Eye.SLEEPY || shape == Eye.CLOSED) 0.45f else 0f
            val bright = if (shape == Eye.CLOSED) 0.45f else 1f
            val cc = c + Offset(dx, dy)
            val hw = w + 0.9f; val hh = h + 0.9f
            drawRoundRect(led, Offset(cc.x - hw / 2, cc.y - hh / 2), Size(hw, hh), CornerRadius(min(hw, hh) / 2), alpha = 0.25f * bright * alpha)
            drawRoundRect(led, Offset(cc.x - w / 2, cc.y - h / 2), Size(w, h), CornerRadius(min(w, h) / 2), alpha = bright * alpha)
            val cw = w * 0.45f; val ch = h * 0.55f
            drawRoundRect(CORE, Offset(cc.x - cw / 2, cc.y - ch / 2), Size(cw, ch), CornerRadius(min(cw, ch) / 2), alpha = 0.75f * bright * alpha)
        }
    }
}

private fun DrawScope.drawBlindfold(a: Float, px: Float) {
    val band = Path().apply {
        moveTo(3.1f, 4.75f); lineTo(12.9f, 4.35f); lineTo(12.9f, 6.75f); lineTo(3.1f, 7.05f); close()
    }
    drawPath(band, Brush.verticalGradient(listOf(Color(0xFF2A3350), Color(0xFF151B2E)), 4.35f, 7.05f), alpha = a)
    drawPath(band, Color(0xFF0A0F1C), alpha = a, style = Stroke(max(px, 0.14f)))
    // stitching and the knot with two tails at his right side
    val stitch = Path().apply { moveTo(3.6f, 5.85f); lineTo(12.4f, 5.5f) }
    drawPath(stitch, HOLO, alpha = 0.55f * a, style = Stroke(0.12f, cap = StrokeCap.Round,
        pathEffect = androidx.compose.ui.graphics.PathEffect.dashPathEffect(floatArrayOf(0.35f, 0.35f))))
    drawCircle(Color(0xFF2A3350), 0.55f, Offset(13.1f, 5.6f), alpha = a)
    val tail1 = Path().apply { moveTo(13.3f, 5.5f); quadraticTo(14.4f, 5.1f, 15.0f, 5.8f); lineTo(14.6f, 6.1f); quadraticTo(14.1f, 5.7f, 13.3f, 5.9f); close() }
    val tail2 = Path().apply { moveTo(13.3f, 5.8f); quadraticTo(14.0f, 6.6f, 14.5f, 7.4f); lineTo(14.1f, 7.6f); quadraticTo(13.6f, 6.9f, 13.2f, 6.2f); close() }
    drawPath(tail1, Color(0xFF232B45), alpha = a)
    drawPath(tail2, Color(0xFF1C2339), alpha = a)
}
