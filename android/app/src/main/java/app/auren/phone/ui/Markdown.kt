package app.auren.phone.ui

import android.content.ClipData
import android.content.ClipboardManager
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.node.Ref
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.ResolvedTextDirection
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.auren.phone.Remote
import kotlin.math.roundToInt

/** Places [meta] (timestamp) inline at bottom-right if it fits beside the final text line, else cleanly below. */
@Composable
internal fun BubbleText(
    text: AnnotatedString,
    meta: @Composable () -> Unit,
    style: TextStyle,
    modifier: Modifier = Modifier,
) {
    val tl = remember { Ref<TextLayoutResult>() }
    Layout(
        content = {
            Text(text, style = style, onTextLayout = { tl.value = it })
            meta()
        },
        modifier = modifier,
    ) { measurables, constraints ->
        val textPlaceable = measurables[0].measure(constraints)
        val metaPlaceable = measurables[1].measure(Constraints())
        val layout = tl.value
        val lastLine = ((layout?.lineCount ?: 1) - 1).coerceAtLeast(0)
        val isRtl = layout != null && layout.lineCount > 0 &&
            layout.getParagraphDirection(lastLine) == ResolvedTextDirection.Rtl
        val gapPx = 8.dp.roundToPx()
        val extraBottom = 2.dp.roundToPx()
        if (isRtl) {
            val lineLeft = layout.getLineLeft(lastLine).coerceAtLeast(0f)
            val neededOnLeft = (gapPx + metaPlaceable.width - lineLeft).coerceAtLeast(0f).roundToInt()
            val inline = textPlaceable.width + neededOnLeft <= constraints.maxWidth
            val w = if (inline) textPlaceable.width + neededOnLeft else maxOf(textPlaceable.width, metaPlaceable.width)
            val h = if (inline) maxOf(textPlaceable.height, metaPlaceable.height) else textPlaceable.height + extraBottom + metaPlaceable.height
            layout(w, h) {
                textPlaceable.place(w - textPlaceable.width, 0)
                val metaY = if (inline) (h - metaPlaceable.height).coerceAtLeast(0) else textPlaceable.height + extraBottom
                metaPlaceable.place(0, metaY)
            }
        } else {
            val lineRight = if (layout != null && layout.lineCount > 0) {
                layout.getLineRight(lastLine).coerceAtLeast(0f)
            } else {
                textPlaceable.width.toFloat()
            }
            val inlineRight = (lineRight + gapPx + metaPlaceable.width).roundToInt()
            val inline = inlineRight <= constraints.maxWidth
            val w = if (inline) maxOf(textPlaceable.width, inlineRight) else maxOf(textPlaceable.width, metaPlaceable.width)
            val h = if (inline) maxOf(textPlaceable.height, metaPlaceable.height) else textPlaceable.height + extraBottom + metaPlaceable.height
            layout(w, h) {
                textPlaceable.place(0, 0)
                val metaY = if (inline) (h - metaPlaceable.height).coerceAtLeast(0) else textPlaceable.height + extraBottom
                metaPlaceable.place(w - metaPlaceable.width, metaY)
            }
        }
    }
}

private sealed interface Block {
    data class Paragraph(val text: String) : Block
    data class Code(val lang: String, val code: String) : Block
    data class Bullet(val marker: String, val text: String) : Block
}

/** Lightweight, safe Markdown renderer for Auren replies: bold, italic, inline code, fenced code blocks, bullets, and links. */
@Composable
fun RichText(
    text: String,
    modifier: Modifier = Modifier,
    color: Color = Au.Text,
    trailingMeta: (@Composable () -> Unit)? = null,
) {
    val blocks = remember(text) { parseBlocks(text) }
    val paraStyle = remember(color) { TextStyle(color = color, fontSize = 15.sp, lineHeight = 21.sp) }
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        blocks.forEachIndexed { idx, block ->
            val isLast = idx == blocks.lastIndex
            when (block) {
                is Block.Code -> CodeCard(block.lang, block.code)
                is Block.Bullet -> Row(Modifier.fillMaxWidth()) {
                    Text(
                        block.marker,
                        color = Au.Muted,
                        fontSize = 15.sp,
                        lineHeight = 21.sp,
                        modifier = Modifier.padding(end = 8.dp),
                    )
                    Text(
                        remember(block.text, color) { inlineAnnotated(block.text, color) },
                        fontSize = 15.sp,
                        lineHeight = 21.sp,
                        modifier = Modifier.weight(1f),
                    )
                }
                is Block.Paragraph -> {
                    val annotated = remember(block.text, color) { inlineAnnotated(block.text, color) }
                    if (isLast && trailingMeta != null) {
                        BubbleText(annotated, trailingMeta, paraStyle)
                    } else {
                        Text(annotated, style = paraStyle)
                    }
                }
            }
        }
        if (trailingMeta != null && blocks.lastOrNull() !is Block.Paragraph) {
            Box(Modifier.align(Alignment.End)) {
                trailingMeta()
            }
        }
    }
}

@Composable
private fun CodeCard(lang: String, code: String) {
    val ctx = LocalContext.current
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(Au.Abyss),
    ) {
        Row(
            Modifier
                .fillMaxWidth()
                .background(Au.Interactive.copy(alpha = 0.5f))
                .padding(start = 12.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(Modifier.weight(1f)) {
                Caps(
                    lang.ifBlank { "code" },
                    Au.Dim,
                    size = 9,
                )
            }
            IconButton(
                onClick = {
                    ctx.getSystemService(ClipboardManager::class.java)
                        ?.setPrimaryClip(ClipData.newPlainText("Auren code", code))
                    Remote.say("Copied code")
                },
                modifier = Modifier.size(32.dp),
            ) {
                Icon(AuIcons.Copy, "Copy code", tint = Au.Dim, modifier = Modifier.size(15.dp))
            }
        }
        Text(
            code,
            color = Au.Text,
            fontFamily = FontFamily.Monospace,
            fontSize = 12.5.sp,
            lineHeight = 18.sp,
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState())
                .padding(12.dp),
        )
    }
}

private fun parseBlocks(raw: String): List<Block> {
    val lines = raw.replace("\r\n", "\n").split('\n')
    val out = ArrayList<Block>()
    val para = StringBuilder()
    var i = 0

    fun flushPara() {
        val t = para.toString().trimEnd()
        if (t.isNotEmpty()) out.add(Block.Paragraph(t))
        para.clear()
    }

    while (i < lines.size) {
        val line = lines[i]
        val trimmed = line.trimStart()
        if (trimmed.startsWith("```")) {
            flushPara()
            val lang = trimmed.removePrefix("```").trim()
            val code = StringBuilder()
            i++
            while (i < lines.size && !lines[i].trimStart().startsWith("```")) {
                if (code.isNotEmpty()) code.append('\n')
                code.append(lines[i])
                i++
            }
            out.add(Block.Code(lang, code.toString()))
            i++
            continue
        }
        val bullet = Regex("""^\s*([-*•]|\d+\.)\s+(.+)$""").matchEntire(line)
        if (bullet != null) {
            flushPara()
            val marker = bullet.groupValues[1].let { if (it in setOf("-", "*", "•")) "•" else it }
            out.add(Block.Bullet(marker, bullet.groupValues[2]))
            i++
            continue
        }
        if (line.isBlank()) {
            flushPara()
        } else {
            if (para.isNotEmpty()) para.append('\n')
            para.append(line)
        }
        i++
    }
    flushPara()
    return if (out.isEmpty()) listOf(Block.Paragraph(raw)) else out
}

private val INLINE_TOKEN = Regex(
    """(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[([^\]\n]+)\]\((https?://[^)\s]+)\)|https?://[^\s<>()]+)"""
)

private fun inlineAnnotated(text: String, baseColor: Color): AnnotatedString = buildAnnotatedString {
    withStyle(SpanStyle(color = baseColor)) {
        var cursor = 0
        for (m in INLINE_TOKEN.findAll(text)) {
            if (m.range.first > cursor) append(text.substring(cursor, m.range.first))
            val tok = m.value
            when {
                tok.startsWith("`") && tok.endsWith("`") && tok.length >= 2 -> {
                    withStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = Au.Raised, color = Au.Core)) {
                        append(" ${tok.substring(1, tok.length - 1)} ")
                    }
                }
                tok.startsWith("**") && tok.endsWith("**") && tok.length >= 4 -> {
                    withStyle(SpanStyle(fontWeight = FontWeight.SemiBold, color = Au.Text)) {
                        append(tok.substring(2, tok.length - 2))
                    }
                }
                tok.startsWith("*") && tok.endsWith("*") && tok.length >= 2 -> {
                    withStyle(SpanStyle(fontStyle = FontStyle.Italic)) {
                        append(tok.substring(1, tok.length - 1))
                    }
                }
                tok.startsWith("[") -> {
                    val label = m.groupValues[2]
                    val url = m.groupValues[3]
                    pushLink(
                        LinkAnnotation.Url(
                            url,
                            TextLinkStyles(SpanStyle(color = Au.Holo, textDecoration = TextDecoration.Underline)),
                        )
                    )
                    append(label)
                    pop()
                }
                else -> {
                    val url = tok.trimEnd('.', ',', ';', '!', '?')
                    val trail = tok.substring(url.length)
                    pushLink(
                        LinkAnnotation.Url(
                            url,
                            TextLinkStyles(SpanStyle(color = Au.Holo, textDecoration = TextDecoration.Underline)),
                        )
                    )
                    append(url)
                    pop()
                    if (trail.isNotEmpty()) append(trail)
                }
            }
            cursor = m.range.last + 1
        }
        if (cursor < text.length) append(text.substring(cursor))
    }
}
