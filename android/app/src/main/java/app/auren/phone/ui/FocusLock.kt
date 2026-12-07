package app.auren.phone.ui

import android.content.Intent
import android.provider.Settings
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.auren.phone.Focus
import app.auren.phone.FocusEngine
import app.auren.phone.FocusState
import app.auren.phone.HandsService
import app.auren.phone.LinkKind
import app.auren.phone.PhoneApp
import app.auren.phone.PhoneApps
import app.auren.phone.Remote
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext

/** This phone's clock in epoch seconds, ticking on the second: countdowns read from it. */
@Composable
fun rememberPhoneNow(): Double {
    var now by remember { mutableDoubleStateOf(FocusEngine.now()) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(1_000 - System.currentTimeMillis() % 1_000 + 5)
            now = FocusEngine.now()
        }
    }
    return now
}

// --- the lock overlay (drawn by HandsService over a locked app) -------------------------------------------

/**
 * What covers a locked app: the reason, the time left, the grace bank and the only ways on: grace, going
 * home, or an emergency call. Nothing here ends the session.
 */
@Composable
fun LockOverlay(app: String, tries: Int, onNotNow: () -> Unit, onEmergency: () -> Unit) {
    val s by FocusEngine.state.collectAsState()
    val error by FocusEngine.error.collectAsState()
    val pending by FocusEngine.pending.collectAsState()
    val now = rememberPhoneNow()
    // The session this overlay shows, as drawn: a tap acts on it, not on whatever state arrived since.
    val shown = s.id
    val max = s.graceMax(now)
    var pick by remember { mutableIntStateOf(0) }
    val n = if (max == 0) 0 else (if (pick == 0) minOf(max, s.bank.perUse / 60).coerceAtLeast(1) else pick).coerceIn(1, max)

    Box(Modifier.fillMaxSize().background(Au.Night)) {
        Column(
            Modifier
                .fillMaxSize()
                .safeDrawingPadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 24.dp, vertical = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Spacer(Modifier.height(24.dp))
            IconWell(Icons.Filled.Lock, Au.Gold, size = 56.dp)
            Spacer(Modifier.height(14.dp))
            Caps("Focus Lock", Au.Gold)
            Spacer(Modifier.height(10.dp))
            Text("$app is locked for now.", color = Au.Text, fontSize = 24.sp, lineHeight = 30.sp,
                fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
            if (s.reason.isNotBlank()) {
                Spacer(Modifier.height(8.dp))
                Text("You set this time to ${s.reason.trimEnd('.')}.", color = Au.Dim, fontSize = 15.sp, lineHeight = 22.sp,
                    textAlign = TextAlign.Center)
            }
            Spacer(Modifier.height(22.dp))
            Text(Focus.clock(s.timeLeft(now)), color = Au.Text, fontSize = 48.sp, fontFamily = Mono,
                fontWeight = FontWeight.Medium, modifier = Modifier.semantics { contentDescription = Focus.spoken(s.timeLeft(now)) })
            Text("${Focus.clock(s.timeLeft(now))} left in this session", color = Au.Muted, fontSize = 13.sp)
            if (tries > 0) {
                Spacer(Modifier.height(6.dp))
                Text("${Focus.ordinal(tries)} try on $app this session.", color = Au.Muted, fontSize = 13.sp)
            }
            Spacer(Modifier.height(22.dp))
            GlassCard(Modifier.widthIn(max = 440.dp), background = Au.Raised) {
                Text("Grace bank: ${s.bank.minutes} min available", color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                Text(projectionLine(s.projection), color = Au.Dim, fontSize = 13.sp)
                Spacer(Modifier.height(14.dp))
                if (max > 0) {
                    Caps("Unlock for (1–5 min)", Au.Muted, size = 10)
                    Spacer(Modifier.height(8.dp))
                    Stepper(n, onDown = { pick = (n - 1).coerceAtLeast(1) }, onUp = { pick = (n + 1).coerceAtMost(max) },
                        canDown = n > 1, canUp = n < max, unit = "min")
                    Spacer(Modifier.height(12.dp))
                    GoldButton("Use $n ${Focus.minuteWord(n)}", Modifier.fillMaxWidth(), enabled = pending != "grace") {
                        FocusEngine.lockedLabel = app
                        FocusEngine.grace(n, shown)
                    }
                } else {
                    Text("No grace minutes left. $app unlocks when the session ends.", color = Au.Dim, fontSize = 14.sp)
                }
                error?.let {
                    Spacer(Modifier.height(10.dp))
                    Text(it, color = Au.Red, fontSize = 13.sp)
                }
            }
            Spacer(Modifier.height(18.dp))
            Row(Modifier.widthIn(max = 440.dp).fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                QuietButton("Not now", Modifier.weight(1f), onClick = onNotNow)
                QuietButton("Emergency call", Modifier.weight(1f), tint = Au.Red, borderColor = Au.Red, onClick = onEmergency)
            }
        }
    }
}

private fun projectionLine(n: Int) = "Finish this session: +$n grace ${Focus.minuteWord(n)}"

/** − n + : a number picked by steps. */
@Composable
private fun Stepper(value: Int, onDown: () -> Unit, onUp: () -> Unit, canDown: Boolean, canUp: Boolean, unit: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        StepButton("−", "Less", canDown, onDown)
        Text("$value $unit", color = Au.Text, fontSize = 18.sp, fontFamily = Mono, fontWeight = FontWeight.Medium,
            textAlign = TextAlign.Center, modifier = Modifier.widthIn(min = 96.dp))
        StepButton("+", "More", canUp, onUp)
    }
}

@Composable
private fun StepButton(sign: String, label: String, enabled: Boolean, onClick: () -> Unit) {
    Box(
        Modifier
            .size(44.dp)
            .clip(CircleShape)
            .background(if (enabled) Au.Interactive else Au.Glass)
            .clickable(enabled = enabled, role = Role.Button, onClickLabel = label, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        Text(sign, color = if (enabled) Au.Text else Au.Faint, fontSize = 22.sp, fontWeight = FontWeight.Medium)
    }
}

// --- the start sheet --------------------------------------------------------------------------------------

/** Choose a length, say why, pick the apps, start. Needs the PC: it owns the clock. */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun FocusStartSheet(onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val s by FocusEngine.state.collectAsState()
    val link by Remote.link.collectAsState()
    val error by FocusEngine.error.collectAsState()
    val pending by FocusEngine.pending.collectAsState()
    // The lock is the accessibility service's job: without Phone control on, a session would lock nothing.
    val control by HandsService.on.collectAsState()
    val now = rememberPhoneNow()
    val connected = link.kind == LinkKind.CONNECTED
    val openedWith = remember { s.id }

    // Started: the sheet's job is done; Home shows the session and its undo.
    LaunchedEffect(s.id, now) {
        if (s.running(now) && s.id != openedWith) onDismiss()
    }
    LaunchedEffect(Unit) { FocusEngine.clearError() }

    var minutes by remember { mutableIntStateOf(s.defaultMinutes.firstOrNull() ?: Focus.QUICK[0]) }
    var custom by remember { mutableStateOf(false) }
    var reason by remember { mutableStateOf("") }
    var query by remember { mutableStateOf("") }
    var chosen by remember { mutableStateOf<Set<String>?>(null) }
    val apps by produceState<List<PhoneApp>?>(null) {
        value = withContext(Dispatchers.IO) { PhoneApps.launchable(ctx) }
    }
    val exempt = FocusEngine.exempt()
    val lockable = apps?.filter { !Focus.neverLocked(it.pkg, s, exempt) && !it.finance }.orEmpty()
    LaunchedEffect(apps) {
        if (apps != null && chosen == null) chosen = s.defaultApps.filter { d -> lockable.any { it.pkg == d } }.toSet()
    }
    val picked = chosen.orEmpty()
    val shown = lockable.filter { query.isBlank() || it.name.contains(query.trim(), ignoreCase = true) || it.pkg.contains(query.trim(), ignoreCase = true) }
        .sortedByDescending { it.pkg in picked && query.isBlank() }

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
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconWell(Icons.Filled.Lock, Au.Gold)
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text("Focus Lock", color = Au.Text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
                    Text("Lock distracting apps and windows until you finish.", color = Au.Muted, fontSize = 13.sp)
                }
            }

            Section("What are you working on")
            OutlinedTextField(
                value = reason,
                onValueChange = { reason = it.take(Focus.REASON_MAX) },
                placeholder = { Text("Finish the DBMS assignment", color = Au.Faint) },
                singleLine = true,
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                textStyle = TextStyle(fontSize = 15.sp),
                shape = RoundedCornerShape(12.dp),
                colors = fieldColors(),
                modifier = Modifier.fillMaxWidth(),
            )

            Section("Length")
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Focus.QUICK.forEach { m ->
                    Choice("$m min · ${Focus.pickName(m)}", selected = !custom && minutes == m) {
                        custom = false
                        minutes = m
                    }
                }
                Choice("Custom (25+ min, 5-min steps)", selected = custom) {
                    custom = true
                }
            }
            AnimatedVisibility(custom, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) {
                Row(Modifier.padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Stepper(minutes, onDown = { minutes = Focus.step(minutes, -1) }, onUp = { minutes = Focus.step(minutes, 1) },
                        canDown = minutes > Focus.MIN_MINUTES, canUp = minutes < Focus.MAX_MINUTES, unit = "min")
                }
            }

            Section("Apps to lock", trailing = { if (picked.isNotEmpty()) Caps("${picked.size} chosen", Au.Gold, size = 10) })
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                placeholder = { Text("Search apps", color = Au.Faint) },
                leadingIcon = { Icon(Icons.Filled.Search, null, tint = Au.Muted, modifier = Modifier.size(18.dp)) },
                singleLine = true,
                textStyle = TextStyle(fontSize = 15.sp),
                shape = RoundedCornerShape(12.dp),
                colors = fieldColors(),
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            Surface(shape = RoundedCornerShape(14.dp), color = Au.Raised, modifier = Modifier.fillMaxWidth()) {
                when {
                    apps == null -> Text("Looking at your apps…", color = Au.Muted, fontSize = 13.sp, modifier = Modifier.padding(14.dp))
                    shown.isEmpty() -> Text("No app matches “${query.trim()}”.", color = Au.Muted, fontSize = 13.sp, modifier = Modifier.padding(14.dp))
                    else -> LazyColumn(Modifier.heightIn(max = 280.dp)) {
                        items(shown, key = { it.pkg }) { a ->
                            val on = a.pkg in picked
                            Row(
                                Modifier
                                    .fillMaxWidth()
                                    .toggleable(on, role = Role.Checkbox) { chosen = if (it) picked + a.pkg else picked - a.pkg }
                                    .padding(horizontal = 10.dp, vertical = 2.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Checkbox(on, onCheckedChange = null, colors = CheckboxDefaults.colors(checkedColor = Au.Gold,
                                    checkmarkColor = Au.Ink, uncheckedColor = Au.Muted), modifier = Modifier.padding(10.dp))
                                Text(a.name, color = Au.Text, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    }
                }
            }
            Spacer(Modifier.height(8.dp))
            Text("Phone, Messages, Maps, authenticators, banking apps, and Settings stay open.", color = Au.Muted, fontSize = 12.sp)

            Spacer(Modifier.height(18.dp))
            GlassCard(background = Au.Raised, padding = androidx.compose.foundation.layout.PaddingValues(14.dp)) {
                Text(projectionLine(Focus.projection(minutes, s.bank)), color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                Text("Grace bank: ${s.bank.minutes} min available", color = Au.Dim, fontSize = 13.sp)
            }

            if (!control) {
                Spacer(Modifier.height(12.dp))
                Text("Turn on Phone control in Accessibility so Auren can lock apps and tap on screen.", color = Au.Gold, fontSize = 13.sp)
                Spacer(Modifier.height(8.dp))
                QuietButton("Turn on Phone control", Modifier.fillMaxWidth()) {
                    try {
                        ctx.startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    } catch (_: Exception) {
                        ctx.startActivity(Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    }
                }
            }
            val why = when {
                !connected -> FocusEngine.NO_PC_START
                else -> error
            }
            why?.let {
                Spacer(Modifier.height(12.dp))
                Text(it, color = if (!connected) Au.Gold else Au.Red, fontSize = 13.sp)
            }
            Spacer(Modifier.height(14.dp))
            GoldButton(
                if (pending == "start") "Starting…" else "Start Focus Lock",
                Modifier.fillMaxWidth(),
                enabled = connected && control && reason.isNotBlank() && picked.isNotEmpty() && pending == null,
                minHeight = 50.dp,
            ) {
                FocusEngine.start(minutes, reason, picked.toList())
            }
            if (connected && control && (reason.isBlank() || picked.isEmpty())) {
                Spacer(Modifier.height(6.dp))
                Text(if (reason.isBlank()) "Say what you're working on to start." else "Choose at least one app to lock.",
                    color = Au.Muted, fontSize = 12.sp, modifier = Modifier.fillMaxWidth(), textAlign = TextAlign.Center)
            }
        }
    }
}

@Composable
private fun Choice(label: String, selected: Boolean, onClick: () -> Unit) {
    Box(
        Modifier
            .clip(RoundedCornerShape(50))
            .background(if (selected) Au.Gold.copy(alpha = 0.16f) else Au.Interactive)
            .clickable(role = Role.RadioButton, onClick = onClick)
            .semantics { if (selected) contentDescription = "$label, selected" }
            .padding(horizontal = 14.dp, vertical = 10.dp),
    ) {
        Text(label, color = if (selected) Au.Gold else Au.Text, fontSize = 14.sp, fontWeight = FontWeight.Medium)
    }
}

@Composable
private fun fieldColors() = OutlinedTextFieldDefaults.colors(
    focusedTextColor = Au.Text,
    unfocusedTextColor = Au.Text,
    focusedContainerColor = Au.Interactive.copy(alpha = 0.6f),
    unfocusedContainerColor = Au.Interactive.copy(alpha = 0.5f),
    focusedBorderColor = Au.Gold.copy(alpha = 0.7f),
    unfocusedBorderColor = Color.Transparent,
    cursorColor = Au.Gold,
)

// --- the session on Home ----------------------------------------------------------------------------------

/**
 * The running session on Home: time left and the reason; tap for the bank, grace and extending. The first
 * ten seconds it offers the undo instead. No way to end it.
 */
@Composable
fun FocusCard(open: Boolean, onOpen: (Boolean) -> Unit) {
    val s by FocusEngine.state.collectAsState()
    val error by FocusEngine.error.collectAsState()
    val pending by FocusEngine.pending.collectAsState()
    val now = rememberPhoneNow()
    if (!s.running(now)) return
    // The session this card shows, as drawn: a tap acts on it, not on whatever state arrived since.
    val shown = s.id
    var grace by remember { mutableStateOf(false) }
    var extend by remember { mutableStateOf(false) }
    val max = s.graceMax(now)
    var pick by remember { mutableIntStateOf(0) }
    val n = if (max == 0) 0 else (if (pick == 0) minOf(max, s.bank.perUse / 60).coerceAtLeast(1) else pick).coerceIn(1, max)

    Column(Modifier.padding(top = 6.dp, bottom = 2.dp)) {
        if (s.undoAvailable(now)) {
            UndoBar(s, now)
            Spacer(Modifier.height(6.dp))
        }
        GlassCard(
            Modifier.clickable(onClickLabel = if (open) "Hide Focus Lock details" else "Show Focus Lock details") { onOpen(!open) },
            background = Au.Raised,
            shape = RoundedCornerShape(16.dp),
            padding = androidx.compose.foundation.layout.PaddingValues(horizontal = 14.dp, vertical = 10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Filled.Lock, null, tint = Au.Gold, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(10.dp))
                Text(s.reason.ifBlank { "Focus Lock" }, color = Au.Text, fontSize = 14.sp, fontWeight = FontWeight.Medium,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                Spacer(Modifier.width(8.dp))
                if (s.inGrace(now)) Caps("grace ${Focus.clock(s.graceLeft(now))}", Au.Holo, size = 10)
                else Caps("${Focus.clock(s.timeLeft(now))} left", Au.Gold, size = 10)
            }
            AnimatedVisibility(open, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) {
                Column(Modifier.padding(top = 10.dp)) {
                    Text("${Focus.clock(s.timeLeft(now))} left in this session", color = Au.Dim, fontSize = 13.sp)
                    Text("Grace bank: ${s.bank.minutes} min available", color = Au.Dim, fontSize = 13.sp)
                    Text(projectionLine(s.projection), color = Au.Dim, fontSize = 13.sp)
                    if (s.status == "abandoned") {
                        Text("Focus Lock ended because accessibility access was turned off. No grace minutes were added.",
                            color = Au.Gold, fontSize = 13.sp)
                    }
                    Spacer(Modifier.height(10.dp))
                    if (s.inGrace(now)) {
                        Text("Locks again when grace ends.", color = Au.Muted, fontSize = 13.sp)
                        Spacer(Modifier.height(8.dp))
                        QuietButton("End grace now", enabled = pending == null) { FocusEngine.endGrace(shown) }
                    } else if (grace) {
                        if (max > 0) {
                            Caps("Unlock for (1–5 min)", Au.Muted, size = 10)
                            Spacer(Modifier.height(6.dp))
                            Stepper(n, onDown = { pick = (n - 1).coerceAtLeast(1) }, onUp = { pick = (n + 1).coerceAtMost(max) },
                                canDown = n > 1, canUp = n < max, unit = "min")
                            Spacer(Modifier.height(8.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                GoldButton("Use $n ${Focus.minuteWord(n)}", enabled = pending == null) {
                                    FocusEngine.lockedLabel = "Your apps"
                                    if (FocusEngine.grace(n, shown) == null) grace = false
                                }
                                QuietButton("Not now") { grace = false }
                            }
                        } else {
                            Text("No grace minutes left. Your apps unlock when the session ends.", color = Au.Dim, fontSize = 13.sp)
                        }
                    } else {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            QuietButton("Use grace", enabled = max > 0) { grace = true }
                            Box {
                                QuietButton("Extend", enabled = pending == null) { extend = true }
                                DropdownMenu(extend, onDismissRequest = { extend = false }, containerColor = Au.Overlay) {
                                    listOf(5, 15, 30, 60).forEach { m ->
                                        DropdownMenuItem(text = { Text("+$m min", color = Au.Text) }, onClick = {
                                            extend = false
                                            FocusEngine.extend(m, shown)
                                        })
                                    }
                                }
                            }
                        }
                    }
                    error?.let {
                        Spacer(Modifier.height(8.dp))
                        Text(it, color = Au.Red, fontSize = 13.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun UndoBar(s: FocusState, now: Double) {
    val shown = s.id        // the session this bar was drawn for
    val pending by FocusEngine.pending.collectAsState()
    val seconds = kotlin.math.ceil(s.undoLeft(now)).toInt()
    Surface(shape = RoundedCornerShape(12.dp), color = Au.Overlay, modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.padding(start = 14.dp, end = 6.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("Focus Lock started. ${seconds}s to undo.", color = Au.Text, fontSize = 14.sp, modifier = Modifier.weight(1f))
            QuietButton("Undo", enabled = pending != "undo", tint = Au.Gold, borderColor = Au.Gold, minHeight = 40.dp) {
                FocusEngine.undo(shown)
            }
        }
    }
}
