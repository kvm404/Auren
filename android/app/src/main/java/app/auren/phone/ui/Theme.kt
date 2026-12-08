package app.auren.phone.ui

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.LocalTextSelectionColors
import androidx.compose.foundation.text.selection.TextSelectionColors
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Shapes
import androidx.compose.material3.SwitchColors
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.drawOutline
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/**
 * Auren's colours come from the mascot: a cobalt hover-bot with dark visor glass and gold LED eyes;
 * holo cyan while listening, green for healthy/ready, red when something broke.
 *
 * Surfaces are tonal, not outlined: the night sky is the canvas, panels are lit slate glass a step or two
 * brighter, and only a translucent top rim (light from above) separates them. Coloured edges are reserved for
 * what needs attention: a selected option, an approval, an error.
 */
object Au {
    val Night = Color(0xFF0A1120)          // Auren's deep cobalt-navy matte canvas
    val Abyss = Color(0xFF070C18)          // recessed code blocks & scrims
    val Glass = Color(0xFF111A2D)          // flat top bars, time chips, nav surfaces
    val Raised = Color(0xFF19253D)         // incoming bubbles, composer pill, cards
    val Overlay = Color(0xFF22304D)        // dropdowns, dialogs, floating pills
    val Interactive = Color(0xFF2B3B5E)    // interactive chips, tonal controls (Live button)
    val BubbleYou = Color(0xFF234A8C)      // outgoing Auren cobalt bubble (never green or yellow)
    val Accent = Color(0xFF3F6FD1)         // primary calm Auren cobalt CTA (mic / send / switches)
    val AccentPress = Color(0xFF335DB3)    // pressed primary CTA
    val Edge = Color(0x14FFFFFF)           // subtle divider
    val EdgeBright = Color(0x26FFFFFF)     // selected outline
    val Specular = Color(0x0DFFFFFF)       // subtle border only when explicit
    val Cobalt = Color(0xFF4E73B8)
    val CobaltLight = Color(0xFF7FA3E6)
    val CobaltDark = Color(0xFF2F4B82)
    val TimeYou = Color(0xFFBDD0ED)        // timestamp on outgoing cobalt bubble
    val TimeThem = Color(0xFF8E9DB8)       // timestamp on incoming raised bubble
    val Gold = Color(0xFFF5B83D)           // mascot eyes & semantic awaiting/warning only
    val GoldDeep = Color(0xFFC88B24)
    val Led = Color(0xFFFFD15C)
    val Core = Color(0xFFFFF6D6)
    val Holo = Color(0xFF7FDBFF)
    val Green = Color(0xFF4ADE80)          // tiny connected indicator dot only
    val Red = Color(0xFFFF5D5D)
    val Ink = Color(0xFF161310)
    val Text = Color(0xFFEAEFF8)
    val Dim = Color(0xFFA6B4CC)
    val Muted = Color(0xFF8394B0)
    val Faint = Color(0xFF4E5C75)
}

object AuMotion {
    const val FAST = 120
    const val MEDIUM = 220
    const val SLOW = 340
    val Ease = CubicBezierEasing(0.2f, 0f, 0f, 1f)
}

val Mono = FontFamily.Monospace

private val AurenTypography = Typography(
    displaySmall = TextStyle(fontSize = 30.sp, lineHeight = 36.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.6).sp, color = Au.Text),
    headlineMedium = TextStyle(fontSize = 24.sp, lineHeight = 30.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.3).sp, color = Au.Text),
    titleLarge = TextStyle(fontSize = 20.sp, lineHeight = 26.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.2).sp, color = Au.Text),
    titleMedium = TextStyle(fontSize = 16.sp, lineHeight = 22.sp, fontWeight = FontWeight.Medium, color = Au.Text),
    bodyLarge = TextStyle(fontSize = 15.sp, lineHeight = 23.sp, color = Au.Text),
    bodyMedium = TextStyle(fontSize = 14.sp, lineHeight = 20.sp, color = Au.Dim),
    bodySmall = TextStyle(fontSize = 12.sp, lineHeight = 17.sp, color = Au.Muted),
    labelMedium = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Bold, fontSize = 11.sp, letterSpacing = 1.4.sp, color = Au.Dim),
)

private val AurenShapes = Shapes(
    extraSmall = RoundedCornerShape(10.dp),
    small = RoundedCornerShape(14.dp),
    medium = RoundedCornerShape(20.dp),
    large = RoundedCornerShape(26.dp),
    extraLarge = RoundedCornerShape(32.dp),
)

@Composable
fun AurenTheme(content: @Composable () -> Unit) {
    val scheme = darkColorScheme(
        primary = Au.Accent, onPrimary = Color.White,
        primaryContainer = Au.BubbleYou, onPrimaryContainer = Au.Text,
        secondary = Au.CobaltLight, onSecondary = Au.Night,
        tertiary = Au.Holo,
        background = Au.Night, onBackground = Au.Text,
        surface = Au.Glass, onSurface = Au.Text,
        surfaceVariant = Au.Raised, onSurfaceVariant = Au.Dim,
        surfaceContainerLowest = Au.Night, surfaceContainerLow = Au.Glass,
        surfaceContainer = Au.Glass, surfaceContainerHigh = Au.Raised, surfaceContainerHighest = Au.Overlay,
        outline = Au.EdgeBright, outlineVariant = Au.Edge,
        error = Au.Red, onError = Au.Night,
    )
    val selection = TextSelectionColors(
        handleColor = Au.Accent,
        backgroundColor = Au.Accent.copy(alpha = 0.35f),
    )
    CompositionLocalProvider(LocalTextSelectionColors provides selection) {
        MaterialTheme(colorScheme = scheme, typography = AurenTypography, shapes = AurenShapes, content = content)
    }
}

/**
 * The night sky behind every screen: a deep slate-navy gradient, a cobalt nebula from the top, a mood-tinted
 * aurora (holo while listening, gold while busy, red on errors, almost nothing offline), a low warm horizon and
 * a little static star dust. Static apart from slow colour crossfades, so it costs nothing per frame.
 */
@Composable
fun AuBackground(mood: Mood, modifier: Modifier = Modifier) {
    Box(modifier.fillMaxSize().background(Au.Night))
}

/** Calm matte surface: flat tonal fill, optional quiet hairline only when [accent] is explicitly requested. */
fun Modifier.auSurface(
    shape: Shape,
    tone: Color = Au.Glass,
    accent: Color = Color.Unspecified,
    accentBottom: Color = Color.Unspecified,
): Modifier = this
    .clip(shape)
    .background(tone, shape)
    .then(
        if (accent.isSpecified()) {
            Modifier.drawBehind {
                val outline = shape.createOutline(size, layoutDirection, this)
                drawOutline(outline, accent.copy(alpha = 0.7f), style = Stroke(1.dp.toPx()))
            }
        } else Modifier,
    )

private fun Color.isSpecified() = this != Color.Unspecified
private fun lerp(a: Color, b: Color, t: Float) =
    Color(a.red + (b.red - a.red) * t, a.green + (b.green - a.green) * t, a.blue + (b.blue - a.blue) * t, a.alpha)

/** Tracked uppercase label with safe ellipsis clipping so large font scales never chop words mid-letter. */
@Composable
fun Caps(
    text: String,
    color: Color = Au.Dim,
    modifier: Modifier = Modifier,
    size: Int = 11,
    maxLines: Int = 1,
) {
    Text(
        text.uppercase(),
        modifier = modifier,
        color = color,
        style = TextStyle(
            fontFamily = Mono,
            fontWeight = FontWeight.Bold,
            fontSize = size.sp,
            letterSpacing = (size * 0.14).sp,
        ),
        maxLines = maxLines,
        overflow = TextOverflow.Ellipsis,
    )
}

@Composable
fun Section(text: String, modifier: Modifier = Modifier, trailing: (@Composable () -> Unit)? = null) {
    Row(
        modifier.fillMaxWidth().padding(top = 18.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Caps(text, Au.Muted, Modifier.weight(1f), size = 10)
        trailing?.invoke()
    }
}

/**
 * A tonal glass panel. With the default rim it is lit from above only; pass a coloured [borderTop] (gold for an
 * approval, red for a broken link) to light the whole edge.
 */
@Composable
fun GlassCard(
    modifier: Modifier = Modifier,
    background: Color = Au.Glass,
    borderTop: Color = Color.Unspecified,
    borderBottom: Color = Color.Unspecified,
    shape: Shape = RoundedCornerShape(20.dp),
    padding: PaddingValues = PaddingValues(16.dp),
    content: @Composable ColumnScope.() -> Unit,
) {
    val accent = if (borderTop == Au.EdgeBright || borderTop == Au.Edge) Color.Unspecified else borderTop
    Column(
        modifier
            .fillMaxWidth()
            .auSurface(shape, background, accent, if (accent.isSpecified()) borderBottom else Color.Unspecified)
            .padding(padding),
        content = content,
    )
}

/** A softly tinted circular well holding an icon: how cards and rows show what they are. */
@Composable
fun IconWell(
    icon: ImageVector,
    tint: Color,
    modifier: Modifier = Modifier,
    size: Dp = 36.dp,
    enabled: Boolean = true,
) {
    val c = if (enabled) tint else Au.Faint
    Box(
        modifier
            .size(size)
            .clip(RoundedCornerShape(size * 0.34f))
            .background(c.copy(alpha = 0.14f)),
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, null, tint = c, modifier = Modifier.size(size * 0.52f))
    }
}

/** Crisp solid status dot (no glowy halo). */
@Composable
fun GlowDot(color: Color, modifier: Modifier = Modifier, size: Dp = 8.dp) {
    Canvas(modifier.size(size)) {
        drawCircle(color, this.size.minDimension * 0.38f)
    }
}

@Composable
fun StatusPill(
    label: String,
    dotColor: Color,
    modifier: Modifier = Modifier,
    textColor: Color = Au.Text,
    fill: Color = Color.Unspecified,
    border: Color = Color.Unspecified,
) {
    val bg = if (fill.isSpecified() && fill != Au.Glass) fill else Au.Interactive.copy(alpha = 0.72f)
    Row(
        modifier
            .clip(RoundedCornerShape(50))
            .background(bg)
            .padding(start = 8.dp, end = 10.dp, top = 4.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        GlowDot(dotColor, size = 10.dp)
        Spacer(Modifier.width(5.dp))
        Caps(label, textColor, size = 10, maxLines = 1)
    }
}

@Composable
fun CobaltButton(
    label: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    minHeight: Dp = 44.dp,
    onClick: () -> Unit,
) {
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.defaultMinSize(minHeight = minHeight),
        shape = RoundedCornerShape(50),
        colors = ButtonDefaults.buttonColors(
            containerColor = Au.Accent,
            contentColor = Color.White,
            disabledContainerColor = Au.Interactive,
            disabledContentColor = Au.Faint,
        ),
        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 10.dp),
    ) {
        Text(label, color = if (enabled) Color.White else Au.Faint, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Calm solid primary button (no plastic gradient or specular glare). */
@Composable
fun GoldButton(
    label: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    minHeight: Dp = 44.dp,
    onClick: () -> Unit,
) {
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.defaultMinSize(minHeight = minHeight),
        shape = RoundedCornerShape(50),
        colors = ButtonDefaults.buttonColors(
            containerColor = Au.Gold,
            contentColor = Au.Ink,
            disabledContainerColor = Au.Interactive,
            disabledContentColor = Au.Faint,
        ),
        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 10.dp),
    ) {
        Text(label, color = if (enabled) Au.Ink else Au.Faint, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
fun QuietButton(
    label: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    tint: Color = Au.Text,
    borderColor: Color = Au.EdgeBright,
    minHeight: Dp = 44.dp,
    onClick: () -> Unit,
) {
    Button(
        onClick = onClick,
        modifier = modifier.defaultMinSize(minHeight = minHeight),
        enabled = enabled,
        shape = RoundedCornerShape(50),
        colors = ButtonDefaults.buttonColors(
            containerColor = if (borderColor == Au.EdgeBright) Au.Interactive else borderColor.copy(alpha = 0.14f),
            contentColor = tint,
            disabledContainerColor = Au.Glass,
            disabledContentColor = Au.Faint,
        ),
        contentPadding = PaddingValues(horizontal = 18.dp, vertical = 10.dp),
    ) {
        Text(label, color = if (enabled) tint else Au.Faint, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
fun auSwitchColors(): SwitchColors = SwitchDefaults.colors(
    checkedThumbColor = Color.White,
    checkedTrackColor = Au.Accent,
    checkedBorderColor = Color.Transparent,
    uncheckedThumbColor = Au.Dim,
    uncheckedTrackColor = Au.Interactive,
    uncheckedBorderColor = Color.Transparent,
    disabledCheckedTrackColor = Au.Accent.copy(alpha = 0.3f),
    disabledUncheckedTrackColor = Au.Glass,
)

/** A full-bleed sky for screens that need one outside the main scaffold (share sheet). */
@Composable
fun AuSky(mood: Mood = Mood.IDLE, content: @Composable () -> Unit) {
    Box(Modifier.fillMaxSize()) {
        AuBackground(mood)
        content()
    }
}
