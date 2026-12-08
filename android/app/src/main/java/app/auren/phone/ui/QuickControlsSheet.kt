package app.auren.phone.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuAnchorType
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import kotlinx.coroutines.delay
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.AurenState
import app.auren.phone.LinkKind
import app.auren.phone.Remote
import app.auren.phone.VoiceStatus
import app.auren.phone.Voices
import app.auren.phone.codexName

internal class Pick(val value: String, val label: String, val tip: String)

internal val CLAUDE_EFFORTS = listOf(
    Pick("low", "Low", "Fastest; fine for most requests (the default)"),
    Pick("medium", "Medium", "A bit more care, a bit slower"),
    Pick("high", "High", "Harder requests; noticeably slower"),
    Pick("xhigh", "XHigh", "Much slower; uses more of the Claude allowance"),
    Pick("max", "Max", "Slowest and most expensive"),
)

internal val CODEX_EFFORTS = listOf(
    Pick("minimal", "Minimal", "Fastest; barely thinks"),
    Pick("low", "Low", "Quick; fine for most requests (the default)"),
    Pick("medium", "Medium", "A bit more care, a bit slower"),
    Pick("high", "High", "Harder requests; noticeably slower"),
    Pick("xhigh", "XHigh", "Much slower; uses more of the ChatGPT allowance"),
)

fun brainBadgeLabel(st: AurenState): String {
    if (st.mode.isEmpty()) return "Controls"
    val model = if (st.codexAnswers) "Codex" else "Haiku"
    val effort = if (st.codexAnswers) st.codexEffort else st.effort
    return if (effort.isNotBlank()) "$model · $effort" else model
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun QuickControlsSheet(
    onDismiss: () -> Unit,
    onOpenDesk: () -> Unit,
    onOpenSettings: () -> Unit,
) {
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val link by Remote.link.collectAsStateWithLifecycle()
    val st by Remote.state.collectAsStateWithLifecycle()
    val readAloud by Remote.readAloud.collectAsStateWithLifecycle()
    val connected = link.kind == LinkKind.CONNECTED
    val haptics = LocalHapticFeedback.current

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
        containerColor = Au.Overlay,
        contentColor = Au.Text,
        scrimColor = Au.Abyss.copy(alpha = 0.72f),
        shape = RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp),
        dragHandle = {
            Box(
                Modifier
                    .padding(top = 10.dp, bottom = 6.dp)
                    .size(width = 36.dp, height = 4.dp)
                    .clip(RoundedCornerShape(50))
                    .background(Au.Muted.copy(alpha = 0.45f)),
            )
        },
    ) {
        Column(
            Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp)
                .padding(bottom = 24.dp),
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Quick Controls", color = Au.Text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
                    Text(
                        if (connected) "Live settings on this phone & PC" else "PC offline — voice stays local",
                        color = Au.Muted,
                        fontSize = 12.sp,
                        modifier = Modifier.padding(top = 2.dp),
                    )
                }
                if (st.blindfold) {
                    StatusPill("Blindfold", Au.Holo, fill = Au.Holo.copy(alpha = 0.12f), border = Au.Holo.copy(alpha = 0.45f))
                }
            }

            Section("Phone audio")
            GlassCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f).padding(end = 12.dp)) {
                        Text("Read replies aloud", color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                        Text(
                            "Speak answers on this phone. PC stays silent for phone turns.",
                            color = Au.Dim,
                            fontSize = 12.5.sp,
                            lineHeight = 17.sp,
                            modifier = Modifier.padding(top = 2.dp),
                        )
                    }
                    Switch(
                        checked = readAloud,
                        onCheckedChange = {
                            haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                            Remote.setReadAloud(it)
                        },
                        colors = auSwitchColors(),
                    )
                }
            }

            Section("Voice")
            VoicePickerCard(readAloud)

            Section("Brain")
            BrainPickerCard(connected)

            Section("Session & navigation")
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                QuietButton(
                    "Fresh start",
                    Modifier.weight(1f),
                    enabled = connected,
                    tint = Au.Text,
                ) {
                    haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                    Remote.forget()
                    onDismiss()
                }
                QuietButton(
                    "Desk Hub",
                    Modifier.weight(1f),
                ) {
                    onDismiss()
                    onOpenDesk()
                }
            }
            Spacer(Modifier.height(8.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                QuietButton(
                    "All Settings",
                    Modifier.weight(1f),
                ) {
                    onDismiss()
                    onOpenSettings()
                }
            }
        }
    }
}

@Composable
internal fun VoicePickerCard(readAloud: Boolean) {
    val st by Remote.state.collectAsStateWithLifecycle()
    val pending by Remote.pendingVoice.collectAsStateWithLifecycle()
    val status by Remote.speaker.status.collectAsStateWithLifecycle()
    val chosen = Voices.shown(st.voiceName, pending)
    val haptics = LocalHapticFeedback.current

    GlassCard {
        Text(
            "Shared across your desk and phone.",
            color = Au.Dim,
            fontSize = 13.sp,
            lineHeight = 18.sp,
            modifier = Modifier.padding(bottom = 10.dp),
        )
        Column(Modifier.selectableGroup(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Voices.ALL.forEach { v ->
                val on = v == chosen
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(16.dp))
                        .background(if (on) Au.Gold.copy(alpha = 0.12f) else Au.Interactive.copy(alpha = 0.45f))
                        .then(if (on) Modifier.border(1.dp, Au.Gold.copy(alpha = 0.55f), RoundedCornerShape(16.dp)) else Modifier)
                        .selectable(selected = on, role = Role.RadioButton) {
                            haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                            Remote.setVoice(v.name)
                        }
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (on) GlowDot(Au.Gold, size = 14.dp)
                    else Box(Modifier.padding(2.dp).size(10.dp).clip(CircleShape).background(Au.EdgeBright))
                    Column(Modifier.weight(1f).padding(start = 12.dp)) {
                        Text(v.name, color = if (on) Au.Text else Au.Dim, fontSize = 15.sp, fontWeight = if (on) FontWeight.Medium else FontWeight.Normal)
                        Text(v.blurb, color = Au.Muted, fontSize = 12.sp)
                    }
                    if (on && pending != null) Caps("Switching", Au.Gold, size = 9)
                }
            }
        }
        VoiceStatusLine(status, readAloud)
    }
}

@Composable
internal fun VoiceStatusLine(status: VoiceStatus, readAloud: Boolean) {
    val small = Modifier.padding(top = 12.dp)
    fun mb(n: Long) = "%.0f".format(n / 1e6)
    when (status) {
        is VoiceStatus.Ready -> Text("Phonon voice ready on this phone.", color = Au.Green, fontSize = 12.sp, modifier = small)
        is VoiceStatus.Loading -> Text("Loading voice model…", color = Au.Muted, fontSize = 12.sp, modifier = small)
        is VoiceStatus.Downloading -> Column(small) {
            LinearProgressIndicator(
                progress = { if (status.total > 0) status.done.toFloat() / status.total else 0f },
                modifier = Modifier.fillMaxWidth(),
                color = Au.Gold,
                trackColor = Au.Raised,
                drawStopIndicator = {},
            )
            Text(
                "Downloading voice (${mb(status.done)} / ${mb(status.total)} MB). Using phone TTS meanwhile.",
                color = Au.Muted,
                fontSize = 12.sp,
                lineHeight = 16.sp,
                modifier = Modifier.padding(top = 6.dp),
            )
        }
        is VoiceStatus.Missing -> Row(small, verticalAlignment = Alignment.CenterVertically) {
            Text(
                if (readAloud) "Preparing voice model…"
                else "Download Phonon (${mb(Voices.FILES.sumOf { it.size })} MB) for Auren's native voices.",
                color = Au.Muted,
                fontSize = 12.sp,
                lineHeight = 16.sp,
                modifier = Modifier.weight(1f),
            )
            if (!readAloud) QuietButton("Download", Modifier.padding(start = 8.dp), minHeight = 36.dp) { Remote.speaker.prepare() }
        }
        is VoiceStatus.Failed -> Row(small, verticalAlignment = Alignment.CenterVertically) {
            Text(
                "Voice setup failed (${status.why}). Using phone TTS.",
                color = Au.Muted,
                fontSize = 12.sp,
                lineHeight = 16.sp,
                modifier = Modifier.weight(1f),
            )
            QuietButton("Retry", Modifier.padding(start = 8.dp), minHeight = 36.dp) { Remote.speaker.prepare() }
        }
        is VoiceStatus.Unsupported -> Text(
            "Using phone TTS (${status.why}).",
            color = Au.Muted,
            fontSize = 12.sp,
            lineHeight = 16.sp,
            modifier = small,
        )
    }
}

@Composable
internal fun BrainPickerCard(connected: Boolean) {
    val st by Remote.state.collectAsStateWithLifecycle()
    val pc by Remote.pcFlow.collectAsStateWithLifecycle()
    val pending by Remote.pendingSettings.collectAsStateWithLifecycle()
    val haptics = LocalHapticFeedback.current
    val pcName = pc?.name ?: "PC"
    var requestedBrain by remember { mutableStateOf<String?>(null) }
    var requestedEffort by remember { mutableStateOf<Pair<String, String>?>(null) }
    var confirmedBrain by remember { mutableStateOf<String?>(null) }
    var confirmedEffort by remember { mutableStateOf<Pair<String, String>?>(null) }

    LaunchedEffect(connected, pending, st.mode, st.effort, st.codexEffort, st.codexAnswers) {
        val b = requestedBrain
        if (b != null && "brain" !in pending && connected && st.mode == b) {
            confirmedBrain = "Applied on $pcName"
            requestedBrain = null
        } else if (b != null && !connected) {
            confirmedBrain = "Change unconfirmed"
        }
        val e = requestedEffort
        if (e != null) {
            val (reqKey, reqVal) = e
            val actualForKey = if (reqKey == "codex-effort") st.codexEffort else st.effort
            if (reqKey !in pending && connected && actualForKey == reqVal) {
                confirmedEffort = reqKey to "Applied on $pcName"
                requestedEffort = null
            } else if (!connected) {
                confirmedEffort = reqKey to "Change unconfirmed"
            }
        }
    }
    LaunchedEffect(confirmedBrain) {
        if (confirmedBrain != null && connected) {
            delay(3000L)
            confirmedBrain = null
        }
    }
    LaunchedEffect(confirmedEffort) {
        if (confirmedEffort != null && connected) {
            delay(3000L)
            confirmedEffort = null
        }
    }

    GlassCard {
        if (st.mode.isEmpty()) {
            Text(
                if (connected) "Update Auren on the PC to choose who answers from this phone."
                else "Connect to the PC to view or switch who answers.",
                color = Au.Dim,
                fontSize = 13.sp,
                lineHeight = 18.sp,
            )
        } else {
            val name = codexName(st.codexModel)
            val modes = listOf(
                Pick("auto", "Auto", "Claude Haiku; Codex when Claude's limit is hit"),
                Pick("claude", "Claude", "Claude Haiku only"),
                Pick("codex", "Codex", (if (name.isNotEmpty()) "$name via Codex" else "Codex") + " (saves Claude's allowance)"),
            )
            val codex = st.codexAnswers
            val effortName = if (codex) "codex-effort" else "effort"
            val effort = if (codex) st.codexEffort else st.effort
            val now = when {
                st.mode == "codex" -> if (name.isNotEmpty()) "Codex ($name)" else "Codex"
                st.mode == "claude" -> "Claude Haiku only"
                st.brain == "codex" -> "Codex for now (Claude's limit)"
                else -> "Claude Haiku"
            } + if (effort.isNotEmpty()) ", $effort effort" else ""

            val mode = pending["brain"] ?: st.mode
            SettingTitle("Who answers", pending["brain"] != null, statusNote = confirmedBrain)
            BrainSegments(modes, mode, connected) {
                haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                requestedBrain = it
                confirmedBrain = null
                Remote.setSetting("brain", it)
            }
            Text(
                modes.firstOrNull { it.value == mode }?.tip.orEmpty(),
                color = Au.Dim,
                fontSize = 12.5.sp,
                lineHeight = 17.sp,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 8.dp),
            )
            Text("Active: $now", color = Au.Muted, fontSize = 12.sp, lineHeight = 16.sp, modifier = Modifier.padding(top = 2.dp))

            SettingTitle(
                if (codex) "Codex effort" else "Claude effort",
                pending[effortName] != null,
                Modifier.padding(top = 16.dp),
                statusNote = confirmedEffort?.takeIf { it.first == effortName }?.second,
            )
            EffortDropdown(if (codex) CODEX_EFFORTS else CLAUDE_EFFORTS, pending[effortName] ?: effort, connected) {
                requestedEffort = effortName to it
                confirmedEffort = null
                Remote.setSetting(effortName, it)
            }
            Text(
                when {
                    st.mode == "codex" -> "Codex only: Claude isn't used. Higher thinks harder."
                    codex -> "Codex answers until Claude's limit resets. Higher thinks harder."
                    else -> "Higher thinks harder but answers slower. Changing starts a fresh session."
                },
                color = Au.Muted,
                fontSize = 12.sp,
                lineHeight = 16.sp,
                modifier = Modifier.padding(top = 6.dp),
            )
        }
    }
}

@Composable
internal fun SettingTitle(text: String, switching: Boolean, modifier: Modifier = Modifier, statusNote: String? = null) {
    Row(modifier.fillMaxWidth().padding(bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Caps(text, Au.Muted, Modifier.weight(1f), size = 10)
        if (switching) {
            CircularProgressIndicator(Modifier.size(11.dp), color = Au.Gold, strokeWidth = 1.5.dp, trackColor = Au.Edge)
            Caps("Switching…", Au.Gold, Modifier.padding(start = 6.dp), size = 9)
        } else if (!statusNote.isNullOrBlank()) {
            Caps(
                statusNote,
                if (statusNote.startsWith("Applied")) Au.Green else Au.Gold,
                Modifier.padding(start = 6.dp),
                size = 9,
            )
        }
    }
}

@Composable
internal fun BrainSegments(options: List<Pick>, chosen: String, enabled: Boolean, onPick: (String) -> Unit) {
    val colors = SegmentedButtonDefaults.colors(
        activeContainerColor = Au.Gold.copy(alpha = 0.16f),
        activeContentColor = Au.Gold,
        activeBorderColor = Au.Gold.copy(alpha = 0.7f),
        inactiveContainerColor = Au.Interactive.copy(alpha = 0.5f),
        inactiveContentColor = Au.Dim,
        inactiveBorderColor = Au.Specular,
        disabledActiveContainerColor = Au.Raised,
        disabledActiveContentColor = Au.Dim,
        disabledActiveBorderColor = Au.Edge,
        disabledInactiveContainerColor = Au.Glass,
        disabledInactiveContentColor = Au.Faint,
        disabledInactiveBorderColor = Au.Edge,
    )
    SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
        options.forEachIndexed { i, p ->
            SegmentedButton(
                selected = p.value == chosen,
                onClick = { onPick(p.value) },
                shape = SegmentedButtonDefaults.itemShape(index = i, count = options.size),
                enabled = enabled,
                colors = colors,
                icon = {},
                label = { Text(p.label, fontSize = 13.5.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) },
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun EffortDropdown(options: List<Pick>, chosen: String, enabled: Boolean, onPick: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val shown = open && enabled
    ExposedDropdownMenuBox(expanded = shown, onExpandedChange = { if (enabled) open = it }) {
        OutlinedTextField(
            value = options.firstOrNull { it.value == chosen }?.label ?: chosen.ifEmpty { "—" },
            onValueChange = {},
            readOnly = true,
            enabled = enabled,
            singleLine = true,
            textStyle = TextStyle(fontSize = 15.sp),
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = shown) },
            shape = RoundedCornerShape(12.dp),
            colors = OutlinedTextFieldDefaults.colors(
                focusedTextColor = Au.Text,
                unfocusedTextColor = Au.Text,
                disabledTextColor = Au.Dim,
                focusedContainerColor = Au.Interactive.copy(alpha = 0.6f),
                unfocusedContainerColor = Au.Interactive.copy(alpha = 0.5f),
                disabledContainerColor = Au.Glass,
                focusedBorderColor = Au.Gold.copy(alpha = 0.7f),
                unfocusedBorderColor = Color.Transparent,
                disabledBorderColor = Color.Transparent,
                focusedTrailingIconColor = Au.Gold,
                unfocusedTrailingIconColor = Au.Dim,
                disabledTrailingIconColor = Au.Faint,
                cursorColor = Au.Gold,
            ),
            modifier = Modifier.menuAnchor(ExposedDropdownMenuAnchorType.PrimaryNotEditable, enabled).fillMaxWidth(),
        )
        ExposedDropdownMenu(
            expanded = shown,
            onDismissRequest = { open = false },
            containerColor = Au.Overlay,
            shape = RoundedCornerShape(18.dp),
            border = BorderStroke(1.dp, Au.Specular),
        ) {
            options.forEach { p ->
                val on = p.value == chosen
                DropdownMenuItem(
                    text = {
                        Column {
                            Text(p.label, color = if (on) Au.Gold else Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                            Text(p.tip, color = Au.Dim, fontSize = 12.sp, lineHeight = 16.sp)
                        }
                    },
                    onClick = {
                        open = false
                        onPick(p.value)
                    },
                    trailingIcon = { if (on) Icon(Icons.Filled.Check, null, tint = Au.Gold) },
                    contentPadding = ExposedDropdownMenuDefaults.ItemContentPadding,
                )
            }
        }
    }
}
