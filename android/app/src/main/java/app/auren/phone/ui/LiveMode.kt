package app.auren.phone.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.isShiftPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.AurenState
import app.auren.phone.Line
import app.auren.phone.LinkKind
import app.auren.phone.Remote
import app.auren.phone.ScreenStream
import app.auren.phone.Who
import kotlinx.coroutines.delay

internal enum class CaptionKind { LISTENING, THINKING, SPEAKING, AWAITING, ERROR }

/** What the caption bubble says. [heard] is the user's words while Auren works on them. */
internal data class Caption(val kind: CaptionKind, val text: String, val heard: String = "")

/** The caption for [st]: [step] is the newest live step's label, [held] the last words spoken, kept a moment. */
internal fun captionOf(st: AurenState, step: String?, held: String): Caption? = when {
    st.awaiting && st.question.isNotBlank() -> Caption(CaptionKind.AWAITING, st.question)
    st.state == "listening" -> Caption(CaptionKind.LISTENING, st.detail.ifBlank { "Listening…" })
    st.state == "thinking" || st.state == "working" ->
        Caption(CaptionKind.THINKING, step?.takeIf { it.isNotBlank() } ?: st.tool.ifBlank { "Thinking…" }, st.transcript)
    st.state == "speaking" -> Caption(CaptionKind.SPEAKING, st.detail.ifBlank { held })
        .takeIf { it.text.isNotBlank() }
    st.state == "error" -> Caption(CaptionKind.ERROR, "Oops: " + st.detail.ifBlank { "something went wrong" })
    held.isNotBlank() -> Caption(CaptionKind.SPEAKING, held)
    else -> null
}

/**
 * Live mode: a quiet, hands-free conversation with Auren. Matte black, the mascot in the middle and its words
 * above it. It starts listening on entry; the dock pauses or resumes listening, types a message instead, or
 * ends the conversation. "Screen" puts the PC's screen, live, above a compact mascot.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LiveModeScreen(
    onClose: () -> Unit,
    onWatchScreen: () -> Unit,
    onOpenControls: () -> Unit,
    askMic: (() -> Unit) -> Unit,
) {
    val link by Remote.link.collectAsStateWithLifecycle()
    val st by Remote.state.collectAsStateWithLifecycle()
    val lines by Remote.lines.collectAsStateWithLifecycle()
    val liveSteps by Remote.liveSteps.collectAsStateWithLifecycle()
    val caps by Remote.caps.collectAsStateWithLifecycle()
    val talk by Remote.talk.collectAsStateWithLifecycle()
    val level by Remote.level.collectAsStateWithLifecycle()
    val speaking by Remote.speaker.speaking.collectAsStateWithLifecycle()
    val conversation by Remote.conversation.collectAsStateWithLifecycle()
    val screen by ScreenStream.status.collectAsStateWithLifecycle()
    val connected = link.kind == LinkKind.CONNECTED
    val canWatch = "screen" in caps
    var watch by rememberSaveable { mutableStateOf(false) }
    var captions by rememberSaveable { mutableStateOf(true) }
    var typing by remember { mutableStateOf(false) }
    var started by rememberSaveable { mutableStateOf(false) }

    val initialReplyId = rememberSaveable { lines.lastOrNull { it.who == Who.AUREN }?.id.orEmpty() }
    val lastReply = remember(lines) { lines.lastOrNull { it.who == Who.AUREN } }
    val sessionReply = lastReply?.takeIf { it.id != initialReplyId && it.text.isNotBlank() }

    val mood = moodOf(st.state, st.awaiting, connected).let { m ->
        when {
            m == Mood.OFF || m == Mood.AWAITING || m == Mood.ERROR -> m
            speaking -> Mood.SPEAKING
            talk != null && m == Mood.IDLE -> Mood.LISTENING
            else -> m
        }
    }
    val busy = mood == Mood.THINKING || mood == Mood.WORKING || mood == Mood.SPEAKING

    val caption = rememberCaption()
    val bubbleCaption = bubbleCaptionOf(st, mood, liveSteps.lastOrNull()?.label, sessionReply, caption)
    val replyKey = replyKeyOf(bubbleCaption, sessionReply)

    WatchScreen(active = watch && canWatch)
    // Like a call: it listens as soon as the PC is there, once per visit.
    LaunchedEffect(connected) {
        if (connected && !started) {
            started = true
            if (!Remote.conversation.value && Remote.talk.value == null) askMic { Remote.startConversation() }
        }
    }
    val stop = { Remote.cancel() }
    val exitLive: () -> Unit = {
        Remote.stopConversation()
        onClose()
    }
    BackHandler(onBack = exitLive)

    Column(Modifier.fillMaxSize().background(Live.Bg).systemBarsPadding()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            RoundButton("Back", exitLive) { Icon(Icons.AutoMirrored.Filled.ArrowBack, null, tint = Live.Text) }
            RoundButton("Quick controls", onOpenControls) {
                Icon(AuIcons.Tune, null, tint = Live.Text, modifier = Modifier.size(20.dp))
            }
            Spacer(Modifier.weight(1f))
            if (canWatch) {
                Toggle("Watch PC screen", watch, { watch = !watch }) { ScreenGlyph(it, Modifier.size(20.dp)) }
            }
            Toggle("Captions", captions, { captions = !captions }) { CaptionsGlyph(it, Modifier.size(20.dp)) }
        }

        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            if (watch && canWatch) {
                Column(Modifier.fillMaxSize()) {
                    ScreenVideo(
                        screen,
                        Modifier.weight(1f).fillMaxWidth().padding(horizontal = 12.dp).clip(RoundedCornerShape(20.dp)),
                        onExpand = onWatchScreen,
                    )
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Visor(mood, level, Modifier.size(width = 104.dp, height = 80.dp), framing = Framing.BUST,
                            blindfold = st.blindfold, onTap = if (busy) stop else null)
                        Spacer(Modifier.size(12.dp))
                        Box(Modifier.weight(1f)) {
                            if (captions) Bubble(bubbleCaption, st.ask, busy, compact = true, typeKey = replyKey)
                        }
                    }
                }
            } else {
                Column(
                    Modifier.fillMaxSize().padding(horizontal = 16.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center,
                ) {
                    // Desktop-style bubble anchored right over Auren's antenna & head.
                    Box(
                        Modifier
                            .fillMaxWidth()
                            .heightIn(min = 68.dp, max = 186.dp)
                            .offset(y = 24.dp),
                        contentAlignment = Alignment.BottomCenter,
                    ) {
                        if (captions) {
                            Bubble(bubbleCaption, st.ask, busy, compact = false, typeKey = replyKey, tailDown = true)
                        }
                    }
                    Visor(
                        mood,
                        level,
                        Modifier
                            .widthIn(max = 390.dp)
                            .fillMaxWidth()
                            .aspectRatio(Framing.FULL.w / Framing.FULL.h),
                        framing = Framing.FULL,
                        blindfold = st.blindfold,
                        onTap = if (busy) stop else null,
                    )
                    Text(
                        when {
                            !connected -> "Connecting to your PC…"
                            busy -> "Tap Auren to stop"
                            conversation -> "Just talk"
                            else -> "Paused"
                        },
                        color = Live.Muted,
                        fontSize = 13.sp,
                        modifier = Modifier.offset(y = (-6).dp),
                    )
                }
            }
        }

        Row(
            Modifier.fillMaxWidth().padding(horizontal = 32.dp, vertical = 20.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            RoundButton("Type a message", { typing = true }, size = 56.dp, enabled = connected) {
                Icon(Icons.Filled.Add, null, tint = if (connected) Live.Text else Live.Faint)
            }
            RoundButton(
                if (conversation) "Pause listening" else "Resume listening",
                { if (conversation) Remote.stopConversation() else askMic { Remote.startConversation() } },
                size = 76.dp,
                fill = if (conversation) Live.Raised else Live.Accent,
                enabled = connected || conversation,
            ) {
                if (conversation) PauseGlyph(Live.Text, Modifier.size(26.dp))
                else MicGlyph(Color.White, Modifier.size(28.dp))
            }
            RoundButton("End", exitLive, size = 56.dp, fill = Live.Red.copy(alpha = 0.18f)) {
                Icon(Icons.Filled.Close, null, tint = Live.Red)
            }
        }
    }

    if (typing) {
        val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet({ typing = false }, sheetState = sheet, containerColor = Live.Surface) {
            TypeMessage { text ->
                Remote.ask(text)
                typing = false
            }
        }
    }
}

/** A toggle: filled when on. */
@Composable
private fun Toggle(label: String, on: Boolean, onClick: () -> Unit, glyph: @Composable (Color) -> Unit) {
    Box(
        Modifier.size(44.dp).clip(CircleShape).background(if (on) Live.Text else Live.Surface)
            .clickable(role = Role.Switch, onClickLabel = label, onClick = onClick)
            .semantics {
                contentDescription = label
                stateDescription = if (on) "On" else "Off"
            },
        contentAlignment = Alignment.Center,
    ) { glyph(if (on) Live.Bg else Live.Muted) }
}

/** What the bubble says in [mood]: [step] is the newest live step's label, [sessionReply] the newest reply
 *  since the screen opened, [caption] the plain caption for the rest. Shared by Live mode and the PC's screen. */
internal fun bubbleCaptionOf(st: AurenState, mood: Mood, step: String?, sessionReply: Line?, caption: Caption?): Caption? = when {
    st.awaiting && st.question.isNotBlank() -> Caption(CaptionKind.AWAITING, st.question)
    mood == Mood.ERROR -> Caption(CaptionKind.ERROR, "Oops: " + st.detail.ifBlank { "something went wrong" })
    mood == Mood.THINKING || mood == Mood.WORKING -> Caption(
        CaptionKind.THINKING,
        step?.takeIf { it.isNotBlank() } ?: st.tool.ifBlank { "Thinking…" },
        st.transcript,
    )
    mood == Mood.SPEAKING -> {
        val spoken = st.detail.ifBlank { sessionReply?.text.orEmpty() }
        if (spoken.isNotBlank()) Caption(CaptionKind.SPEAKING, spoken) else null
    }
    st.state == "listening" && st.detail.isNotBlank() -> Caption(CaptionKind.LISTENING, st.detail)
    sessionReply != null -> Caption(CaptionKind.SPEAKING, sessionReply.text)
    caption != null -> caption
    mood == Mood.LISTENING -> Caption(CaptionKind.LISTENING, "Listening…")
    else -> null
}

/** Which reply the bubble types out: a new key types it afresh. Empty when it isn't a reply. */
internal fun replyKeyOf(c: Caption?, sessionReply: Line?): String = when (c?.kind) {
    CaptionKind.SPEAKING -> sessionReply?.id ?: c.text
    else -> ""
}

/** Auren's words over the mascot: desktop-style bubble that types out responses and scrolls upward. */
@Composable
internal fun Bubble(
    caption: Caption?,
    ask: String,
    busy: Boolean,
    compact: Boolean,
    typeKey: String = "",
    tailDown: Boolean = false,
) {
    AnimatedVisibility(
        caption != null,
        enter = fadeIn() + slideInVertically { it / 4 },
        exit = fadeOut() + slideOutVertically { it / 4 },
    ) {
        val c = caption ?: return@AnimatedVisibility
        val isReply = c.kind == CaptionKind.SPEAKING && typeKey.isNotEmpty()
        var revealed by remember(typeKey, c.text) { mutableIntStateOf(if (isReply) 0 else c.text.length) }
        LaunchedEffect(typeKey, c.text) {
            if (!isReply) {
                revealed = c.text.length
                return@LaunchedEffect
            }
            val total = c.text.length
            val step = ((total / 90).coerceIn(1, 3))
            while (revealed < total) {
                revealed = (revealed + step).coerceAtMost(total)
                delay(22L)
            }
        }
        val visibleText = if (isReply) c.text.take(revealed) else c.text
        val scroll = rememberScrollState()
        LaunchedEffect(visibleText.length) {
            if (scroll.maxValue > 0) scroll.animateScrollTo(scroll.maxValue)
        }
        val mutedBody = c.kind == CaptionKind.THINKING || (c.kind == CaptionKind.LISTENING && c.text == "Listening…")
        val borderColor = Au.CobaltLight.copy(alpha = 0.55f)

        Column(horizontalAlignment = if (compact) Alignment.Start else Alignment.CenterHorizontally) {
            Column(
                Modifier
                    .widthIn(max = if (compact) 420.dp else 320.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(Live.Raised.copy(alpha = 0.96f))
                    .border(1.dp, borderColor, RoundedCornerShape(14.dp))
                    .animateContentSize()
                    .padding(horizontal = 14.dp, vertical = 10.dp),
                horizontalAlignment = if (compact) Alignment.Start else Alignment.CenterHorizontally,
            ) {
                val align = if (compact) TextAlign.Start else TextAlign.Center
                if (c.heard.isNotBlank()) {
                    Text(
                        "“${c.heard}”",
                        color = Live.Muted,
                        fontSize = 13.sp,
                        fontStyle = FontStyle.Italic,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                        textAlign = align,
                    )
                    Spacer(Modifier.height(4.dp))
                }
                Box(Modifier.heightIn(max = if (compact) 72.dp else 118.dp).verticalScroll(scroll)) {
                    Text(
                        visibleText,
                        color = when {
                            c.kind == CaptionKind.ERROR -> Live.Red
                            mutedBody -> Live.Muted
                            else -> Live.Text
                        },
                        fontStyle = if (mutedBody) FontStyle.Italic else FontStyle.Normal,
                        fontSize = if (compact) 14.5.sp else 16.sp,
                        lineHeight = if (compact) 20.sp else 22.sp,
                        textAlign = align,
                    )
                }
                if (c.kind == CaptionKind.AWAITING) {
                    Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Pill("Yes", { Remote.answer(true, ask) }, fill = Live.Accent)
                        Pill("No", { Remote.answer(false, ask) }, fill = Live.Press)
                    }
                } else if (busy && !compact && c.kind != CaptionKind.SPEAKING) {
                    Text("Tap to stop", color = Live.Muted, fontSize = 11.5.sp, modifier = Modifier.padding(top = 6.dp))
                }
            }
            if (tailDown && !compact) {
                Canvas(Modifier.width(14.dp).height(8.dp).offset(y = (-1).dp)) {
                    val fill = Live.Raised.copy(alpha = 0.96f)
                    val p = Path().apply {
                        moveTo(0f, 0f)
                        lineTo(size.width, 0f)
                        lineTo(size.width / 2f, size.height)
                        close()
                    }
                    drawPath(p, fill)
                    val edge = Path().apply {
                        moveTo(0f, 0f)
                        lineTo(size.width / 2f, size.height)
                        lineTo(size.width, 0f)
                    }
                    drawPath(edge, borderColor, style = Stroke(1.dp.toPx()))
                }
            }
        }
    }
}

@Composable
private fun TypeMessage(send: (String) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { focus.requestFocus() }
    val go = { if (text.isNotBlank()) send(text.trim()) }
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp).padding(bottom = 16.dp).navigationBarsPadding().imePadding(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        OutlinedTextField(
            text, { text = it },
            Modifier
                .weight(1f)
                .focusRequester(focus)
                .onPreviewKeyEvent { ev ->
                    if (ev.type == KeyEventType.KeyDown && ev.key == Key.Enter && !ev.isShiftPressed && text.isNotBlank()) {
                        go()
                        true
                    } else false
                },
            placeholder = { Text("Message Auren", color = Live.Faint) },
            shape = RoundedCornerShape(24.dp),
            maxLines = 4,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
            keyboardActions = KeyboardActions(onSend = { go() }),
            colors = OutlinedTextFieldDefaults.colors(
                focusedTextColor = Live.Text, unfocusedTextColor = Live.Text, cursorColor = Live.Accent,
                focusedBorderColor = Live.Press, unfocusedBorderColor = Live.Raised,
                focusedContainerColor = Live.Bg, unfocusedContainerColor = Live.Bg,
            ),
        )
        Spacer(Modifier.size(10.dp))
        RoundButton("Send", go, size = 48.dp, fill = if (text.isNotBlank()) Live.Accent else Live.Raised,
            enabled = text.isNotBlank()) {
            Icon(Icons.AutoMirrored.Filled.Send, null, tint = Color.White, modifier = Modifier.size(20.dp))
        }
    }
}
