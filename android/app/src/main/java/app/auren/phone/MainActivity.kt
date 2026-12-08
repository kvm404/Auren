package app.auren.phone

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.ui.Au
import app.auren.phone.ui.AuBackground
import app.auren.phone.ui.AuMotion
import app.auren.phone.ui.moodOf
import app.auren.phone.ui.AurenTheme
import app.auren.phone.ui.DeskScreen
import app.auren.phone.ui.HomeScreen
import app.auren.phone.ui.InboxScreen
import app.auren.phone.ui.LiveModeScreen
import app.auren.phone.ui.PairScreen
import app.auren.phone.ui.QuickControlsSheet
import app.auren.phone.ui.ScreenViewerScreen
import app.auren.phone.ui.SettingsScreen

enum class Screen { HOME, DESK, PAIR, INBOX, SETTINGS, LIVE, SCREEN }

class MainActivity : ComponentActivity() {
    /** A pairing link that opened the app (auren://pair?...): it fills the pair screen, never pairs by itself. */
    private val pairLink = mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
        )
        super.onCreate(savedInstanceState)
        take(intent)
        setContent { AurenTheme { App(pairLink.value) { pairLink.value = null } } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        take(intent)
    }

    override fun onStart() {
        super.onStart()
        Remote.start()
        Updates.checkIfDue()
    }

    override fun onStop() {
        super.onStop()
        Remote.stop()
    }

    private fun take(i: Intent?) {
        when (i?.action) {
            Intent.ACTION_VIEW -> i.dataString?.takeIf { it.startsWith("auren://pair") }?.let { pairLink.value = it }
        }
    }
}

@Composable
private fun App(pairLink: String?, pairLinkUsed: () -> Unit) {
    val link by Remote.link.collectAsStateWithLifecycle()
    var screen by rememberSaveable { mutableStateOf(if (Remote.store.pc == null) Screen.PAIR else Screen.HOME) }
    var offeredMonitor by rememberSaveable { mutableStateOf<String?>(null) }
    var pendingOffer by remember { mutableStateOf<Incoming.ScreenOffer?>(null) }
    var showLiveControls by remember { mutableStateOf(false) }
    val screenOffer by Remote.screenOffer.collectAsStateWithLifecycle()
    LaunchedEffect(screenOffer) {
        val offer = screenOffer ?: return@LaunchedEffect
        Remote.clearScreenOffer()
        if (offer.action == "start") {
            if (screen == Screen.SCREEN) {
                if (offer.monitor.isNotBlank()) offeredMonitor = offer.monitor
            } else {
                pendingOffer = offer
            }
        } else if (offer.action == "stop") {
            pendingOffer = null
            if (screen == Screen.SCREEN) screen = Screen.HOME
        }
    }
    LaunchedEffect(link.kind, screen) {
        if (link.kind != LinkKind.CONNECTED || screen == Screen.SCREEN) {
            if (screen == Screen.SCREEN || link.kind == LinkKind.UNPAIRED || link.kind == LinkKind.REVOKED) {
                pendingOffer = null
            }
        }
    }
    if (pairLink != null && screen != Screen.PAIR) screen = Screen.PAIR
    if (link.kind == LinkKind.UNPAIRED && screen != Screen.PAIR) screen = Screen.PAIR
    val snack = remember { SnackbarHostState() }
    LaunchedEffect(Unit) { Remote.notices.collect { snack.showSnackbar(it) } }

    val ctx = androidx.compose.ui.platform.LocalContext.current
    var pendingMicAction by remember { mutableStateOf<(() -> Unit)?>(null) }
    val askMicPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        val action = pendingMicAction
        pendingMicAction = null
        if (ok) action?.invoke()
        else Remote.say("Auren needs the microphone to hear you")
    }
    val askMic: (() -> Unit) -> Unit = { action ->
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            action()
        } else {
            pendingMicAction = action
            askMicPermission.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    val askNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    val conversation by Remote.conversation.collectAsStateWithLifecycle()
    LaunchedEffect(conversation) {
        if (conversation && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    val confirmUpdate by Updates.confirm.collectAsStateWithLifecycle(minActiveState = Lifecycle.State.RESUMED)
    LaunchedEffect(confirmUpdate) {
        confirmUpdate?.let { Updates.confirmOpened(runCatching { ctx.startActivity(it) }.isSuccess) }
    }

    BackHandler(
        screen == Screen.DESK || screen == Screen.INBOX || screen == Screen.SETTINGS ||
            screen == Screen.SCREEN ||
            (screen == Screen.PAIR && Remote.store.pc != null),
    ) {
        screen = Screen.HOME
    }

    // The sky behind every screen, lit by what Auren is doing.
    val st by Remote.state.collectAsStateWithLifecycle()
    AuBackground(moodOf(st.state, st.awaiting, link.kind == LinkKind.CONNECTED))

    Scaffold(
        containerColor = androidx.compose.ui.graphics.Color.Transparent,
        snackbarHost = {
            SnackbarHost(
                snack,
                modifier = Modifier.padding(bottom = if (screen == Screen.HOME) 76.dp else 12.dp),
            ) {
                Snackbar(
                    containerColor = Au.Overlay,
                    contentColor = Au.Text,
                    shape = RoundedCornerShape(18.dp),
                ) {
                    Text(it.visuals.message)
                }
            }
        },
    ) { pad ->
        Box(Modifier.fillMaxSize()) {
            AnimatedContent(
                targetState = screen,
                transitionSpec = {
                    fadeIn(tween(AuMotion.MEDIUM, easing = AuMotion.Ease)) togetherWith
                        fadeOut(tween(AuMotion.FAST, easing = AuMotion.Ease))
                },
                label = "screen",
            ) { cur ->
                // Each screen gets the bars' padding except the PC's screen, which fills the display in
                // landscape and pads itself. Per screen, so the one fading out keeps its own.
                Box(
                    if (cur == Screen.SCREEN) Modifier.fillMaxSize()
                    else Modifier.fillMaxSize().padding(pad).consumeWindowInsets(pad).imePadding(),
                ) {
                    when (cur) {
                        Screen.PAIR -> PairScreen(
                            prefill = pairLink,
                            onPaired = { pairLinkUsed(); screen = Screen.HOME },
                            onBack = if (Remote.store.pc != null) ({ pairLinkUsed(); screen = Screen.HOME }) else null,
                        )
                        Screen.HOME -> HomeScreen(
                            onDesk = { screen = Screen.DESK },
                            onInbox = { screen = Screen.INBOX },
                            onSettings = { screen = Screen.SETTINGS },
                            onPairAgain = { Remote.unpair(); screen = Screen.PAIR },
                            askMic = askMic,
                            onLiveMode = { screen = Screen.LIVE },
                            onWatchScreen = {
                                offeredMonitor = null
                                screen = Screen.SCREEN
                            },
                        )
                        Screen.LIVE -> LiveModeScreen(
                            onClose = { screen = Screen.HOME },
                            onWatchScreen = {
                                offeredMonitor = null
                                screen = Screen.SCREEN
                            },
                            onOpenControls = { showLiveControls = true },
                            askMic = askMic,
                        )
                        Screen.SCREEN -> ScreenViewerScreen(
                            onClose = { screen = Screen.HOME },
                            onOpenLive = { screen = Screen.LIVE },
                            askMic = askMic,
                            monitor = offeredMonitor,
                        )
                        Screen.DESK -> DeskScreen(
                            onBack = { screen = Screen.HOME },
                            onAskInChat = { prompt ->
                                Remote.ask(prompt)
                                screen = Screen.HOME
                            },
                            onRunRoutine = { routine ->
                                Remote.runRoutine(routine.id, routine.title)
                                screen = Screen.HOME
                            },
                        )
                        Screen.INBOX -> InboxScreen(
                            onBack = { screen = Screen.HOME },
                            onAskAbout = { prompt ->
                                Remote.ask(prompt)
                                screen = Screen.HOME
                            },
                        )
                        Screen.SETTINGS -> SettingsScreen(
                            onBack = { screen = Screen.HOME },
                            onUnpaired = { screen = Screen.PAIR },
                        )
                    }
                }
            }
            val offer = pendingOffer
            if (offer != null && screen != Screen.SCREEN && link.kind == LinkKind.CONNECTED) {
                Box(Modifier.fillMaxSize().padding(pad)) {
                    val pcName = Remote.store.pc?.name ?: "PC"
                    val detail = if (offer.monitor.isNotBlank()) "$pcName · ${offer.monitor}" else "$pcName screen ready"
                    Surface(
                        shape = RoundedCornerShape(16.dp),
                        color = Au.Overlay,
                        border = BorderStroke(1.dp, Au.Accent.copy(alpha = 0.65f)),
                        shadowElevation = 6.dp,
                        modifier = Modifier
                            .align(Alignment.TopCenter)
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                    ) {
                        Row(
                            Modifier.padding(start = 14.dp, end = 8.dp, top = 10.dp, bottom = 10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Column(Modifier.weight(1f)) {
                                Text("Watch PC screen?", color = Au.Text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                                Text(detail, color = Au.Dim, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                            TextButton(
                                onClick = { pendingOffer = null },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) {
                                Text("Dismiss", color = Au.Muted, fontSize = 13.sp)
                            }
                            Button(
                                onClick = {
                                    offeredMonitor = offer.monitor.ifBlank { null }
                                    pendingOffer = null
                                    screen = Screen.SCREEN
                                },
                                shape = RoundedCornerShape(50),
                                colors = ButtonDefaults.buttonColors(containerColor = Au.Accent, contentColor = Color.White),
                                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 6.dp),
                            ) {
                                Text("Watch", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                            }
                        }
                    }
                }
            }
            if (showLiveControls) {
                QuickControlsSheet(
                    onDismiss = { showLiveControls = false },
                    onOpenDesk = { showLiveControls = false; screen = Screen.DESK },
                    onOpenSettings = { showLiveControls = false; screen = Screen.SETTINGS },
                )
            }
        }
    }
}
