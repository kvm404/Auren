package app.auren.phone.ui

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.text.format.DateFormat
import androidx.core.content.ContextCompat
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandHorizontally
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkHorizontally
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Email
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.AssistChip
import androidx.compose.material3.AssistChipDefaults
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Outline
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.isShiftPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.Alerts
import app.auren.phone.ActivityStep
import app.auren.phone.FocusEngine
import app.auren.phone.AurenState
import app.auren.phone.Delivery
import app.auren.phone.InboxItem
import app.auren.phone.Line
import app.auren.phone.Link
import app.auren.phone.LinkKind
import app.auren.phone.Remote
import app.auren.phone.Talk
import app.auren.phone.UpdateStatus
import app.auren.phone.Updates
import app.auren.phone.Who
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.Calendar
import java.util.Date
import kotlin.math.abs
import kotlin.math.sin

@Composable
fun HomeScreen(
    onDesk: () -> Unit,
    onInbox: () -> Unit,
    onSettings: () -> Unit,
    onPairAgain: () -> Unit,
    askMic: (() -> Unit) -> Unit,
    onLiveMode: () -> Unit = {},
    onWatchScreen: () -> Unit = {},
) {
    val link by Remote.link.collectAsStateWithLifecycle()
    val st by Remote.state.collectAsStateWithLifecycle()
    val pc by Remote.pcFlow.collectAsStateWithLifecycle()
    val lines by Remote.lines.collectAsStateWithLifecycle()
    val talk by Remote.talk.collectAsStateWithLifecycle()
    val level by Remote.level.collectAsStateWithLifecycle()
    val unread by Remote.unread.collectAsStateWithLifecycle()
    val draft by Remote.draft.collectAsStateWithLifecycle()
    val recentAsks by Remote.recentAsks.collectAsStateWithLifecycle()
    val desk by Remote.desk.collectAsStateWithLifecycle()
    val liveSteps by Remote.liveSteps.collectAsStateWithLifecycle()
    val readAloud by Remote.readAloud.collectAsStateWithLifecycle()
    val inbox by Remote.inbox.collectAsStateWithLifecycle()
    val update by Updates.status.collectAsStateWithLifecycle()

    val caps by Remote.caps.collectAsStateWithLifecycle()
    val hasScreenCap = "screen" in caps
    val speaking by Remote.speaker.speaking.collectAsStateWithLifecycle()
    val connected = link.kind == LinkKind.CONNECTED
    // What the mascot shows: the PC's state, plus what this phone is doing (holding the mic, reading a reply aloud).
    val mood = moodOf(st.state, st.awaiting, connected).let { m ->
        when {
            m == Mood.OFF || m == Mood.AWAITING || m == Mood.ERROR -> m
            talk != null && m == Mood.IDLE -> Mood.LISTENING
            speaking && m == Mood.IDLE -> Mood.SPEAKING
            else -> m
        }
    }
    var showControls by remember { mutableStateOf(false) }
    var showFocus by remember { mutableStateOf(false) }
    var focusOpen by remember { mutableStateOf(false) }
    val focus by FocusEngine.state.collectAsStateWithLifecycle()
    var lastInboxId by remember { mutableLongStateOf(inbox.firstOrNull()?.id ?: 0L) }
    var freshInboxItem by remember { mutableStateOf<InboxItem?>(null) }

    LaunchedEffect(inbox) {
        val newest = inbox.firstOrNull() ?: return@LaunchedEffect
        if (newest.id > lastInboxId) {
            lastInboxId = newest.id
            freshInboxItem = newest
        }
    }
    LaunchedEffect(freshInboxItem?.id, unread) {
        if (unread == 0 && freshInboxItem != null) freshInboxItem = null
        if (freshInboxItem != null) {
            delay(15_000L)
            freshInboxItem = null
        }
    }

    val haptics = LocalHapticFeedback.current
    LaunchedEffect(st.awaiting) {
        if (st.awaiting && connected) haptics.performHapticFeedback(HapticFeedbackType.LongPress)
    }

    Column(Modifier.fillMaxSize()) {
        // 1. Calm flat matte top bar
        TopBar(
            pcName = pc?.name ?: "PC",
            link = link,
            st = st,
            mood = mood,
            level = level,
            showFresh = lines.isNotEmpty(),
            hasScreenCap = hasScreenCap,
            blindfold = st.blindfold,
            unread = unread,
            updateAvailable = update is UpdateStatus.Available,
            onDesk = onDesk,
            onWatchScreen = onWatchScreen,
            onControls = { showControls = true },
            onInbox = onInbox,
            onSettings = onSettings,
            focusOn = focus.active && focus.id.isNotEmpty(),
            onFocus = { if (focus.running(FocusEngine.now())) focusOpen = !focusOpen else showFocus = true },
        )

        Column(Modifier.weight(1f).fillMaxWidth().padding(horizontal = 12.dp)) {
            // 2. Disconnected / Revoked banner
            AnimatedVisibility(
                visible = !connected && link.kind != LinkKind.CONNECTING,
                enter = expandVertically() + fadeIn(),
                exit = shrinkVertically() + fadeOut(),
            ) {
                LinkCard(pc?.name ?: "your PC", link, onPairAgain)
            }

            // 2a. Focus Lock: the running session, its undo, grace and extend
            FocusCard(open = focusOpen, onOpen = { focusOpen = it })

            // 2b. Live Inbox arrival chip
            AnimatedVisibility(
                visible = lines.isNotEmpty() && freshInboxItem != null,
                enter = expandVertically() + fadeIn(),
                exit = shrinkVertically() + fadeOut(),
            ) {
                val arrived = freshInboxItem
                if (arrived != null) {
                    Surface(
                        onClick = { freshInboxItem = null; onInbox() },
                        shape = RoundedCornerShape(12.dp),
                        color = Au.Raised,
                        modifier = Modifier.fillMaxWidth().padding(top = 6.dp, bottom = 2.dp),
                    ) {
                        Row(
                            Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(Icons.Filled.Email, null, tint = Au.Accent, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(10.dp))
                            Text(
                                (arrived.title.ifBlank { "New ${arrived.kind} from ${pc?.name ?: "PC"}" }) + " · Open Inbox",
                                color = Au.Text,
                                fontSize = 13.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f),
                            )
                            IconButton(onClick = { freshInboxItem = null }, modifier = Modifier.size(28.dp)) {
                                Icon(Icons.Filled.Close, "Dismiss", tint = Au.Muted, modifier = Modifier.size(15.dp))
                            }
                        }
                    }
                }
            }

            // 3. Main Content: Hero empty state OR Clean Chat Stream
            Box(Modifier.weight(1f).fillMaxWidth()) {
                if (lines.isEmpty()) {
                    HeroEmptyState(
                        mood = mood,
                        blindfold = st.blindfold,
                        level = level,
                        st = st,
                        desk = desk,
                        hasScreenCap = hasScreenCap,
                        connected = connected,
                        talkOpening = talk != null,
                        unread = unread,
                        recentAsks = recentAsks,
                        onAsk = { Remote.ask(it) },
                        onLoadDraft = { Remote.setDraft(it) },
                        onLiveMode = onLiveMode,
                        onWatchScreen = onWatchScreen,
                        onInbox = onInbox,
                        onDesk = onDesk,
                    )
                } else {
                    ConversationList(
                        lines = lines,
                        pcName = pc?.name ?: "PC",
                        connected = connected,
                        onAsk = { Remote.ask(it) },
                        onAskAgain = { Remote.askAgain(it) },
                        onLoadDraft = { Remote.setDraft(it) },
                        onSpeak = { Remote.speakLine(it) },
                    )
                }
            }

            // 4. Pinned Approval Card
            AnimatedVisibility(
                visible = st.awaiting && connected,
                enter = expandVertically() + fadeIn(),
                exit = shrinkVertically() + fadeOut(),
            ) {
                ApprovalCard(st.question, st.ask, st.until)
            }

            // 5. Live Activity Strip
            LiveStrip(
                connected = connected,
                st = st,
                liveSteps = liveSteps,
                talk = talk,
                mood = mood,
                level = level,
                showCompanion = lines.isNotEmpty(),
            )

            // 6. Clean composer bar + separate Live voice + Mic/Send circle
            Dock(
                connected = connected,
                st = st,
                talk = talk,
                level = level,
                draft = draft,
                onDraftChange = { Remote.setDraft(it) },
                onSend = { Remote.ask(it) },
                onLiveMode = onLiveMode,
                askMic = askMic,
            )
        }
    }

    if (showFocus) {
        // A running session shows on Home; the sheet only starts one.
        if (focus.running(FocusEngine.now())) showFocus = false else FocusStartSheet(onDismiss = { showFocus = false })
    }

    if (showControls) {
        QuickControlsSheet(
            onDismiss = { showControls = false },
            onOpenDesk = onDesk,
            onOpenSettings = onSettings,
        )
    }
}

@Composable
private fun TopBar(
    pcName: String,
    link: Link,
    st: AurenState,
    mood: Mood,
    level: Float,
    showFresh: Boolean,
    hasScreenCap: Boolean,
    blindfold: Boolean,
    unread: Int,
    updateAvailable: Boolean,
    onDesk: () -> Unit,
    onWatchScreen: () -> Unit,
    onControls: () -> Unit,
    onInbox: () -> Unit,
    onSettings: () -> Unit,
    focusOn: Boolean,
    onFocus: () -> Unit,
) {
    val connected = link.kind == LinkKind.CONNECTED
    val (dot, label) = when (link.kind) {
        LinkKind.CONNECTED -> (if (st.blindfold) Au.Holo else Au.Green) to "$pcName · ${link.via.lowercase()}"
        LinkKind.CONNECTING -> Au.Holo to "connecting…"
        LinkKind.UNREACHABLE -> Au.Red to "$pcName offline"
        LinkKind.SERVER_OFF -> Au.Red to "auren off"
        LinkKind.REVOKED -> Au.Red to "unpaired"
        LinkKind.UNPAIRED -> Au.Faint to "not paired"
    }

    Column(Modifier.fillMaxWidth().background(Au.Glass)) {
        Row(
            Modifier
                .fillMaxWidth()
                .padding(start = 10.dp, end = 4.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                Modifier
                    .weight(1f)
                    .clip(RoundedCornerShape(10.dp))
                    .clickable(onClick = onDesk)
                    .semantics { role = Role.Button; contentDescription = "Open Desk Hub, $label" }
                    .padding(vertical = 2.dp, horizontal = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(
                    Modifier.size(34.dp).clip(CircleShape).background(Au.Raised),
                    contentAlignment = Alignment.Center,
                ) {
                    MiniVisor(mood, level, Modifier.size(30.dp), blindfold = blindfold)
                }
                Spacer(Modifier.width(8.dp))
                Column(Modifier.weight(1f, fill = false)) {
                    Text(
                        "Auren",
                        color = Au.Text,
                        fontSize = 16.sp,
                        fontWeight = FontWeight.Medium,
                        maxLines = 1,
                    )
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(6.dp).clip(CircleShape).background(dot))
                        Spacer(Modifier.width(5.dp))
                        Text(
                            label,
                            color = Au.Muted,
                            fontSize = 11.5.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }

            if (hasScreenCap) {
                IconButton(
                    onClick = onWatchScreen,
                    enabled = connected && !st.blindfold,
                    modifier = Modifier.size(width = 38.dp, height = 44.dp),
                ) {
                    Icon(
                        AuIcons.ScreenShare,
                        "Watch PC screen",
                        tint = if (connected && !st.blindfold) Au.Text else Au.Faint,
                        modifier = Modifier.size(20.dp),
                    )
                }
            }

            if (showFresh) {
                IconButton(
                    onClick = { Remote.forget() },
                    enabled = connected,
                    modifier = Modifier.size(width = 38.dp, height = 44.dp),
                ) {
                    Icon(
                        Icons.Filled.Refresh,
                        "Fresh conversation",
                        tint = if (connected) Au.Dim else Au.Faint,
                        modifier = Modifier.size(20.dp),
                    )
                }
            }

            IconButton(onClick = onFocus, modifier = Modifier.size(width = 38.dp, height = 44.dp)) {
                Icon(
                    Icons.Filled.Lock,
                    if (focusOn) "Focus Lock, running" else "Focus Lock",
                    tint = if (focusOn) Au.Gold else Au.Dim,
                    modifier = Modifier.size(20.dp),
                )
            }

            IconButton(onClick = onControls, modifier = Modifier.size(width = 38.dp, height = 44.dp)) {
                Icon(
                    AuIcons.Tune,
                    "Quick controls",
                    tint = Au.Dim,
                    modifier = Modifier.size(20.dp),
                )
            }

            IconButton(onClick = onInbox, modifier = Modifier.size(width = 38.dp, height = 44.dp)) {
                BadgedBox(
                    badge = {
                        if (unread > 0) Badge(containerColor = Au.Accent, contentColor = Color.White) {
                            Text(if (unread > 99) "99+" else "$unread", fontWeight = FontWeight.Bold)
                        }
                    },
                ) {
                    Icon(Icons.Filled.Email, "Inbox", tint = if (unread > 0) Au.Text else Au.Dim, modifier = Modifier.size(20.dp))
                }
            }

            IconButton(onClick = onSettings, modifier = Modifier.size(width = 38.dp, height = 44.dp)) {
                BadgedBox(
                    badge = {
                        if (updateAvailable) Badge(Modifier.size(8.dp), containerColor = Au.CobaltLight)
                    },
                ) {
                    Icon(
                        Icons.Filled.Settings,
                        if (updateAvailable) "Settings, update ready" else "Settings",
                        tint = Au.Dim,
                        modifier = Modifier.size(20.dp),
                    )
                }
            }
        }
        HorizontalDivider(thickness = 0.5.dp, color = Au.Edge)
    }
}

@Composable
private fun LinkCard(pcName: String, link: Link, onPairAgain: () -> Unit) {
    val ctx = LocalContext.current
    val (title, body) = when (link.kind) {
        LinkKind.UNREACHABLE -> "Can't reach $pcName" to
            "Check that your PC is awake on Wi-Fi or Tailscale is active on both devices."
        LinkKind.SERVER_OFF -> "$pcName is reachable, Auren isn't running" to
            "Start Auren on your PC, or run `auren doctor` to inspect the phone server."
        LinkKind.REVOKED -> "This phone was unpaired" to
            "Its key was revoked on $pcName. Pair again to reconnect."
        else -> "" to ""
    }
    GlassCard(
        modifier = Modifier.padding(top = 6.dp, bottom = 4.dp),
        background = Au.Glass,
        borderTop = Au.Red.copy(alpha = 0.65f),
        borderBottom = Au.Red.copy(alpha = 0.25f),
    ) {
        Text(title, color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
        Text(body, color = Au.Dim, fontSize = 13.sp, lineHeight = 18.sp, modifier = Modifier.padding(top = 3.dp))
        Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            when (link.kind) {
                LinkKind.UNREACHABLE -> CobaltButton("Open Tailscale", minHeight = 38.dp) {
                    val i = ctx.packageManager.getLaunchIntentForPackage("com.tailscale.ipn")
                        ?: Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=com.tailscale.ipn"))
                    runCatching { ctx.startActivity(i) }
                        .onFailure { Remote.say("Install Tailscale from your app store") }
                }
                LinkKind.REVOKED -> CobaltButton("Pair again", minHeight = 38.dp, onClick = onPairAgain)
                else -> Unit
            }
            if (link.kind != LinkKind.REVOKED) {
                QuietButton("Retry", minHeight = 38.dp) { Remote.retry() }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun HeroEmptyState(
    mood: Mood,
    blindfold: Boolean,
    level: Float,
    st: AurenState,
    desk: app.auren.phone.DeskSnapshot?,
    hasScreenCap: Boolean,
    connected: Boolean,
    talkOpening: Boolean,
    unread: Int,
    recentAsks: List<String>,
    onAsk: (String) -> Unit,
    onLoadDraft: (String) -> Unit,
    onLiveMode: () -> Unit,
    onWatchScreen: () -> Unit,
    onInbox: () -> Unit,
    onDesk: () -> Unit,
) {
    val haptics = LocalHapticFeedback.current
    val greeting = remember {
        when (Calendar.getInstance().get(Calendar.HOUR_OF_DAY)) {
            in 5..11 -> "Good morning"
            in 12..16 -> "Good afternoon"
            in 17..21 -> "Good evening"
            else -> "Up late"
        }
    }
    val stateWord = when {
        !connected -> "offline"
        st.awaiting -> "waiting for decision"
        talkOpening && st.state != "listening" -> "starting mic"
        st.blindfold -> "blindfold active"
        st.state == "idle" -> "ready"
        else -> st.state
    }
    val stateDotColor = when {
        !connected -> Au.Muted
        st.awaiting -> Au.Gold
        st.state == "listening" || st.blindfold -> Au.Holo
        st.state == "error" -> Au.Red
        st.state == "idle" -> Au.Green
        else -> Au.Holo
    }
    val stateTextColor = when {
        !connected -> Au.Muted
        st.awaiting -> Au.Gold
        st.state == "listening" || st.blindfold -> Au.Holo
        st.state == "error" -> Au.Red
        else -> Au.Dim
    }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val compact = maxHeight < 580.dp
        Column(
            Modifier
                .fillMaxWidth()
                .heightIn(min = maxHeight)
                .verticalScroll(rememberScrollState()),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.SpaceBetween,
        ) {
            Column(
                Modifier
                    .fillMaxWidth()
                    .padding(vertical = if (compact) 8.dp else 14.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                HeroStage(mood = mood, level = level, blindfold = blindfold, connected = connected, compact = compact)
                StatusPill(
                    label = stateWord,
                    dotColor = stateDotColor,
                    textColor = stateTextColor,
                    modifier = Modifier.padding(top = 2.dp),
                )
                Text(
                    if (connected) greeting else "Waiting for your PC",
                    style = MaterialTheme.typography.displaySmall,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.padding(top = if (compact) 8.dp else 14.dp),
                )
                if (!compact || !connected) {
                    Text(
                        if (connected) "Type, hold the mic to talk, or tap Live for hands-free." else "Auren wakes up as soon as the link is back.",
                        color = Au.Dim,
                        fontSize = 14.sp,
                        lineHeight = 20.sp,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.padding(top = 6.dp, start = 24.dp, end = 24.dp),
                    )
                }
                if (connected && (desk != null || st.awaiting)) {
                    val activeJobs = desk?.jobs?.count { it.status.lowercase() in setOf("working", "running", "blocked") } ?: 0
                    val remCount = desk?.reminders?.size ?: 0
                    val factCount = if (desk?.memory?.enabled == true) desk.memory.facts else null
                    FlowRow(
                        Modifier.padding(top = 12.dp, start = 8.dp, end = 8.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterHorizontally),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        if (st.awaiting) {
                            GlanceChip("Needs approval", Au.Gold, onDesk)
                        }
                        if (activeJobs > 0) {
                            GlanceChip("$activeJobs active ${if (activeJobs == 1) "job" else "jobs"}", Au.Holo, onDesk)
                        }
                        if (remCount > 0) {
                            GlanceChip("$remCount ${if (remCount == 1) "reminder" else "reminders"}", Au.CobaltLight, onDesk)
                        }
                        if (factCount != null) {
                            GlanceChip("$factCount ${if (factCount == 1) "memory" else "memories"}", Au.CobaltLight, onDesk)
                        } else if (desk?.jobsAvailable == true && activeJobs == 0) {
                            GlanceChip("Agents idle", Au.Green, onDesk)
                        }
                        if (desk != null && desk.routines.isNotEmpty()) {
                            GlanceChip(
                                "${desk.routines.size} ${if (desk.routines.size == 1) "routine" else "routines"}",
                                Au.Dim,
                                onDesk,
                            )
                        }
                    }
                }
            }

            // Actionable starter deck
            Column(Modifier.fillMaxWidth().padding(bottom = 10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (unread > 0) {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(16.dp))
                            .background(Au.Raised)
                            .clickable(onClick = onInbox)
                            .padding(horizontal = 12.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        IconWell(Icons.Filled.Email, Au.Accent, size = 34.dp)
                        Text(
                            "$unread new ${if (unread == 1) "item" else "items"} in Inbox from your PC",
                            color = Au.Text,
                            fontSize = 13.5.sp,
                            fontWeight = FontWeight.Medium,
                            modifier = Modifier.weight(1f).padding(start = 12.dp),
                        )
                        Caps("Open", Au.CobaltLight, size = 10)
                    }
                }

                // Balanced Action Grid
                Row(
                    Modifier.fillMaxWidth().height(IntrinsicSize.Min),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    StarterCard(
                        title = "Brief me",
                        subtitle = "Reminders & desk summary",
                        icon = AuIcons.Spark,
                        tint = Au.CobaltLight,
                        enabled = connected,
                        modifier = Modifier.weight(1f).fillMaxHeight(),
                    ) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        onAsk("Brief me")
                    }
                    StarterCard(
                        title = "Live voice",
                        subtitle = "Hands-free mascot mode",
                        icon = AuIcons.Wave,
                        tint = Au.Holo,
                        enabled = connected,
                        modifier = Modifier.weight(1f).fillMaxHeight(),
                    ) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        onLiveMode()
                    }
                }
                if (hasScreenCap) {
                    Row(
                        Modifier.fillMaxWidth().height(IntrinsicSize.Min),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        StarterCard(
                            title = "Watch screen",
                            subtitle = "Live PC view + voice",
                            icon = AuIcons.ScreenShare,
                            tint = Au.Accent,
                            enabled = connected && !st.blindfold,
                            modifier = Modifier.weight(1f).fillMaxHeight(),
                        ) {
                            haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                            onWatchScreen()
                        }
                        StarterCard(
                            title = "Desk Hub",
                            subtitle = "Jobs, routines & memory",
                            icon = AuIcons.Terminal,
                            tint = Au.CobaltLight,
                            enabled = true,
                            modifier = Modifier.weight(1f).fillMaxHeight(),
                            onClick = onDesk,
                        )
                    }
                } else {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(16.dp))
                            .background(Au.Raised)
                            .clickable(onClick = onDesk)
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        IconWell(AuIcons.Terminal, Au.CobaltLight, size = 34.dp)
                        Column(Modifier.weight(1f).padding(start = 12.dp)) {
                            Text("Desk Hub", color = Au.Text, fontSize = 14.5.sp, fontWeight = FontWeight.Medium)
                            Text("Jobs, routines & memory", color = Au.Muted, fontSize = 12.sp)
                        }
                        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = Au.Muted, modifier = Modifier.size(18.dp))
                    }
                }

                if (recentAsks.isNotEmpty()) {
                    Row(
                        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        recentAsks.take(2).forEach { prompt ->
                            Row(
                                Modifier
                                    .clip(RoundedCornerShape(50))
                                    .background(Au.Raised)
                                    .clickable(enabled = connected) { onLoadDraft(prompt) }
                                    .padding(horizontal = 12.dp, vertical = 7.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Icon(
                                    AuIcons.ArrowDown,
                                    null,
                                    tint = Au.Muted,
                                    modifier = Modifier.size(12.dp).graphicsLayer { rotationZ = 135f },
                                )
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    prompt,
                                    color = if (connected) Au.Dim else Au.Faint,
                                    fontSize = 12.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                    modifier = Modifier.widthIn(max = 200.dp),
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

/**
 * The hero: the full desktop Auren mascot centered on the night canvas.
 */
@Composable
private fun HeroStage(mood: Mood, level: Float, blindfold: Boolean, connected: Boolean, compact: Boolean = false) {
    val alpha by animateFloatAsState(if (connected) 1f else 0.45f, tween(500), label = "stageOn")
    Box(
        Modifier.size(width = if (compact) 174.dp else 214.dp, height = if (compact) 150.dp else 184.dp),
        contentAlignment = Alignment.Center,
    ) {
        Visor(mood, level, Modifier.fillMaxSize().graphicsLayer { this.alpha = alpha }, framing = Framing.COMPANION, blindfold = blindfold)
    }
}

@Composable
private fun GlanceChip(label: String, tint: Color, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        shape = RoundedCornerShape(50),
        color = Au.Raised,
    ) {
        Row(
            Modifier.padding(start = 9.dp, end = 11.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(Modifier.size(6.dp).clip(CircleShape).background(tint))
            Spacer(Modifier.width(6.dp))
            Text(label, color = Au.Dim, fontSize = 12.sp, fontWeight = FontWeight.Medium, maxLines = 1)
        }
    }
}

@Composable
private fun StarterCard(
    title: String,
    subtitle: String,
    icon: ImageVector,
    tint: Color,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    Column(
        modifier
            .clip(RoundedCornerShape(16.dp))
            .background(if (enabled) Au.Raised else Au.Glass)
            .clickable(enabled = enabled, onClick = onClick)
            .padding(14.dp),
    ) {
        IconWell(icon, tint, size = 34.dp, enabled = enabled)
        Text(
            title,
            color = if (enabled) Au.Text else Au.Faint,
            fontSize = 14.5.sp,
            fontWeight = FontWeight.Medium,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 10.dp),
        )
        Text(
            subtitle,
            color = if (enabled) Au.Muted else Au.Faint,
            fontSize = 12.sp,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 2.dp),
        )
    }
}

@Composable
private fun ConversationList(
    lines: List<Line>,
    pcName: String,
    connected: Boolean,
    onAsk: (String) -> Unit,
    onAskAgain: (String) -> Unit,
    onLoadDraft: (String) -> Unit,
    onSpeak: (String) -> Unit,
) {
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()
    val lastId = lines.lastOrNull()?.id
    var followBottom by remember { mutableStateOf(true) }
    var trackedCount by remember { mutableLongStateOf(0L) }
    var unseenBelow by remember { mutableStateOf(false) }

    LaunchedEffect(listState) {
        snapshotFlow {
            val info = listState.layoutInfo
            val total = info.totalItemsCount
            val lastVisible = info.visibleItemsInfo.lastOrNull()
            val nearBottom = total == 0 || (lastVisible != null &&
                lastVisible.index >= total - 1 &&
                lastVisible.offset + lastVisible.size <= info.viewportEndOffset + 72)
            total.toLong() to nearBottom
        }.collect { (total, nearBottom) ->
            // Ignore the first recomposition after insertion before LaunchedEffect(lastId) scrolls.
            if (total == trackedCount) followBottom = nearBottom
            if (nearBottom) unseenBelow = false
        }
    }

    LaunchedEffect(lastId, lines.size) {
        if (lines.isEmpty()) {
            trackedCount = 0L
            return@LaunchedEffect
        }
        val last = lines.last()
        val lastVisibleIndex = listState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: -1
        val prevWasVisible = lastVisibleIndex >= lines.lastIndex - 1
        if (followBottom || prevWasVisible || last.who == Who.YOU) {
            listState.animateScrollToItem(lines.lastIndex)
            followBottom = true
            unseenBelow = false
        } else {
            unseenBelow = true
        }
        trackedCount = lines.size.toLong()
    }

    val latestAurenId = remember(lines) { lines.lastOrNull { it.who == Who.AUREN }?.id }
    val ctx = LocalContext.current

    Column(Modifier.fillMaxSize()) {
        LazyColumn(
            modifier = Modifier.weight(1f).fillMaxWidth(),
            state = listState,
            contentPadding = PaddingValues(top = 6.dp, bottom = 10.dp),
        ) {
            itemsIndexed(lines, key = { _, line -> line.id }) { idx, line ->
                val prev = lines.getOrNull(idx - 1)
                val showTimeHeader = prev == null || (line.at > 0 && prev.at > 0 && line.at - prev.at > 5 * 60_000L)
                val firstInGroup = prev == null || prev.who != line.who || showTimeHeader || prev.who == Who.NOTE
                val topSpace = when {
                    idx == 0 -> 0.dp
                    showTimeHeader -> 4.dp
                    firstInGroup -> 8.dp
                    else -> 2.dp
                }
                if (showTimeHeader && line.at > 0) {
                    val label = remember(line.at) {
                        DateFormat.getTimeFormat(ctx).format(Date(line.at))
                    }
                    Box(Modifier.fillMaxWidth().padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
                        Text(
                            label,
                            color = Au.Muted,
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Medium,
                            modifier = Modifier
                                .clip(RoundedCornerShape(8.dp))
                                .background(Au.Glass)
                                .padding(horizontal = 10.dp, vertical = 4.dp),
                        )
                    }
                }

                Box(Modifier.padding(top = if (showTimeHeader && line.at > 0) 0.dp else topSpace)) {
                    when (line.who) {
                        Who.YOU -> UserBubble(
                            line = line,
                            pcName = pcName,
                            connected = connected,
                            tail = firstInGroup,
                            onCopy = { copyText(ctx, line.text) },
                            onReuse = { onLoadDraft(line.text) },
                            onAskAgain = { onAskAgain(line.id) },
                        )
                        Who.AUREN -> {
                            val reqId = line.id.removePrefix("r-")
                            val prevPrompt = remember(lines, idx, reqId) {
                                lines.find { it.id == reqId && it.who == Who.YOU }?.text
                                    ?: (idx - 1 downTo 0).firstNotNullOfOrNull { k ->
                                        lines[k].takeIf { it.who == Who.YOU }?.text
                                    }
                            }
                            AurenReplyCard(
                                line = line,
                                showActions = line.id == latestAurenId,
                                connected = connected,
                                tail = firstInGroup,
                                onCopy = { copyText(ctx, line.text) },
                                onSpeak = { onSpeak(line.text) },
                                onRetry = prevPrompt?.let { p -> { onAsk(p) } },
                                onShare = { shareText(ctx, line.text) },
                            )
                        }
                        Who.NOTE -> NotePill(line.text)
                    }
                }
            }
        }

        if (unseenBelow) {
            Box(Modifier.fillMaxWidth().padding(vertical = 4.dp), contentAlignment = Alignment.Center) {
                Surface(
                    onClick = {
                        unseenBelow = false
                        followBottom = true
                        if (lines.isNotEmpty()) scope.launch { listState.animateScrollToItem(lines.lastIndex) }
                    },
                    shape = RoundedCornerShape(50),
                    color = Au.Overlay,
                    shadowElevation = 6.dp,
                ) {
                    Row(
                        Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(AuIcons.ArrowDown, null, tint = Au.CobaltLight, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(5.dp))
                        Caps("New reply", Au.CobaltLight, size = 10)
                    }
                }
            }
        }
    }
}

/** Speech bubble shape with a crisp top-corner tail on group starts; reserves the tail strip on all bubbles for flush edges. */
private class BubbleShape(private val outgoing: Boolean, private val tail: Boolean) : Shape {
    override fun createOutline(size: Size, layoutDirection: LayoutDirection, density: Density): Outline {
        val r = with(density) { 12.dp.toPx() }.coerceAtMost(minOf(size.width, size.height) / 2f)
        val tw = with(density) { 7.dp.toPx() }
        val th = with(density) { 10.dp.toPx() }.coerceAtMost(size.height * 0.65f)
        val tip = with(density) { 2.dp.toPx() }
        val k = 0.5523f * r
        val w = size.width
        val h = size.height
        val endSide = (layoutDirection == LayoutDirection.Ltr) == outgoing
        fun x(v: Float) = if (endSide) v else w - v
        val b = (w - tw).coerceAtLeast(r * 2f)
        val p = Path().apply {
            moveTo(x(r), 0f)
            if (tail) {
                lineTo(x(w - tip), 0f)
                quadraticTo(x(w), 0f, x(w - tip * 0.8f), tip * 1.2f)
                quadraticTo(x(b + tw * 0.25f), th * 0.6f, x(b), th)
            } else {
                lineTo(x(b - r), 0f)
                cubicTo(x(b - r + k), 0f, x(b), r - k, x(b), r)
            }
            lineTo(x(b), h - r)
            cubicTo(x(b), h - r + k, x(b - r + k), h, x(b - r), h)
            lineTo(x(r), h)
            cubicTo(x(r - k), h, x(0f), h - r + k, x(0f), h - r)
            lineTo(x(0f), r)
            cubicTo(x(0f), r - k, x(r - k), 0f, x(r), 0f)
            close()
        }
        return Outline.Generic(p)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun UserBubble(
    line: Line,
    pcName: String,
    connected: Boolean,
    tail: Boolean,
    onCopy: () -> Unit,
    onReuse: () -> Unit,
    onAskAgain: () -> Unit,
) {
    var menu by remember { mutableStateOf(false) }
    var expandLiveSteps by remember { mutableStateOf(false) }
    val ctx = LocalContext.current
    val bubble = remember(tail) { BubbleShape(outgoing = true, tail = tail) }
    val timeLabel = remember(line.at) {
        if (line.at > 0) DateFormat.getTimeFormat(ctx).format(Date(line.at)) else ""
    }
    Column(Modifier.fillMaxWidth().padding(start = 48.dp), horizontalAlignment = Alignment.End) {
        Box {
            Column(
                Modifier
                    .widthIn(max = 310.dp)
                    .clip(bubble)
                    .background(Au.BubbleYou)
                    .then(
                        if (line.delivery == Delivery.UNKNOWN) Modifier.border(1.dp, Au.Gold.copy(alpha = 0.65f), bubble)
                        else Modifier,
                    )
                    .combinedClickable(
                        onClick = {},
                        onLongClick = { menu = true },
                    )
                    .padding(start = 11.dp, end = 18.dp, top = 6.dp, bottom = 5.dp),
            ) {
                val bodyStyle = TextStyle(
                    color = if (line.waiting) Au.Text.copy(alpha = 0.88f) else Au.Text,
                    fontSize = 15.sp,
                    lineHeight = 20.5.sp,
                )
                if (timeLabel.isNotEmpty()) {
                    BubbleText(
                        text = AnnotatedString(line.text),
                        meta = {
                            Text(
                                timeLabel,
                                color = Au.TimeYou,
                                fontSize = 10.5.sp,
                                lineHeight = 13.sp,
                                style = TextStyle(fontFeatureSettings = "tnum"),
                            )
                        },
                        style = bodyStyle,
                    )
                } else {
                    Text(line.text, style = bodyStyle)
                }
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = Au.Overlay) {
                DropdownMenuItem(text = { Text("Copy", color = Au.Text) }, onClick = { menu = false; onCopy() })
                DropdownMenuItem(text = { Text("Edit & resend", color = Au.Text) }, onClick = { menu = false; onReuse() })
            }
        }

        // Delivery indicator
        when {
            line.delivery == Delivery.UNKNOWN -> {
                Row(
                    Modifier.padding(top = 5.dp, end = 7.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text("Outcome unknown", color = Au.Gold, fontSize = 11.5.sp)
                    if (connected) {
                        Surface(
                            onClick = onAskAgain,
                            shape = RoundedCornerShape(50),
                            color = Au.Gold.copy(alpha = 0.16f),
                        ) {
                            Caps("Ask again", Au.Gold, size = 9, modifier = Modifier.padding(horizontal = 11.dp, vertical = 5.dp))
                        }
                    }
                }
            }
            line.waiting -> {
                val activeStep = line.steps.lastOrNull()
                if (activeStep != null) {
                    Column(Modifier.padding(top = 6.dp, end = 7.dp), horizontalAlignment = Alignment.End) {
                        Row(
                            Modifier
                                .clip(RoundedCornerShape(50))
                                .background(Au.Holo.copy(alpha = 0.12f))
                                .clickable { expandLiveSteps = !expandLiveSteps }
                                .padding(start = 9.dp, end = 7.dp, top = 5.dp, bottom = 5.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            PulsingDot(Au.Holo, size = 6.dp)
                            Spacer(Modifier.width(7.dp))
                            Text(
                                "${activeStep.label.ifBlank { activeStep.tool }} · ${line.steps.size}",
                                color = Au.Text.copy(alpha = 0.88f),
                                fontSize = 11.5.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.widthIn(max = 240.dp),
                            )
                            Spacer(Modifier.width(3.dp))
                            Icon(
                                if (expandLiveSteps) Icons.Filled.KeyboardArrowDown
                                else Icons.AutoMirrored.Filled.KeyboardArrowRight,
                                null,
                                tint = Au.Holo.copy(alpha = 0.85f),
                                modifier = Modifier.size(14.dp),
                            )
                        }
                        AnimatedVisibility(visible = expandLiveSteps) {
                            StepTimeline(
                                line.steps,
                                live = true,
                                modifier = Modifier
                                    .padding(top = 6.dp)
                                    .widthIn(max = 310.dp)
                                    .auSurface(RoundedCornerShape(16.dp), Au.Glass)
                                    .padding(horizontal = 12.dp, vertical = 10.dp),
                            )
                        }
                    }
                } else {
                    Row(Modifier.padding(top = 5.dp, end = 7.dp), verticalAlignment = Alignment.CenterVertically) {
                        PulsingDot(if (connected) Au.Holo else Au.Muted, size = 6.dp)
                        Spacer(Modifier.width(6.dp))
                        Text(
                            when {
                                !connected -> "Waiting for $pcName to reconnect…"
                                line.delivery == Delivery.SENDING -> "Sending…"
                                else -> "Received by $pcName · thinking…"
                            },
                            color = Au.Muted,
                            fontSize = 11.sp,
                        )
                    }
                }
            }
        }
    }
}

/** Tool steps as a vertical timeline: holo/cobalt nodes joined by a rail; the newest node pulses while live. */
@Composable
private fun StepTimeline(steps: List<ActivityStep>, live: Boolean, modifier: Modifier = Modifier) {
    Column(modifier) {
        steps.forEachIndexed { i, step ->
            val first = i == 0
            val last = i == steps.lastIndex
            Row(
                Modifier.drawBehind {
                    val x = 7.dp.toPx()
                    val nodeY = 11.dp.toPx()
                    val rail = Au.CobaltLight.copy(alpha = 0.28f)
                    if (!first) drawLine(rail, Offset(x, 0f), Offset(x, nodeY), 2.dp.toPx())
                    if (!last) drawLine(rail, Offset(x, nodeY), Offset(x, size.height), 2.dp.toPx())
                },
            ) {
                Box(Modifier.width(14.dp).height(22.dp), contentAlignment = Alignment.Center) {
                    if (last && live) PulsingDot(Au.Holo, size = 9.dp)
                    else Box(Modifier.size(7.dp).clip(CircleShape).background(if (last) Au.CobaltLight else Au.Faint))
                }
                Spacer(Modifier.width(9.dp))
                Text(
                    step.label.ifBlank { step.tool },
                    color = if (last) Au.Text else Au.Dim,
                    fontSize = 12.5.sp,
                    lineHeight = 17.sp,
                    modifier = Modifier.padding(top = 2.dp, bottom = if (last) 0.dp else 6.dp),
                )
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun AurenReplyCard(
    line: Line,
    showActions: Boolean,
    connected: Boolean,
    tail: Boolean,
    onCopy: () -> Unit,
    onSpeak: () -> Unit,
    onRetry: (() -> Unit)?,
    onShare: () -> Unit,
) {
    var expandedSteps by remember { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var showBar by remember { mutableStateOf(false) }
    val ctx = LocalContext.current
    val shape = remember(tail) { BubbleShape(outgoing = false, tail = tail) }
    val timeLabel = remember(line.at) {
        if (line.at > 0) DateFormat.getTimeFormat(ctx).format(Date(line.at)) else ""
    }

    Column(Modifier.fillMaxWidth().padding(end = 32.dp), horizontalAlignment = Alignment.Start) {
        Box {
            Column(
                Modifier
                    .widthIn(max = 360.dp)
                    .clip(shape)
                    .background(Au.Raised)
                    .combinedClickable(
                        onClick = { showBar = !showBar },
                        onLongClick = { menu = true },
                    )
                    .padding(start = 18.dp, end = 11.dp, top = 6.dp, bottom = 5.dp),
            ) {
                if (line.steps.isNotEmpty()) {
                    Row(
                        Modifier
                            .padding(bottom = 5.dp)
                            .clip(RoundedCornerShape(8.dp))
                            .background(Au.Interactive.copy(alpha = 0.72f))
                            .clickable { expandedSteps = !expandedSteps }
                            .padding(horizontal = 8.dp, vertical = 3.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            "${line.steps.size} ${if (line.steps.size == 1) "step" else "steps"}",
                            color = Au.Muted,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Medium,
                        )
                        Spacer(Modifier.width(2.dp))
                        Icon(
                            if (expandedSteps) Icons.Filled.KeyboardArrowDown else Icons.AutoMirrored.Filled.KeyboardArrowRight,
                            null,
                            tint = Au.Muted,
                            modifier = Modifier.size(14.dp),
                        )
                    }
                    AnimatedVisibility(visible = expandedSteps) {
                        StepTimeline(
                            line.steps,
                            live = false,
                            modifier = Modifier
                                .padding(bottom = 8.dp)
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(10.dp))
                                .background(Au.Glass)
                                .padding(horizontal = 10.dp, vertical = 8.dp),
                        )
                    }
                }
                RichText(
                    line.text,
                    trailingMeta = if (timeLabel.isNotEmpty()) ({
                        Text(
                            timeLabel,
                            color = Au.TimeThem,
                            fontSize = 10.5.sp,
                            lineHeight = 13.sp,
                            style = TextStyle(fontFeatureSettings = "tnum"),
                        )
                    }) else null,
                )
            }

            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = Au.Overlay) {
                DropdownMenuItem(text = { Text("Copy", color = Au.Text) }, onClick = { menu = false; onCopy() })
                DropdownMenuItem(text = { Text("Speak aloud", color = Au.Text) }, onClick = { menu = false; onSpeak() })
                if (onRetry != null && connected) {
                    DropdownMenuItem(text = { Text("Retry", color = Au.Text) }, onClick = { menu = false; onRetry() })
                }
                DropdownMenuItem(text = { Text("Share", color = Au.Text) }, onClick = { menu = false; onShare() })
            }
        }

        AnimatedVisibility(visible = showBar) {
            Row(
                Modifier.padding(start = 8.dp, top = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                SmallActionIcon(AuIcons.Copy, "Copy", onCopy)
                SmallActionIcon(AuIcons.Speaker, "Speak aloud", onSpeak)
                if (onRetry != null && connected) {
                    SmallActionIcon(Icons.Filled.Refresh, "Retry", onRetry)
                }
                SmallActionIcon(Icons.Filled.Share, "Share", onShare)
            }
        }
    }
}

@Composable
private fun SmallActionIcon(icon: ImageVector, label: String, onClick: () -> Unit) {
    Surface(onClick = onClick, shape = CircleShape, color = Au.Interactive.copy(alpha = 0.55f), modifier = Modifier.size(32.dp)) {
        Box(contentAlignment = Alignment.Center) {
            Icon(icon, label, tint = Au.Dim, modifier = Modifier.size(15.dp))
        }
    }
}

@Composable
private fun NotePill(text: String) {
    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
        Text(
            text,
            color = Au.Dim,
            fontSize = 12.sp,
            textAlign = TextAlign.Center,
            modifier = Modifier
                .clip(RoundedCornerShape(50))
                .background(Au.Interactive.copy(alpha = 0.45f))
                .padding(horizontal = 13.dp, vertical = 6.dp),
        )
    }
}

@Composable
private fun ApprovalCard(question: String, ask: String, until: Double) {
    val haptics = LocalHapticFeedback.current
    val context = LocalContext.current
    var remaining by remember(until) { mutableLongStateOf(0L) }
    LaunchedEffect(until) {
        if (until <= 0.0) {
            remaining = 0L
            return@LaunchedEffect
        }
        while (true) {
            val left = (until - System.currentTimeMillis() / 1000.0).toLong().coerceAtLeast(0L)
            remaining = left
            if (left <= 0L) break
            delay(1000L)
        }
    }

    GlassCard(
        modifier = Modifier.padding(top = 6.dp, bottom = 4.dp),
        background = Au.Raised,
        borderTop = Au.Gold.copy(alpha = 0.45f),
        shape = RoundedCornerShape(16.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            MiniVisor(Mood.AWAITING, 0f, Modifier.size(34.dp))
            Spacer(Modifier.width(10.dp))
            Caps("Auren asks", Au.Gold, Modifier.weight(1f), size = 10)
            if (remaining > 0) {
                StatusPill("${remaining / 60}:%02d".format(remaining % 60), Au.Gold, textColor = Au.Dim)
            }
        }
        Text(
            question.ifBlank { "Go ahead?" },
            color = Au.Text,
            fontSize = 16.sp,
            lineHeight = 22.sp,
            fontWeight = FontWeight.Medium,
            modifier = Modifier.padding(top = 10.dp),
        )
        Row(
            Modifier.fillMaxWidth().padding(top = 14.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            QuietButton(
                "No",
                modifier = Modifier.weight(1f),
                minHeight = 50.dp,
            ) {
                haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                Remote.answer(false, ask)
            }
            GoldButton(
                "Yes",
                modifier = Modifier.weight(1f),
                minHeight = 50.dp,
            ) {
                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                // A question the PC sent as a fingerprint approval is approved only there: open its review.
                val alert = Alerts.approvalFor(ask)
                val review = alert?.let { Alerts.review(context, it) }
                if (review != null) context.startActivity(review) else Remote.answer(true, ask)
            }
        }
    }
}

@Composable
private fun LiveStrip(
    connected: Boolean,
    st: AurenState,
    liveSteps: List<ActivityStep>,
    talk: Talk?,
    mood: Mood,
    level: Float,
    showCompanion: Boolean,
) {
    val conversation by Remote.conversation.collectAsStateWithLifecycle()
    val caps by Remote.caps.collectAsStateWithLifecycle()
    val hasScreenCap = "screen" in caps
    val speaking by Remote.speaker.speaking.collectAsStateWithLifecycle()
    val visible = connected && (st.active || st.state == "error" || conversation || speaking || talk != null || liveSteps.isNotEmpty())
    var elapsed by remember(st.since, st.state) { mutableLongStateOf(0L) }
    LaunchedEffect(visible, st.since, st.active) {
        if (!visible || !st.active || st.since <= 0.0) {
            elapsed = 0L
            return@LaunchedEffect
        }
        while (true) {
            elapsed = ((System.currentTimeMillis() / 1000.0) - st.since).toLong().coerceAtLeast(0L)
            delay(1000L)
        }
    }

    AnimatedVisibility(visible = visible, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) {
        val lastStep = liveSteps.lastOrNull()
        val label = when {
            st.state == "error" -> st.detail.ifBlank { "Error" }
            st.state == "listening" -> st.detail.ifBlank { "Listening…" }
            st.state in setOf("thinking", "working") -> lastStep?.label?.ifBlank { st.tool.ifBlank { st.detail } }
                ?: st.tool.ifBlank { st.detail.ifBlank { "Thinking…" } }
            speaking -> "Speaking reply…"
            talk != null -> "Hearing you on this phone…"
            conversation -> "Hands-free on · listening after replies"
            st.origin == "desk" -> "At the desk · ${st.detail.ifBlank { st.state }}"
            else -> st.detail.ifBlank { st.state }
        }
        val tint = when {
            st.state == "error" -> Au.Red
            st.state == "listening" || conversation || talk != null -> Au.Holo
            else -> Au.CobaltLight
        }
        Row(
            Modifier
                .fillMaxWidth()
                .padding(top = 4.dp, bottom = 4.dp)
                .clip(RoundedCornerShape(16.dp))
                .background(Au.Glass)
                .padding(start = if (showCompanion) 6.dp else 12.dp, end = 6.dp, top = if (showCompanion) 4.dp else 8.dp, bottom = if (showCompanion) 4.dp else 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (showCompanion) {
                Visor(
                    mood,
                    level,
                    Modifier.size(54.dp),
                    framing = Framing.COMPANION,
                    blindfold = st.blindfold,
                )
                Spacer(Modifier.width(6.dp))
                Column(Modifier.weight(1f).padding(vertical = 4.dp)) {
                    Text(
                        mood.label().replaceFirstChar { it.uppercase() },
                        color = tint,
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.Medium,
                    )
                    Text(
                        label,
                        color = if (st.state == "listening") Au.Text else Au.Dim,
                        fontSize = 13.sp,
                        fontStyle = if (st.state == "listening") FontStyle.Italic else FontStyle.Normal,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(top = 1.dp),
                    )
                }
            } else {
                PulsingDot(tint, size = 8.dp)
                Spacer(Modifier.width(9.dp))
                Text(
                    label,
                    color = if (st.state == "listening") Au.Text else Au.Dim,
                    fontSize = 12.5.sp,
                    fontStyle = if (st.state == "listening") FontStyle.Italic else FontStyle.Normal,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
            }
            if (elapsed > 0 && st.active) {
                Text(
                    "%d:%02d".format(elapsed / 60, elapsed % 60),
                    color = Au.Muted,
                    fontFamily = Mono,
                    fontSize = 11.sp,
                    modifier = Modifier.padding(start = 8.dp),
                )
            }
            if (talk == null && (st.active || speaking)) {
                Surface(
                    onClick = { if (st.active) Remote.cancel() else Remote.hush() },
                    shape = RoundedCornerShape(50),
                    color = Au.Red.copy(alpha = 0.14f),
                    modifier = Modifier.padding(start = 8.dp).defaultMinSize(minHeight = 32.dp),
                ) {
                    Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp)) {
                        Caps("Stop", Au.Red, size = 10)
                    }
                }
            }
        }
    }
}

@Composable
private fun Dock(
    connected: Boolean,
    st: AurenState,
    talk: Talk?,
    level: Float,
    draft: String,
    onDraftChange: (String) -> Unit,
    onSend: (String) -> Unit,
    onLiveMode: () -> Unit,
    askMic: (() -> Unit) -> Unit,
) {
    val busy = connected && st.active && st.origin == "desk"
    val stoppable = connected && (talk != null || (st.active && st.origin != "desk") || st.state in setOf("thinking", "working"))
    val speaking by Remote.speaker.speaking.collectAsStateWithLifecycle()
    val haptics = LocalHapticFeedback.current
    val keyboard = LocalSoftwareKeyboardController.current
    val focusManager = LocalFocusManager.current
    val holdingNonHandsFree = talk != null && !talk.handsFree
    var slidingToCancel by remember(holdingNonHandsFree) { mutableStateOf(false) }
    val sendNow: () -> Unit = {
        val t = draft
        if (t.isNotBlank()) {
            haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
            keyboard?.hide()
            focusManager.clearFocus()
            onSend(t)
        }
    }

    Row(
        Modifier
            .fillMaxWidth()
            .padding(top = 6.dp, bottom = 10.dp),
        verticalAlignment = Alignment.Bottom,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (holdingNonHandsFree) {
            HoldingWaveformBar(level = level, cancelling = slidingToCancel, modifier = Modifier.weight(1f))
        } else {
            Box(
                Modifier
                    .weight(1f)
                    .heightIn(min = 48.dp)
                    .clip(RoundedCornerShape(24.dp))
                    .background(Au.Raised)
                    .padding(horizontal = 16.dp, vertical = 12.dp),
                contentAlignment = Alignment.CenterStart,
            ) {
                if (draft.isEmpty()) {
                    Text("Message Auren", color = Au.Muted, fontSize = 15.sp, maxLines = 1)
                }
                BasicTextField(
                    value = draft,
                    onValueChange = onDraftChange,
                    modifier = Modifier
                        .fillMaxWidth()
                        .onPreviewKeyEvent { ev ->
                            if (ev.type == KeyEventType.KeyDown && ev.key == Key.Enter && !ev.isShiftPressed && draft.isNotBlank()) {
                                sendNow()
                                true
                            } else false
                        },
                    textStyle = MaterialTheme.typography.bodyLarge.copy(color = Au.Text, fontSize = 15.sp, lineHeight = 20.sp),
                    maxLines = 5,
                    cursorBrush = SolidColor(Au.Accent),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { sendNow() }),
                )
            }
        }

        // Separate Live voice button beside Mic/Send (hidden while typing, holding mic, or stopping)
        AnimatedVisibility(
            visible = draft.isBlank() && !holdingNonHandsFree && !(stoppable || speaking),
            enter = fadeIn(tween(120)) + expandHorizontally(tween(120)),
            exit = fadeOut(tween(120)) + shrinkHorizontally(tween(120)),
        ) {
            val liveEnabled = connected && !busy
            Box(
                Modifier
                    .size(48.dp)
                    .clip(CircleShape)
                    .background(if (liveEnabled) Au.Interactive else Au.Interactive.copy(alpha = 0.45f))
                    .clickable(enabled = liveEnabled) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        onLiveMode()
                    }
                    .semantics {
                        role = Role.Button
                        contentDescription = "Live voice mode"
                    },
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    AuIcons.Wave,
                    null,
                    tint = if (liveEnabled) Au.Holo else Au.Faint,
                    modifier = Modifier.size(21.dp),
                )
            }
        }

        // Primary circular Stop / Send / Hold-to-Talk button in Auren cobalt blue
        if ((stoppable || speaking) && talk == null) {
            Surface(
                onClick = {
                    haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                    if (stoppable) Remote.cancel() else Remote.hush()
                },
                shape = CircleShape,
                color = Au.Red,
                modifier = Modifier.size(48.dp).semantics { contentDescription = "Stop Auren" },
            ) {
                Box(contentAlignment = Alignment.Center) {
                    Icon(AuIcons.Stop, null, tint = Color.White, modifier = Modifier.size(20.dp))
                }
            }
        } else if (draft.isNotBlank() && talk == null) {
            Surface(
                onClick = sendNow,
                enabled = true, // offline asks queue cleanly in Remote
                shape = CircleShape,
                color = Au.Accent,
                modifier = Modifier.size(48.dp).semantics { contentDescription = "Send" },
            ) {
                Box(contentAlignment = Alignment.Center) {
                    Icon(Icons.AutoMirrored.Filled.Send, null, tint = Color.White, modifier = Modifier.size(20.dp))
                }
            }
        } else {
            TalkButton(
                enabled = connected && !busy && (talk != null || !st.active),
                talk = talk,
                level = level,
                onSlideCancel = { slidingToCancel = it },
                askMic = askMic,
            )
        }
    }
}

@Composable
private fun TalkButton(
    enabled: Boolean,
    talk: Talk?,
    level: Float,
    onSlideCancel: (Boolean) -> Unit,
    askMic: (() -> Unit) -> Unit,
) {
    val on = talk != null
    val enabledNow by rememberUpdatedState(enabled)
    val talkNow by rememberUpdatedState(talk)
    val slideNow by rememberUpdatedState(onSlideCancel)
    val haptics = LocalHapticFeedback.current
    val ctx = LocalContext.current
    val density = LocalDensity.current
    val cancelThresholdPx = with(density) { 72.dp.toPx() }
    val lv by animateFloatAsState(if (on) level else 0f, tween(90), label = "lv")
    val onness by animateFloatAsState(if (on) 1f else 0f, tween(200), label = "on")

    Box(
        contentAlignment = Alignment.Center,
        modifier = Modifier
            .size(48.dp)
            .clip(CircleShape)
            .semantics {
                role = Role.Button
                contentDescription = if (on) "Send voice message" else "Hold to talk"
                stateDescription = if (on) "Listening" else "Idle"
                if (on) {
                    customActions = listOf(CustomAccessibilityAction("Cancel voice") { Remote.cancel(); true })
                }
                onClick(label = if (on) "Send" else "Talk") {
                    val t = talkNow
                    if (t != null) {
                        Remote.talkStop()
                        true
                    } else if (enabledNow) {
                        askMic { Remote.talkStart(handsFree = false) }
                        true
                    } else false
                }
            }
            .pointerInput(cancelThresholdPx) {
                awaitEachGesture {
                    val down = awaitFirstDown(requireUnconsumed = false)
                    val t = talkNow
                    if (t != null) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        Remote.talkStop()
                        return@awaitEachGesture
                    }
                    if (!enabledNow) return@awaitEachGesture
                    if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) !=
                        PackageManager.PERMISSION_GRANTED
                    ) {
                        // Do not auto-start a hold recording after the system dialog closes when the finger lifted.
                        askMic {}
                        return@awaitEachGesture
                    }
                    var mine: String? = null
                    haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                    if (Remote.talkStart(handsFree = false)) mine = Remote.talk.value?.id
                    var cancelled = false
                    var released = false
                    slideNow(false)
                    try {
                        while (true) {
                            val event = awaitPointerEvent()
                            val change = event.changes.firstOrNull { it.id == down.id } ?: event.changes.firstOrNull()
                            if (change != null) {
                                val over = down.position.x - change.position.x > cancelThresholdPx
                                if (over != cancelled) {
                                    cancelled = over
                                    slideNow(over)
                                    if (over) haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                }
                            }
                            if (change == null || !change.pressed) {
                                released = change != null
                                break
                            }
                        }
                    } finally {
                        slideNow(false)
                        if (mine != null && Remote.talk.value?.id == mine) {
                            if (released && !cancelled) Remote.talkStop() else Remote.cancel()
                        }
                    }
                }
            },
    ) {
        // Clean matte WhatsApp-inspired circular Talk button (no specular cap or neon glare)
        Canvas(Modifier.fillMaxSize()) {
            val r = size.minDimension / 2
            val fill = when {
                !enabled && !on -> Au.Interactive
                on -> lerp(Au.Accent, Au.Holo, onness)
                else -> Au.Accent
            }
            drawCircle(fill, r)
            if (on && lv > 0.05f) {
                drawCircle(Color.White.copy(alpha = 0.18f), r * (0.65f + 0.3f * lv))
            }
        }
        MicGlyph(if (enabled || on) Color.White else Au.Faint)
    }
}

@Composable
private fun HoldingWaveformBar(level: Float, cancelling: Boolean, modifier: Modifier = Modifier) {
    val clock = rememberInfiniteTransition(label = "wave")
    val phase by clock.animateFloat(0f, 1f, infiniteRepeatable(tween(900, easing = LinearEasing)), label = "p")
    val accent = if (cancelling) Au.Red else Au.Holo
    Row(
        modifier
            .height(50.dp)
            .clip(RoundedCornerShape(25.dp))
            .background(Brush.horizontalGradient(listOf(accent.copy(alpha = 0.22f), accent.copy(alpha = 0.06f))))
            .padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        PulsingDot(accent, size = 8.dp)
        Spacer(Modifier.width(10.dp))
        Canvas(Modifier.weight(1f).height(24.dp)) {
            val bars = 14
            val step = size.width / bars
            for (i in 0 until bars) {
                val wave = 0.25f + 0.75f * abs(sin((phase * 2 + i * 0.23f) * Math.PI).toFloat()) * (0.35f + 0.65f * level)
                val h = size.height * wave.coerceIn(0.18f, 1f)
                val x = i * step + step * 0.3f
                drawRoundRect(
                    color = accent,
                    topLeft = Offset(x, (size.height - h) / 2),
                    size = Size(step * 0.4f, h),
                    cornerRadius = CornerRadius(step * 0.2f),
                )
            }
        }
        Spacer(Modifier.width(10.dp))
        Text(
            if (cancelling) "Release to cancel" else "← Slide to cancel",
            color = if (cancelling) Au.Red else Au.Dim,
            fontSize = 11.5.sp,
            maxLines = 1,
        )
    }
}

@Composable
private fun MicGlyph(color: Color) {
    Canvas(Modifier.size(22.dp)) {
        val w = size.width
        val s = Stroke(w * 0.09f, cap = StrokeCap.Round)
        drawRoundRect(color, Offset(w * 0.36f, w * 0.06f), Size(w * 0.28f, w * 0.5f), CornerRadius(w * 0.14f))
        drawArc(color, 0f, 180f, false, Offset(w * 0.22f, w * 0.26f), Size(w * 0.56f, w * 0.48f), style = s)
        drawLine(color, Offset(w * 0.5f, w * 0.74f), Offset(w * 0.5f, w * 0.92f), w * 0.09f)
    }
}

@Composable
private fun PulsingDot(color: Color, size: androidx.compose.ui.unit.Dp) {
    val inf = rememberInfiniteTransition(label = "pulse")
    val alpha by inf.animateFloat(
        0.35f, 1f,
        infiniteRepeatable(tween(700, easing = LinearEasing), RepeatMode.Reverse),
        label = "a",
    )
    Canvas(Modifier.size(size)) {
        val r = this.size.minDimension / 2
        drawCircle(Brush.radialGradient(listOf(color.copy(alpha = 0.5f * alpha), Color.Transparent), center, r), r)
        drawCircle(color.copy(alpha = 0.4f + 0.6f * alpha), r * 0.55f)
    }
}

private fun copyText(ctx: Context, text: String) {
    ctx.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("Auren", text))
    Remote.say("Copied")
}

private fun shareText(ctx: Context, text: String) {
    val i = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text)
    runCatching { ctx.startActivity(Intent.createChooser(i, "Share")) }
}
