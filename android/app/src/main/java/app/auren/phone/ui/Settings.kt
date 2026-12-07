package app.auren.phone.ui

import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.LinkKind
import app.auren.phone.Release
import app.auren.phone.Remote
import app.auren.phone.UpdateStatus
import app.auren.phone.Updates
import app.auren.phone.pathOf

@Composable
fun SettingsScreen(onBack: () -> Unit, onUnpaired: () -> Unit) {
    val link by Remote.link.collectAsStateWithLifecycle()
    val readAloud by Remote.readAloud.collectAsStateWithLifecycle()
    val pc by Remote.pcFlow.collectAsStateWithLifecycle()
    val st by Remote.state.collectAsStateWithLifecycle()
    val haptics = LocalHapticFeedback.current
    var showUnpairDialog by remember { mutableStateOf(false) }
    val connected = link.kind == LinkKind.CONNECTED

    Column(Modifier.fillMaxSize()) {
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
                Text("Settings", color = Au.Text, fontSize = 16.5.sp, fontWeight = FontWeight.Medium, modifier = Modifier.padding(start = 4.dp))
            }
            HorizontalDivider(thickness = 0.5.dp, color = Au.Edge)
        }

        Column(
            Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp),
        ) {
            Section("PC Connection")
            GlassCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(pc?.name ?: "Not paired", color = Au.Text, fontSize = 16.sp, fontWeight = FontWeight.Medium,
                        modifier = Modifier.weight(1f))
                    StatusPill(
                        label = when (link.kind) {
                            LinkKind.CONNECTED -> link.via
                            LinkKind.CONNECTING -> "connecting"
                            else -> "offline"
                        },
                        dotColor = when (link.kind) {
                            LinkKind.CONNECTED -> Au.Green
                            LinkKind.CONNECTING -> Au.Holo
                            else -> Au.Red
                        },
                        fill = Au.Raised,
                    )
                }
                if (pc != null) {
                    val p = pc!!
                    Text(
                        p.hosts.joinToString("  ") { "$it (${pathOf(it)})" } + " · port ${p.port}",
                        color = Au.Dim,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.5.sp,
                        modifier = Modifier.padding(top = 6.dp),
                    )
                    val note = when (link.kind) {
                        LinkKind.CONNECTED -> "TLS certificate pinned · active"
                        LinkKind.CONNECTING -> "Connecting…"
                        LinkKind.SERVER_OFF -> "The PC is reachable; Auren isn't serving."
                        LinkKind.UNREACHABLE -> "Can't reach the PC."
                        LinkKind.REVOKED -> "This phone's key was revoked on the PC."
                        LinkKind.UNPAIRED -> "Not paired."
                    } + if (link.why.isNotBlank() && link.kind != LinkKind.CONNECTED) " (${link.why})" else ""
                    Text(note, color = Au.Muted, fontSize = 12.sp, modifier = Modifier.padding(top = 6.dp))
                }
            }

            Section("Replies")
            GlassCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f).padding(end = 12.dp)) {
                        Text("Read replies aloud", color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                        Text(
                            "With this phone's voice. The PC stays quiet for phone requests either way.",
                            color = Au.Dim,
                            fontSize = 13.sp,
                            lineHeight = 18.sp,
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
            Spacer(Modifier.height(8.dp))
            GlassCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "Start a fresh conversation on the PC.",
                        color = Au.Dim,
                        fontSize = 13.sp,
                        lineHeight = 18.sp,
                        modifier = Modifier.weight(1f),
                    )
                    QuietButton("Fresh", Modifier.padding(start = 8.dp), enabled = connected, minHeight = 38.dp) {
                        Remote.forget()
                    }
                }
            }

            Section("Quick settings & Safety")
            GlassCard {
                Text("Add the Auren Quick Settings tile", color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                Text(
                    "Pull down Quick Settings, tap the pencil, and drag Auren in to start hands-free voice anywhere.",
                    color = Au.Dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                    modifier = Modifier.padding(top = 2.dp),
                )
                Spacer(Modifier.height(12.dp))
                Text(
                    "Safety level on PC: ${if (st.blindfold) "never (Blindfold)" else st.safety.ifBlank { "—" }}",
                    color = Au.Text,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Medium,
                )
                Text(
                    "Requests from this phone obey the PC's safety level and cannot lower it. Approvals can be answered on either device.",
                    color = Au.Muted,
                    fontSize = 12.5.sp,
                    lineHeight = 17.sp,
                    modifier = Modifier.padding(top = 2.dp),
                )
            }

            Section("Phone control")
            HandsCard()

            Section("Setup")
            SetupCard()

            Section("Updates")
            UpdateCard()

            if (pc != null) {
                Section("Danger zone")
                GlassCard(borderTop = Au.Red.copy(alpha = 0.45f), borderBottom = Au.Red.copy(alpha = 0.2f)) {
                    Text(
                        "Forget this PC on this phone. To revoke its key on the PC too, run `auren phone revoke` there.",
                        color = Au.Dim,
                        fontSize = 13.sp,
                        lineHeight = 18.sp,
                    )
                    OutlinedButton(
                        onClick = { showUnpairDialog = true },
                        modifier = Modifier.padding(top = 12.dp),
                        border = BorderStroke(1.dp, Au.Red.copy(alpha = 0.65f)),
                    ) {
                        Text("Unpair PC", color = Au.Red)
                    }
                }
            }

            Spacer(Modifier.height(28.dp))
        }
    }

    if (showUnpairDialog) {
        AlertDialog(
            onDismissRequest = { showUnpairDialog = false },
            containerColor = Au.Overlay,
            title = { Text("Unpair ${pc?.name ?: "PC"}?", color = Au.Text) },
            text = {
                Text(
                    "This clears saved chat, inbox items, and pairing credentials from this phone.",
                    color = Au.Dim,
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    showUnpairDialog = false
                    Remote.unpair()
                    onUnpaired()
                }) {
                    Caps("Unpair", Au.Red, size = 11)
                }
            },
            dismissButton = {
                TextButton(onClick = { showUnpairDialog = false }) {
                    Caps("Cancel", Au.Dim, size = 11)
                }
            },
        )
    }
}

@Composable
private fun UpdateCard() {
    val status by Updates.status.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val version = remember { Updates.version }
    val allow = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (!Updates.canInstall()) return@rememberLauncherForActivityResult
        val r = Updates.status.value.release
        if (r != null) Updates.install(r) else Updates.check()
    }
    val update: (Release) -> Unit = { r ->
        if (Updates.canInstall()) Updates.install(r)
        else runCatching {
            allow.launch(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${ctx.packageName}")))
        }.onFailure { Remote.say("Allow Auren to install apps in Android's settings") }
    }
    fun mb(n: Long) = "%.0f".format(n / 1e6)
    val note = Modifier.padding(top = 4.dp)

    GlassCard {
        Text("Auren remote $version", color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
        when (val s = status) {
            UpdateStatus.Unknown, UpdateStatus.Current, UpdateStatus.Checking -> {
                Row(note, verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        when (s) {
                            UpdateStatus.Checking -> "Checking GitHub for a newer version…"
                            UpdateStatus.Current -> "Up to date."
                            else -> "Updates come from Auren's GitHub releases."
                        },
                        color = Au.Dim,
                        fontSize = 13.sp,
                        lineHeight = 18.sp,
                        modifier = Modifier.weight(1f),
                    )
                    QuietButton(
                        if (s == UpdateStatus.Current) "Check again" else "Check",
                        Modifier.padding(start = 8.dp),
                        enabled = s != UpdateStatus.Checking,
                        minHeight = 38.dp,
                    ) { Updates.check() }
                }
            }
            is UpdateStatus.Available -> {
                Text("Auren ${s.release.version} is out.", color = Au.Gold, fontSize = 13.sp, modifier = note)
                Text(
                    "Downloads from GitHub" + (if (s.release.size > 0) " (${mb(s.release.size)} MB)" else "") +
                        " and installs over this build while keeping your pairing.",
                    color = Au.Dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                    modifier = note,
                )
                Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    GoldButton("Update", minHeight = 38.dp) { update(s.release) }
                    if (s.release.page.isNotEmpty()) {
                        QuietButton("What's new", minHeight = 38.dp) {
                            runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(s.release.page))) }
                        }
                    }
                }
            }
            is UpdateStatus.Downloading -> {
                LinearProgressIndicator(
                    progress = { if (s.release.size > 0) s.done.toFloat() / s.release.size else 0f },
                    modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
                    color = Au.Gold,
                    trackColor = Au.Raised,
                    drawStopIndicator = {},
                )
                Text(
                    "Downloading Auren ${s.release.version}" +
                        (if (s.release.size > 0) ", ${mb(s.done)} of ${mb(s.release.size)} MB" else "") + "…",
                    color = Au.Muted,
                    fontSize = 12.sp,
                    modifier = Modifier.padding(top = 6.dp),
                )
                QuietButton("Cancel", Modifier.padding(top = 10.dp), minHeight = 38.dp) { Updates.cancel() }
            }
            is UpdateStatus.Installing -> {
                Text(
                    "Installing Auren ${s.release.version}. Confirm Android's prompt, then reopen Auren.",
                    color = Au.Dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                    modifier = note,
                )
                QuietButton("Try again", Modifier.padding(top = 10.dp), minHeight = 38.dp) { update(s.release) }
            }
            is UpdateStatus.Failed -> Row(note, verticalAlignment = Alignment.CenterVertically) {
                Text(
                    (if (s.release == null) "Couldn't check for updates: " else "Couldn't update: ") + s.why + ".",
                    color = Au.Muted,
                    fontSize = 12.sp,
                    lineHeight = 16.sp,
                    modifier = Modifier.weight(1f),
                )
                QuietButton("Retry", Modifier.padding(start = 8.dp), minHeight = 38.dp) {
                    val r = s.release
                    if (r != null) update(r) else Updates.check()
                }
            }
        }
    }
}

/**
 * Phone control: Auren on the PC uses this phone through Android's accessibility service. Android turns it
 * on (Accessibility, Auren phone control); a sideloaded app first needs "Allow restricted settings".
 */
@Composable
private fun HandsCard() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val on by app.auren.phone.HandsService.on.collectAsStateWithLifecycle()
    GlassCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Let Auren use this phone", color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium,
                modifier = Modifier.weight(1f))
            Text(if (on) "On" else "Off", color = if (on) Au.Text else Au.Muted, fontSize = 13.sp)
        }
        Text(
            "Ask Auren to open an app, read the screen, tap, type or scroll. Risky taps and sends follow the PC's " +
                "safety level. While it's on, the app stays connected to the PC.",
            color = Au.Dim, fontSize = 13.sp, lineHeight = 18.sp, modifier = Modifier.padding(top = 2.dp),
        )
        OutlinedButton(
            onClick = {
                ctx.startActivity(android.content.Intent(android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS)
                    .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
            },
            modifier = Modifier.padding(top = 10.dp),
        ) { Text(if (on) "Turn off in Accessibility" else "Turn on in Accessibility", color = Au.Text) }
        if (!on) {
            Text(
                "Find Auren phone control under Downloaded apps. If Android greys it out, open App info for Auren, " +
                    "tap ⋮, choose Allow restricted settings, and try again.",
                color = Au.Muted, fontSize = 12.sp, lineHeight = 16.sp, modifier = Modifier.padding(top = 8.dp),
            )
        }
    }
}

/**
 * What the phone features need, each with its state and the system screen that turns it on (focus-copy.md
 * section 12). Android doesn't say whether restricted settings are allowed, so that row is a hint.
 */
@Composable
private fun SetupCard() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val control by app.auren.phone.HandsService.on.collectAsStateWithLifecycle()
    var resumed by remember { mutableStateOf(0) }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { resumed++ }
    val listening by app.auren.phone.NotesService.on.collectAsStateWithLifecycle()
    val notes = remember(resumed, listening) { listening || app.auren.phone.NotesService.allowed(ctx) }
    val photoPermission = if (android.os.Build.VERSION.SDK_INT >= 33) android.Manifest.permission.READ_MEDIA_IMAGES
        else android.Manifest.permission.READ_EXTERNAL_STORAGE
    fun hasPhotos() = ctx.checkSelfPermission(photoPermission) == android.content.pm.PackageManager.PERMISSION_GRANTED
    var photos by remember(resumed) { mutableStateOf(hasPhotos()) }
    var asked by remember { mutableStateOf(false) }
    val askPhotos = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { photos = it; asked = true }
    fun open(action: String, data: Uri? = null) {
        try {
            ctx.startActivity(Intent(action, data).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (_: Exception) {
            ctx.startActivity(Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
    }
    val appInfo = Uri.parse("package:${ctx.packageName}")
    GlassCard {
        SetupRow("Phone control", control,
            "Turn on Phone control in Accessibility so Auren can lock apps and tap on screen.") {
            open(Settings.ACTION_ACCESSIBILITY_SETTINGS)
        }
        SetupRow("Notification access", notes,
            "Allow notification access so Auren can read incoming alerts and send replies.") {
            open(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
        }
        if (android.os.Build.VERSION.SDK_INT >= 33 && (!control || !notes)) {
            SetupRow("Restricted settings", null,
                "Open App info for Auren, tap the top-right menu, and choose Allow restricted settings.", "Open App info") {
                open(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, appInfo)
            }
        }
        SetupRow("Photos", photos, "Allow Photos so Auren can send your latest photo to your PC for notes.",
            if (asked && !photos) "Open App info" else "Allow") {
            if (asked && !photos) open(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, appInfo) else askPhotos.launch(photoPermission)
        }
        SetupRow("Screen mirror", null,
            "Turn on Wireless debugging in Developer options and enter the pairing code to mirror your screen.",
            "Open Developer options", last = true) {
            open(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS)
        }
    }
}

/** One setup step: [on] null when Android can't tell (shown as a hint). */
@Composable
private fun SetupRow(title: String, on: Boolean?, about: String, button: String = "Turn on", last: Boolean = false, onOpen: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(bottom = if (last) 0.dp else 14.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(title, color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium, modifier = Modifier.weight(1f))
            when (on) {
                true -> Text("On", color = Au.Green, fontSize = 13.sp)
                false -> Text("Off", color = Au.Muted, fontSize = 13.sp)
                null -> Text("Info", color = Au.Muted, fontSize = 13.sp)
            }
        }
        Text(about, color = Au.Dim, fontSize = 13.sp, lineHeight = 18.sp, modifier = Modifier.padding(top = 2.dp))
        if (on != true) {
            OutlinedButton(onClick = onOpen, modifier = Modifier.padding(top = 8.dp)) { Text(button, color = Au.Text) }
        }
    }
}
