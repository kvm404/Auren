package app.auren.phone

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.SystemClock
import android.provider.Settings
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * Focus Lock on this phone: the last `focus.state` (kept on disk, so a restart or an unreachable PC changes
 * nothing), the requests to the PC, the clock's events (grace running out, the session ending) and their
 * notifications. [HandsService] does the locking; it asks [blocked] on every foreground change, and this
 * asks it to look again whenever the answer may have changed by the clock or by a new state.
 */
object FocusEngine {
    private lateinit var app: Context
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private lateinit var file: File

    private val _state = MutableStateFlow(FocusState())
    val state: StateFlow<FocusState> = _state
    /** The request waiting for the PC's ack: "start", "undo", "extend", "grace", "grace.end"; null when none. */
    private val _pending = MutableStateFlow<String?>(null)
    val pending: StateFlow<String?> = _pending
    /** Why the last request didn't take, in the PC's words; cleared by the next request. */
    private val _error = MutableStateFlow<String?>(null)
    val error: StateFlow<String?> = _error
    private val requests = HashMap<String, String>()

    /** Tries per app this session (the overlay's "3rd try on Instagram"), counted here. */
    private var triesSession = ""
    private val tries = HashMap<String, Int>()
    /** Sessions whose end (or abandonment) was already told, so a restart doesn't tell it again. */
    private val told = LinkedHashSet<String>()

    @Volatile private var exemptCache: Set<String> = emptySet()
    /** The app the lock last covered: the notifications name it. */
    @Volatile var lockedLabel: String = ""

    private var timer: Job? = null
    private var graceShown = 0.0          // the graceUntil the ongoing grace notification is for
    private var graceWarned = 0.0         // the graceUntil the 30-seconds warning went out for

    /** The PC's clock as last anchored (see [FocusClock]): the phone's own date and time can't move it. */
    @Volatile private var clock = FocusClock()

    /**
     * "This phone's clock" as [FocusState]'s methods take it: the PC's time minus the state's offset, where the
     * PC's time runs on the elapsed-since-boot clock within a boot. Pass it to every [FocusState] call.
     */
    fun now(): Double = clock.phoneNow(System.currentTimeMillis() / 1000.0, SystemClock.elapsedRealtime(), bootCount())

    /** This boot's number: a process never outlives a boot, so it's read once (-1 when Android doesn't say). */
    private var boot: Int? = null

    private fun bootCount(): Int {
        boot?.let { return it }
        if (!::app.isInitialized) return -1
        return runCatching { Settings.Global.getInt(app.contentResolver, Settings.Global.BOOT_COUNT) }.getOrDefault(-1).also { boot = it }
    }

    fun init(context: Context) {
        if (::app.isInitialized) return
        app = context.applicationContext
        file = File(app.filesDir, "focus.json")
        load()
        refreshExempt()
        schedule()
    }

    // --- the state ----------------------------------------------------------------------------------

    /** A `focus.state` from the PC. */
    fun update(incoming: FocusState) {
        val before = _state.value
        val phoneNow = now()            // on the old anchor: whether the session the phone knew had run its time
        val wall = System.currentTimeMillis() / 1000.0
        if (incoming.now > 0) clock = FocusClock(incoming.now, SystemClock.elapsedRealtime(), bootCount(), incoming.now - wall)
        val s = incoming.copy(offset = clock.offset)
        // The session the phone knew is over: told once (completion, or nothing for an undo).
        if (before.active && before.id.isNotEmpty() && (s.id != before.id || !s.active || s.status == "done")) {
            if (before.status == "active" && before.pcNow(phoneNow) >= before.endsAt - END_SLACK) ended(before)
        }
        if (s.active && s.status == "abandoned" && s.id !in told) {
            told += s.id
            post(ID_END, CHANNEL_ALERTS, "Focus Lock", "Focus Lock ended because accessibility access was turned off. No grace minutes were added.")
        }
        _state.value = s
        val newNow = now()
        if (!s.inGrace(newNow)) clearGrace(relock = s.running(newNow))     // ran out, or ended early
        if (s.running(newNow) && requests.containsValue("start")) {
            requests.entries.removeAll { it.value == "start" }
            if (_pending.value == "start") _pending.value = null
        }
        save()
        refreshExempt()
        schedule()
        HandsService.instance?.enforce()
    }

    fun blocked(pkg: String): Boolean = _state.value.blocked(pkg, now(), exemptCache)

    fun exempt(): Set<String> = exemptCache

    private fun refreshExempt() {
        scope.launch(Dispatchers.IO) {
            val set = runCatching { PhoneApps.exempt(app) }.getOrDefault(emptySet())
            exemptCache = set
            launch(Dispatchers.Main) { HandsService.instance?.enforce() }
        }
    }

    fun triesOn(pkg: String): Int = if (triesSession == _state.value.id) tries[pkg] ?: 0 else 0

    // --- requests to the PC -----------------------------------------------------------------------------

    /** null when sent; otherwise why not (the PC is needed). */
    fun start(minutes: Int, reason: String, apps: List<String>): String? =
        request("start") { Outgoing.focusStart(it, minutes, reason.trim().take(Focus.REASON_MAX), apps) }

    // Each carries the session it was meant for, so a stale tap can't touch a newer session (protocol-v2 §4).
    fun undo(): String? = session().let { sid -> request("undo") { Outgoing.focusUndo(it, sid) } }
    fun extend(minutes: Int): String? = session().let { sid -> request("extend") { Outgoing.focusExtend(it, minutes.coerceIn(5, 60), sid) } }
    fun grace(minutes: Int): String? =
        session().let { sid -> request("grace") { Outgoing.focusGrace(it, minutes.coerceIn(1, Focus.GRACE_MAX), sid) } }
    fun endGrace(): String? = session().let { sid -> request("grace.end") { Outgoing.focusGraceEnd(it, sid) } }

    private fun session() = _state.value.id

    private fun request(kind: String, message: (String) -> String): String? {
        val id = Remote.newId()
        _error.value = null
        if (!Remote.sendRaw(message(id))) {
            val why = if (kind == "start") NO_PC_START else NO_PC
            _error.value = why
            return why
        }
        requests[id] = kind
        _pending.value = kind
        return null
    }

    /** A locked app came to the front: counted here, and told to the PC (no ack). */
    fun attempt(pkg: String) {
        val id = _state.value.id
        if (triesSession != id) {
            triesSession = id
            tries.clear()
        }
        tries[pkg] = (tries[pkg] ?: 0) + 1
        save()
        Remote.sendRaw(Outgoing.focusAttempt(Remote.newId(), pkg))
    }

    /** An ack (or error) for [id]: true when it was one of Focus Lock's requests. */
    fun onAck(id: String, status: String): Boolean {
        val kind = requests.remove(id) ?: return false
        if (_pending.value == kind && kind !in requests.values) _pending.value = null
        if (status != "ok" && !status.startsWith("ok")) {
            _error.value = status.removePrefix("error: ").replaceFirstChar { it.uppercase() }
        }
        return true
    }

    /** The link dropped: no ack is coming for what was sent on it. */
    fun linkLost() {
        if (requests.isEmpty()) return
        requests.clear()
        _pending.value = null
    }

    fun clearError() {
        _error.value = null
    }

    // --- the clock ----------------------------------------------------------------------------------------

    private fun schedule() {
        timer?.cancel()
        timer = scope.launch {
            while (true) {
                val s = _state.value
                val phoneNow = now()
                tick(s, phoneNow)
                val next = s.nextChange(phoneNow, WARN_AT) ?: break
                delay(((next - phoneNow) * 1000).toLong().coerceAtLeast(0) + 50)
            }
        }
    }

    private fun tick(s: FocusState, phoneNow: Double) {
        val pc = s.pcNow(phoneNow)
        if (s.inGrace(phoneNow)) {
            if (graceShown != s.graceUntil) {
                graceShown = s.graceUntil
                showGrace(s)
            }
            if (s.graceUntil - pc <= WARN_AT && graceWarned != s.graceUntil) {
                graceWarned = s.graceUntil
                post(ID_WARN, CHANNEL_ALERTS, "Focus Lock", "30 seconds of grace left. ${appName()} locks again soon.", timeout = 40_000)
            }
        } else if (graceShown > 0 && pc >= graceShown) {
            clearGrace(relock = s.running(phoneNow))
            HandsService.instance?.enforce()
        }
        // At the end the lock lifts, abandoned or not; only an active session completes (and is told so).
        if (s.expired(phoneNow)) {
            if (s.status == "active") ended(s)
            HandsService.instance?.enforce()
        }
    }

    private fun clearGrace(relock: Boolean) {
        if (graceShown == 0.0) return
        graceShown = 0.0
        nm()?.cancel(ID_GRACE)
        nm()?.cancel(ID_WARN)
        if (relock) post(ID_RELOCK, CHANNEL_ALERTS, "Focus Lock", "Grace ended. ${appName()} is locked again.", timeout = 20_000)
    }

    private fun ended(s: FocusState) {
        if (s.id in told) return
        told += s.id
        while (told.size > 50) told.remove(told.first())
        clearGrace(relock = false)
        save()
        val earned = s.projection
        post(ID_END, CHANNEL_ALERTS, "Focus Lock complete",
            "${s.minutes} min finished. +$earned grace ${Focus.minuteWord(earned)} added to your bank.")
    }

    private fun appName() = lockedLabel.ifBlank { "Your app" }

    // --- notifications --------------------------------------------------------------------------------

    private fun nm(): NotificationManager? = app.getSystemService(NotificationManager::class.java)

    private fun canNotify() = Build.VERSION.SDK_INT < 33 ||
        app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun channels(nm: NotificationManager) {
        if (nm.getNotificationChannel(CHANNEL_GRACE) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL_GRACE, "Focus Lock grace", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Shows while grace minutes run"
                setShowBadge(false)
            })
        }
        if (nm.getNotificationChannel(CHANNEL_ALERTS) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL_ALERTS, "Focus Lock", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Grace running out, and a session ending"
            })
        }
    }

    private fun openApp(): PendingIntent = PendingIntent.getActivity(
        app, 40, Intent(app, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun showGrace(s: FocusState) {
        val nm = nm() ?: return
        if (!canNotify()) return
        channels(nm)
        val left = s.graceUntil - s.pcNow(now())
        val n = Notification.Builder(app, CHANNEL_GRACE)
            .setSmallIcon(R.drawable.ic_tile)
            .setContentTitle("${appName()} unlocked for ${Focus.spoken(left)}")
            .setContentText("Locks again when grace ends.")
            .setContentIntent(openApp())
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setWhen(System.currentTimeMillis() + (left * 1000).toLong())
            .setUsesChronometer(true)
            .setChronometerCountDown(true)
            .setShowWhen(true)
            .setTimeoutAfter((left * 1000).toLong().coerceAtLeast(1000) + 2000)
            .build()
        nm.notify(ID_GRACE, n)
    }

    private fun post(id: Int, channel: String, title: String, text: String, timeout: Long = 0) {
        val nm = nm() ?: return
        if (!canNotify()) return
        channels(nm)
        val b = Notification.Builder(app, channel)
            .setSmallIcon(R.drawable.ic_tile)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(openApp())
            .setAutoCancel(true)
        if (timeout > 0) b.setTimeoutAfter(timeout)
        nm.notify(id, b.build())
    }

    // --- disk ---------------------------------------------------------------------------------------------

    private fun load() {
        try {
            val o = JSONObject(file.readText())
            _state.value = FocusState.from(o.optJSONObject("state") ?: JSONObject())
            clock = FocusClock.from(o.optJSONObject("clock")).let { c ->
                // A file from before the clock was kept: the wall clock and the saved offset, as then.
                if (c.pcAt > 0) c else c.copy(offset = _state.value.offset)
            }
            triesSession = o.optString("triesSession")
            o.optJSONObject("tries")?.let { t -> t.keys().forEach { k -> tries[k] = t.optInt(k) } }
            told.addAll(o.optJSONArray("told").strings())
        } catch (_: Exception) {
            // Nothing saved yet, or a broken file: no session until the PC says otherwise.
        }
    }

    private fun save() {
        val o = JSONObject().put("state", _state.value.toJson()).put("clock", clock.toJson()).put("triesSession", triesSession)
            .put("tries", JSONObject(tries as Map<*, *>)).put("told", JSONArray(told.toList()))
        try {
            file.atomicWrite(o.toString())
        } catch (_: Exception) {
            // The state still holds in memory; the PC sends it again on the next connect.
        }
    }

    const val NO_PC = "This needs your PC, and it isn't reachable right now."
    const val NO_PC_START = "Starting Focus Lock needs your PC, and it isn't reachable right now."
    private const val CHANNEL_GRACE = "focus_grace"
    private const val CHANNEL_ALERTS = "focus"
    private const val ID_GRACE = 41
    private const val ID_WARN = 42
    private const val ID_RELOCK = 43
    private const val ID_END = 44
    private const val WARN_AT = 30.0
    private const val END_SLACK = 30.0
}
