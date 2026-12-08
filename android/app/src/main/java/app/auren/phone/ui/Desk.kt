package app.auren.phone.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AssistChip
import androidx.compose.material3.AssistChipDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.JobItem
import app.auren.phone.LinkKind
import app.auren.phone.MemoryFact
import app.auren.phone.Remote
import app.auren.phone.ReminderItem
import app.auren.phone.RoutineItem

private val MEMORY_TOGGLE_LABELS = listOf(
    "memory.extract" to ("Auto-extract memories" to "Learns facts & preferences from new turns"),
    "proactive.briefing" to ("Daily briefings" to "Morning/return summaries at your desk"),
    "proactive.interrupts" to ("Proactive alerts" to "Speaks finished jobs, battery & updates"),
    "proactive.heartbeat" to ("Ambient check-ins" to "Occasional gentle follow-ups on open loops"),
)

/**
 * PC Desk Hub: read-only PC status (Brain, effective Safety, Blindfold), quick desk actions,
 * active coding agents/jobs, upcoming reminders, saved routines, and guarded Memory controls.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun DeskScreen(onBack: () -> Unit, onAskInChat: (String) -> Unit, onRunRoutine: (RoutineItem) -> Unit) {
    val link by Remote.link.collectAsStateWithLifecycle()
    val st by Remote.state.collectAsStateWithLifecycle()
    val pc by Remote.pcFlow.collectAsStateWithLifecycle()
    val caps by Remote.caps.collectAsStateWithLifecycle()
    val desk by Remote.desk.collectAsStateWithLifecycle()
    val loading by Remote.deskLoading.collectAsStateWithLifecycle()
    val haptics = LocalHapticFeedback.current
    val connected = link.kind == LinkKind.CONNECTED
    val hasDeskCap = "desk" in caps

    var memoryTab by remember { mutableStateOf(0) } // 0 = Core, 1 = Recent

    LaunchedEffect(connected, hasDeskCap) {
        if (connected && hasDeskCap) Remote.refreshDesk()
    }

    val viewState = if (st.state != "off" || st.safety.isNotEmpty() || st.mode.isNotEmpty()) st else (desk?.state ?: st)
    val effectiveSafety = if (viewState.blindfold) "never (Blindfold)" else viewState.safety.ifBlank { "—" }

    Column(Modifier.fillMaxSize()) {
        // Clean flat matte top bar matching Home
        Column(Modifier.fillMaxWidth().background(Au.Glass)) {
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 4.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onBack) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Au.Text)
                }
                Column(Modifier.weight(1f).padding(start = 4.dp)) {
                    Text("Desk Hub", color = Au.Text, fontSize = 16.5.sp, fontWeight = FontWeight.Medium)
                    Text(
                        (pc?.name ?: "PC") + if (connected) " · ${link.via}" else " · Offline",
                        color = Au.Muted,
                        fontSize = 12.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                if (loading) {
                    CircularProgressIndicator(Modifier.size(18.dp).padding(end = 4.dp), color = Au.Accent, strokeWidth = 2.dp)
                    Spacer(Modifier.width(8.dp))
                }
                IconButton(
                    onClick = { Remote.refreshDesk() },
                    enabled = connected && hasDeskCap && !loading,
                ) {
                    Icon(Icons.Filled.Refresh, "Refresh desk", tint = if (connected && hasDeskCap) Au.Text else Au.Faint)
                }
            }
            HorizontalDivider(thickness = 0.5.dp, color = Au.Edge)
        }

        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            // 1. Live PC overview card
            item {
                GlassCard(
                    background = Au.Raised,
                    borderTop = if (viewState.blindfold) Au.Holo.copy(alpha = 0.65f) else Au.EdgeBright,
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        // the PC's Auren, live: the same face the desktop is making right now
                        MiniVisor(
                            moodOf(viewState.state, viewState.awaiting, connected),
                            0f,
                            Modifier.size(52.dp).padding(end = 6.dp),
                            blindfold = viewState.blindfold,
                        )
                        StatusPill(
                            label = if (connected) viewState.state.ifBlank { "idle" } else "offline",
                            dotColor = when {
                                !connected -> Au.Faint
                                viewState.awaiting || viewState.state == "speaking" -> Au.Gold
                                viewState.state == "listening" -> Au.Holo
                                viewState.state == "error" -> Au.Red
                                else -> Au.Green
                            },
                        )
                        Spacer(Modifier.weight(1f))
                        if (viewState.blindfold) {
                            StatusPill(
                                label = "Blindfold",
                                dotColor = Au.Holo,
                                fill = Au.Holo.copy(alpha = 0.14f),
                                border = Au.Holo.copy(alpha = 0.45f),
                            )
                        }
                    }
                    Spacer(Modifier.height(12.dp))
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        StatBlock("Brain", brainBadgeLabel(viewState), Modifier.weight(1f))
                        StatBlock("Safety", effectiveSafety, Modifier.weight(1f))
                        StatBlock("Memory", if (viewState.memoryEnabled) "On" else "Off", Modifier.weight(1f))
                    }
                    if (viewState.proactivePaused.isNotBlank()) {
                        Text(
                            viewState.proactivePaused,
                            color = Au.Gold,
                            fontSize = 12.sp,
                            modifier = Modifier.padding(top = 10.dp),
                        )
                    }
                }
            }

            // 2. Quick desk commands (runs via normal safe phone turn)
            item {
                Section("Quick desk triggers")
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    DeskChip("Brief me", AuIcons.Spark, enabled = connected) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        onAskInChat("Brief me")
                    }
                    DeskChip("Get PC screenshot", AuIcons.Terminal, enabled = connected) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        onAskInChat("Take a screenshot and send it to my phone")
                    }
                    DeskChip("Play / Pause media", Icons.Filled.PlayArrow, enabled = connected) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        onAskInChat("Toggle media play or pause")
                    }
                    DeskChip("Check active windows", Icons.Filled.Lock, enabled = connected) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        onAskInChat("What windows and jobs are open right now?")
                    }
                }
            }

            if (!hasDeskCap) {
                item {
                    GlassCard {
                        Text(
                            if (connected) "Your PC is on an older Auren build without Desk snapshots. Quick triggers above still work."
                            else "Connect to your PC to inspect active jobs, reminders, routines, and memory.",
                            color = Au.Dim,
                            fontSize = 13.sp,
                            lineHeight = 19.sp,
                        )
                    }
                }
                return@LazyColumn
            }

            val snap = desk
            if (snap == null) {
                item {
                    GlassCard {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            CircularProgressIndicator(Modifier.size(16.dp), color = Au.Gold, strokeWidth = 2.dp)
                            Spacer(Modifier.width(12.dp))
                            Text("Loading PC snapshot…", color = Au.Dim, fontSize = 13.sp)
                        }
                    }
                }
                return@LazyColumn
            }

            // 3. Active & recent coding agents / jobs
            item {
                Section(
                    "Coding agents & jobs",
                    trailing = {
                        Caps(
                            if (!snap.jobsAvailable) "herdr off" else "${snap.jobs.size}",
                            Au.Muted,
                            size = 10,
                        )
                    },
                )
            }
            if (!snap.jobsAvailable) {
                item {
                    GlassCard {
                        Text("herdr isn't running or has no reported agent workspace right now.", color = Au.Muted, fontSize = 13.sp)
                    }
                }
            } else if (snap.jobs.isEmpty()) {
                item {
                    GlassCard {
                        Text("No active or recent Auren jobs.", color = Au.Muted, fontSize = 13.sp)
                    }
                }
            } else {
                items(snap.jobs, key = { "job-${it.name}-${it.startedAt}" }) { job ->
                    JobCard(job, enabled = connected) {
                        onAskInChat("Check on job \"${job.name}\" and tell me its status.")
                    }
                }
            }

            // 4. Upcoming reminders
            item {
                Section("Upcoming reminders", trailing = { Caps("${snap.reminders.size}", Au.Muted, size = 10) })
            }
            if (snap.reminders.isEmpty()) {
                item {
                    GlassCard {
                        Text("No due reminders scheduled.", color = Au.Muted, fontSize = 13.sp)
                    }
                }
            } else {
                items(snap.reminders, key = { "rem-${it.id}" }) { rem ->
                    ReminderCard(rem)
                }
            }

            // 5. Saved Routines
            if ("routines" in caps) {
                item {
                    Section("Routines", trailing = { Caps("${snap.routines.size}", Au.Muted, size = 10) })
                }
                if (snap.routines.isEmpty()) {
                    item {
                        GlassCard {
                            Text("Add markdown workflows in ~/.config/auren/routines/ on your PC to run them with one tap.",
                                color = Au.Muted, fontSize = 13.sp, lineHeight = 18.sp)
                        }
                    }
                } else {
                    items(snap.routines, key = { "rt-${it.id}" }) { routine ->
                        RoutineCard(routine, enabled = connected && !viewState.blindfold) {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            onRunRoutine(routine)
                        }
                    }
                }
            }

            // 6. Memory (guarded; never exposes secrets)
            if ("memory" in caps) {
                item {
                    Section(
                        "Memory",
                        trailing = {
                            if (snap.memory.enabled) Caps("${snap.memory.facts} ${if (snap.memory.facts == 1) "fact" else "facts"} · ${snap.memory.auto} auto", Au.Muted, size = 10)
                        },
                    )
                }
                val mem = snap.memory
                if (!mem.available) {
                    item {
                        GlassCard {
                            Text("Memory is currently unavailable on macOS.", color = Au.Muted, fontSize = 13.sp)
                        }
                    }
                } else if (!mem.enabled) {
                    item {
                        GlassCard {
                            Text("Memory is turned off on the PC. Turn it on from the bar panel or with `auren memory on`.",
                                color = Au.Muted, fontSize = 13.sp, lineHeight = 18.sp)
                        }
                    }
                } else {
                    // Toggles
                    item {
                        GlassCard {
                            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                MEMORY_TOGGLE_LABELS.forEach { (key, copy) ->
                                    val on = mem.toggles[key] ?: false
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Column(Modifier.weight(1f).padding(end = 10.dp)) {
                                            Text(copy.first, color = Au.Text, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                                            Text(copy.second, color = Au.Muted, fontSize = 12.sp)
                                        }
                                        Switch(
                                            checked = on,
                                            enabled = connected,
                                            onCheckedChange = {
                                                haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                                Remote.toggleMemory(key, it)
                                            },
                                            colors = auSwitchColors(),
                                        )
                                    }
                                }
                            }
                        }
                    }

                    // Core vs Recent switcher
                    item {
                        Row(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            FilterPill("Core (${mem.core.size})", selected = memoryTab == 0) { memoryTab = 0 }
                            FilterPill("Recent auto (${mem.recent.size})", selected = memoryTab == 1) { memoryTab = 1 }
                        }
                    }

                    val shownFacts = if (memoryTab == 0) mem.core else mem.recent
                    if (shownFacts.isEmpty()) {
                        item {
                            GlassCard {
                                Text(
                                    if (memoryTab == 0) "No core facts saved yet." else "No recent auto-extracted facts yet.",
                                    color = Au.Muted,
                                    fontSize = 13.sp,
                                )
                            }
                        }
                    } else {
                        items(shownFacts, key = { "mem-$memoryTab-${it.id}" }) { fact ->
                            MemoryFactCard(
                                fact = fact,
                                enabled = connected,
                                onPin = { Remote.pinFact(fact.id, !fact.pinned) },
                                onDelete = { Remote.deleteFact(fact.id) },
                            )
                        }
                    }
                }
            }

            item { Spacer(Modifier.height(24.dp)) }
        }
    }
}

@Composable
private fun StatBlock(label: String, value: String, modifier: Modifier = Modifier) {
    Column(
        modifier
            .clip(RoundedCornerShape(16.dp))
            .background(Au.Abyss.copy(alpha = 0.45f))
            .padding(horizontal = 12.dp, vertical = 10.dp),
    ) {
        Caps(label, Au.Muted, size = 9)
        Text(
            value,
            color = Au.Text,
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 3.dp),
        )
    }
}

@Composable
private fun DeskChip(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector, enabled: Boolean, onClick: () -> Unit) {
    AssistChip(
        onClick = onClick,
        enabled = enabled,
        label = { Text(label, color = if (enabled) Au.Text else Au.Faint, fontSize = 13.sp) },
        leadingIcon = { Icon(icon, null, tint = if (enabled) Au.Gold else Au.Faint, modifier = Modifier.size(16.dp)) },
        shape = RoundedCornerShape(50),
        colors = AssistChipDefaults.assistChipColors(containerColor = if (enabled) Au.Interactive.copy(alpha = 0.75f) else Au.Glass.copy(alpha = 0.5f)),
        border = null,
    )
}

@Composable
private fun JobCard(job: JobItem, enabled: Boolean, onAsk: () -> Unit) {
    val dot = when (job.status.lowercase()) {
        "working", "running" -> Au.Holo
        "blocked", "failed", "error" -> Au.Red
        "done", "idle" -> Au.Green
        else -> Au.Gold
    }
    GlassCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f).padding(end = 8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(8.dp).clip(CircleShape).background(dot))
                    Spacer(Modifier.width(8.dp))
                    Text(job.name, color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                Text(
                    buildString {
                        append(job.kind.ifBlank { "job" })
                        append(" · ")
                        append(job.status.ifBlank { "unknown" })
                        if (job.folder.isNotBlank()) append(" · ${job.folder}")
                    },
                    color = Au.Muted,
                    fontSize = 12.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(top = 3.dp),
                )
            }
            QuietButton("Ask", enabled = enabled, minHeight = 36.dp, onClick = onAsk)
        }
    }
}

@Composable
private fun ReminderCard(rem: ReminderItem) {
    GlassCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Filled.Notifications, null, tint = Au.Gold, modifier = Modifier.size(18.dp))
            Column(Modifier.weight(1f).padding(start = 10.dp)) {
                Text(rem.text, color = Au.Text, fontSize = 14.5.sp)
                Text(
                    rem.due.replace("T", " "),
                    color = Au.Muted,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 11.5.sp,
                    modifier = Modifier.padding(top = 3.dp),
                )
            }
        }
    }
}

@Composable
private fun RoutineCard(routine: RoutineItem, enabled: Boolean, onRun: () -> Unit) {
    GlassCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f).padding(end = 10.dp)) {
                Text(routine.title, color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                if (routine.summary.isNotBlank()) {
                    Text(routine.summary, color = Au.Dim, fontSize = 12.5.sp, maxLines = 2, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(top = 2.dp))
                }
            }
            GoldButton("Run", enabled = enabled, minHeight = 36.dp, onClick = onRun)
        }
    }
}

@Composable
private fun MemoryFactCard(fact: MemoryFact, enabled: Boolean, onPin: () -> Unit, onDelete: () -> Unit) {
    GlassCard {
        Row(verticalAlignment = Alignment.Top) {
            Column(Modifier.weight(1f)) {
                Text(fact.text, color = Au.Text, fontSize = 14.sp, lineHeight = 20.sp)
                Row(
                    Modifier.padding(top = 6.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Caps(fact.file.removeSuffix(".md"), Au.CobaltLight, size = 9)
                    if (fact.pinned) Caps("pinned", Au.Gold, size = 9)
                    if (fact.aged) Caps("aged", Au.Muted, size = 9)
                    else if (!fact.inPrompt && fact.file == "core.md") Caps("archived", Au.Muted, size = 9)
                }
            }
            IconButton(onClick = onPin, enabled = enabled, modifier = Modifier.size(36.dp)) {
                Icon(
                    AuIcons.Pin,
                    if (fact.pinned) "Unpin fact" else "Pin fact",
                    tint = if (fact.pinned) Au.Gold else Au.Muted,
                    modifier = Modifier.size(18.dp),
                )
            }
            IconButton(onClick = onDelete, enabled = enabled, modifier = Modifier.size(36.dp)) {
                Icon(Icons.Filled.Delete, "Forget fact", tint = Au.Red.copy(alpha = 0.85f), modifier = Modifier.size(18.dp))
            }
        }
    }
}

@Composable
internal fun FilterPill(label: String, selected: Boolean, onClick: () -> Unit) {
    val bg = if (selected) Au.Gold.copy(alpha = 0.16f) else Au.Interactive.copy(alpha = 0.6f)
    val border = if (selected) Au.Gold.copy(alpha = 0.6f) else Color.Transparent
    val text = if (selected) Au.Gold else Au.Dim
    androidx.compose.material3.Surface(
        onClick = onClick,
        shape = RoundedCornerShape(50),
        color = bg,
        border = BorderStroke(1.dp, border),
    ) {
        Text(
            label,
            color = text,
            fontSize = 12.5.sp,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 7.dp),
        )
    }
}
