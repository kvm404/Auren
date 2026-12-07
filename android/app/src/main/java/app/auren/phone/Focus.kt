package app.auren.phone

import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min

/**
 * Focus Lock, as the phone sees it (docs/plans/focus-and-phone.md). The PC owns the clock and the grace bank;
 * the phone enforces what the last `focus.state` said, also while the PC is out of reach. Times are epoch
 * seconds on the PC's clock: [offset] (the PC's `now` minus this phone's clock when the message arrived) turns
 * the phone's clock into the PC's. Plain Kotlin and org.json only, so the rules are unit tested off the device.
 */
data class Bank(val seconds: Int = 0, val earned: Int = 0, val perUse: Int = 300, val earnEvery: Int = 1500) {
    /** Whole minutes in the bank: a grace use is whole minutes. */
    val minutes get() = seconds / 60
}

data class FocusState(
    val active: Boolean = false,
    val id: String = "",
    val kind: String = "focus",
    val reason: String = "",
    val topic: String = "",
    val startedAt: Double = 0.0,
    val endsAt: Double = 0.0,
    val now: Double = 0.0,
    val apps: List<String> = emptyList(),
    val graceUntil: Double = 0.0,
    val undoUntil: Double = 0.0,
    val tries: Int = 0,
    val status: String = "",
    val bank: Bank = Bank(),
    val projection: Int = 0,
    val defaultApps: List<String> = emptyList(),
    val defaultMinutes: List<Int> = Focus.QUICK,
    val neverLock: List<String> = emptyList(),
    /** The PC's clock minus this phone's, in seconds, when this state arrived. */
    val offset: Double = 0.0,
) {
    /** The PC's time now, from this phone's clock [phoneNow] (epoch seconds). */
    fun pcNow(phoneNow: Double) = phoneNow + offset

    /** A session is on and not over: an abandoned one still runs to its end (it only earns nothing). */
    fun running(phoneNow: Double) = active && id.isNotEmpty() && status != "done" && pcNow(phoneNow) < endsAt

    fun inGrace(phoneNow: Double) = running(phoneNow) && pcNow(phoneNow) < graceUntil

    /** Seconds until the session ends (0 when none runs). */
    fun timeLeft(phoneNow: Double): Double = if (!running(phoneNow)) 0.0 else max(0.0, endsAt - pcNow(phoneNow))

    /** Seconds of grace still running (0 when none). */
    fun graceLeft(phoneNow: Double): Double = if (!inGrace(phoneNow)) 0.0 else max(0.0, graceUntil - pcNow(phoneNow))

    /** The 10 seconds after starting, when a mis-tap can be taken back. */
    fun undoAvailable(phoneNow: Double) = running(phoneNow) && pcNow(phoneNow) < undoUntil

    fun undoLeft(phoneNow: Double): Double = if (!undoAvailable(phoneNow)) 0.0 else undoUntil - pcNow(phoneNow)

    /** The most whole minutes one grace can take now: 1 to 5, at most what the bank holds; 0 when it can't. */
    fun graceMax(phoneNow: Double): Int =
        if (!running(phoneNow) || inGrace(phoneNow)) 0 else min(Focus.GRACE_MAX, bank.minutes)

    /** This session locks [pkg] right now. [exempt]: what this phone never locks (launcher, keyboard, ...). */
    fun blocked(pkg: String, phoneNow: Double, exempt: Set<String> = emptySet()): Boolean =
        pkg.isNotEmpty() && running(phoneNow) && !inGrace(phoneNow) && pkg in apps && !Focus.neverLocked(pkg, this, exempt)

    /**
     * When something changes by the clock alone (undo closes, grace warns [warnAt] seconds before it ends or
     * ends, the session ends), on this phone's clock; null once nothing runs. [FocusEngine]'s timer wakes at
     * this, for an abandoned session as much as an active one.
     */
    fun nextChange(phoneNow: Double, warnAt: Double = 0.0): Double? {
        if (!running(phoneNow)) return null
        val pc = pcNow(phoneNow)
        val times = listOf(graceUntil, undoUntil, endsAt) + if (warnAt > 0 && graceUntil > 0) listOf(graceUntil - warnAt) else emptyList()
        return times.filter { it > pc }.minOrNull()?.minus(offset)
    }

    /**
     * The session reached its end on the clock and the phone hasn't heard it's over: the lock must lift now,
     * active or abandoned. (Only an active one completes and earns.)
     */
    fun expired(phoneNow: Double) = active && id.isNotEmpty() && status != "done" && pcNow(phoneNow) >= endsAt

    /** The whole session's length in minutes. */
    val minutes get() = Math.round((endsAt - startedAt) / 60).toInt()

    /** What the phone keeps on disk: the same fields as `focus.state`, plus [offset]. */
    fun toJson(): JSONObject = JSONObject().apply {
        put("type", "focus.state")
        put("active", active); put("id", id); put("kind", kind); put("reason", reason); put("topic", topic)
        put("startedAt", startedAt); put("endsAt", endsAt); put("now", now); put("apps", JSONArray(apps))
        put("graceUntil", graceUntil); put("undoUntil", undoUntil); put("tries", tries); put("status", status)
        put("bank", JSONObject().put("seconds", bank.seconds).put("earned", bank.earned).put("perUse", bank.perUse)
            .put("earnEvery", bank.earnEvery))
        put("projection", projection)
        put("defaults", JSONObject().put("apps", JSONArray(defaultApps)).put("minutes", JSONArray(defaultMinutes)))
        put("neverLock", JSONArray(neverLock))
        put("offset", offset)
    }

    companion object {
        /** A `focus.state` message (or what [toJson] saved). [offset] is read only from a saved one. */
        fun from(o: JSONObject): FocusState {
            val b = o.optJSONObject("bank") ?: JSONObject()
            val d = o.optJSONObject("defaults") ?: JSONObject()
            val minutes = d.optJSONArray("minutes")?.let { a -> (0 until a.length()).mapNotNull { a.opt(it) as? Number }.map { it.toInt() } }
            return FocusState(
                active = o.optBoolean("active"),
                id = if (o.isNull("id")) "" else o.optString("id"),
                kind = o.optString("kind", "focus").ifBlank { "focus" },
                reason = if (o.isNull("reason")) "" else o.optString("reason"),
                topic = if (o.isNull("topic")) "" else o.optString("topic"),
                startedAt = o.optDouble("startedAt", 0.0).orZero(),
                endsAt = o.optDouble("endsAt", 0.0).orZero(),
                now = o.optDouble("now", 0.0).orZero(),
                apps = o.optJSONArray("apps").strings(),
                graceUntil = o.optDouble("graceUntil", 0.0).orZero(),
                undoUntil = o.optDouble("undoUntil", 0.0).orZero(),
                tries = o.optInt("tries"),
                status = if (o.isNull("status")) "" else o.optString("status"),
                bank = Bank(b.optInt("seconds"), b.optInt("earned"), b.optInt("perUse", 300).takeIf { it > 0 } ?: 300,
                    b.optInt("earnEvery", 1500).takeIf { it > 0 } ?: 1500),
                projection = o.optInt("projection"),
                defaultApps = d.optJSONArray("apps").strings(),
                defaultMinutes = minutes?.takeIf { it.isNotEmpty() } ?: Focus.QUICK,
                neverLock = o.optJSONArray("neverLock").strings(),
                offset = o.optDouble("offset", 0.0).orZero(),
            )
        }

        private fun Double.orZero() = if (isNaN()) 0.0 else this
    }
}

/**
 * The PC's clock as this phone can trust it. Within one boot it runs on `SystemClock.elapsedRealtime()` from
 * the last `focus.state` ([pcAt] at [elapsedAt] ms, boot number [boot]), so changing the phone's date and time
 * neither ends a lock early nor stretches it. After a reboot (or when the boot number is unknown) the elapsed
 * clock restarts, so it falls back to the wall clock plus [offset], i.e. the lock holds until the wall clock
 * reaches the cached endsAt in its own terms; the next `focus.state` anchors it again.
 */
data class FocusClock(val pcAt: Double = 0.0, val elapsedAt: Long = 0, val boot: Int = -1, val offset: Double = 0.0) {
    /** The PC's time now, from the wall clock [wall] (epoch s), [elapsed] (ms since boot) and [bootNow]. */
    fun pcNow(wall: Double, elapsed: Long, bootNow: Int): Double =
        if (pcAt > 0 && boot >= 0 && boot == bootNow && elapsed >= elapsedAt) pcAt + (elapsed - elapsedAt) / 1000.0
        else wall + offset

    /** The same instant as the "phone clock" [FocusState]'s methods take: PC time minus [offset]. */
    fun phoneNow(wall: Double, elapsed: Long, bootNow: Int) = pcNow(wall, elapsed, bootNow) - offset

    fun toJson(): JSONObject = JSONObject().put("pcAt", pcAt).put("elapsedAt", elapsedAt).put("boot", boot).put("offset", offset)

    companion object {
        fun from(o: JSONObject?): FocusClock = if (o == null) FocusClock() else FocusClock(
            o.optDouble("pcAt", 0.0).let { if (it.isNaN()) 0.0 else it }, o.optLong("elapsedAt"), o.optInt("boot", -1),
            o.optDouble("offset", 0.0).let { if (it.isNaN()) 0.0 else it },
        )
    }
}

/** The rules and the words that don't depend on Android. */
object Focus {
    const val MIN_MINUTES = 25
    const val MAX_MINUTES = 240
    const val STEP = 5
    const val GRACE_MAX = 5
    const val REASON_MAX = 120
    val QUICK = listOf(25, 60, 90)

    /**
     * Never locked, whatever the PC's list says: the dialer and contacts, SMS, Google Maps, authenticators,
     * Settings, system UI and Auren itself. The phone adds its launcher, keyboard, default dialer and SMS app,
     * and the apps that look like banking or payments ([financeGuess]).
     */
    val NEVER_LOCK = setOf(
        "app.auren.phone",
        "android", "com.android.systemui", "com.android.settings", "com.google.android.settings.intelligence",
        "com.android.dialer", "com.google.android.dialer", "com.samsung.android.dialer", "com.android.phone",
        "com.android.server.telecom", "com.android.emergency", "com.google.android.apps.safetyhub",
        "com.android.contacts", "com.google.android.contacts", "com.samsung.android.app.contacts",
        "com.android.mms", "com.google.android.apps.messaging", "com.samsung.android.messaging",
        "com.google.android.apps.maps",
        "com.google.android.apps.authenticator2", "com.azure.authenticator", "com.authy.authy",
    )

    fun neverLocked(pkg: String, s: FocusState, exempt: Set<String>) = pkg in NEVER_LOCK || pkg in s.neverLock || pkg in exempt

    /** Grace minutes finishing a session of [minutes] earns: floor((earned + minutes*60) / earnEvery). */
    fun projection(minutes: Int, bank: Bank): Int =
        floor((bank.earned + minutes * 60.0) / max(1, bank.earnEvery)).toInt()

    /** The custom length one step up or down, kept to 25..240 in 5-minute steps. */
    fun step(minutes: Int, by: Int): Int {
        val snapped = (minutes / STEP) * STEP
        return (snapped + by * STEP).coerceIn(MIN_MINUTES, MAX_MINUTES)
    }

    /** The quick picks' names (focus-copy.md, option A). */
    fun pickName(minutes: Int): String = when (minutes) {
        25 -> "Sprint"
        60 -> "Deep"
        90 -> "Block"
        else -> ""
    }

    fun minuteWord(n: Int) = if (n == 1) "minute" else "minutes"

    fun ordinal(n: Int): String {
        val suffix = if (n % 100 in 11..13) "th" else when (n % 10) {
            1 -> "st"
            2 -> "nd"
            3 -> "rd"
            else -> "th"
        }
        return "$n$suffix"
    }

    /** A countdown: 4:05, 59:59, 1:02:03. Rounded up, so it reads 0:00 only at the end. */
    fun clock(seconds: Double): String {
        val s = ceil(max(0.0, seconds)).toLong()
        val h = s / 3600
        val m = (s % 3600) / 60
        val sec = s % 60
        return if (h > 0) String.format(Locale.ROOT, "%d:%02d:%02d", h, m, sec)
        else String.format(Locale.ROOT, "%d:%02d", m, sec)
    }

    /** "3 minutes", "1 minute", "45 seconds": a length for a sentence. */
    fun spoken(seconds: Double): String {
        val s = ceil(max(0.0, seconds)).toInt()
        if (s < 60) return "$s ${if (s == 1) "second" else "seconds"}"
        val m = (s + 30) / 60
        return "$m ${minuteWord(m)}"
    }

    private val FINANCE_WORDS = listOf("bank", "banking", "wallet", "upi", "paytm", "phonepe", "paypal", "venmo",
        "payments", "finance", "fintech", "nbu.paisa", "walletnfcrel", "squareup.cash", "zelle", "revolut", "monzo",
        "netbanking", "mobilebanking", "imobile", "yono", "lotusintouch", "bhim", "npci")

    /** Best effort: the package or the name says banking or payments (Android has no finance category). */
    fun financeGuess(pkg: String, label: String = ""): Boolean {
        val p = pkg.lowercase(Locale.ROOT)
        val l = label.lowercase(Locale.ROOT)
        if (FINANCE_WORDS.any { it in p }) return true
        // "pay" alone is too common in names (Display, Playground): only as its own word or a prefix of the name.
        val words = l.split(Regex("[^a-z0-9]+")).filter { it.isNotEmpty() }
        return words.any { it == "bank" || it == "pay" || it == "wallet" || it == "upi" || it == "banking" } ||
            words.firstOrNull()?.let { it.endsWith("pay") || it.endsWith("bank") } == true ||
            p.split('.').any { it == "pay" || it.endsWith("pay") || it.startsWith("pay") }
    }
}
