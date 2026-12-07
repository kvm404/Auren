package app.auren.phone

import org.json.JSONArray
import org.json.JSONObject
import java.net.URLDecoder

/**
 * Auren's phone protocol, API v1 (docs/phone.md in the Auren repo): what the PC sends, what the phone
 * sends, and the pairing link. Plain Kotlin and org.json only, so it is unit tested off the device.
 */
const val API = 1

private fun octets(host: String): List<Int>? {
    val parts = host.split(".")
    if (parts.size != 4) return null
    val n = parts.map { p -> p.toIntOrNull()?.takeIf { it in 0..255 && p == it.toString() } ?: return null }
    return n
}

/** Tailscale hands out 100.64.0.0/10. */
fun isTailnet(host: String): Boolean {
    val n = octets(host) ?: return false
    return n[0] == 100 && n[1] in 64..127
}

/** A private LAN address (RFC 1918): what the PC listens on for the phone's Wi-Fi. */
fun isPrivateLan(host: String): Boolean {
    val n = octets(host) ?: return false
    return n[0] == 10 || (n[0] == 172 && n[1] in 16..31) || (n[0] == 192 && n[1] == 168)
}

/** The app only ever talks to an address like these, and only over TLS pinned to the PC's certificate. */
fun isPcAddress(host: String) = isTailnet(host) || isPrivateLan(host)

/** How the phone reaches an address, as the app shows it. */
fun pathOf(host: String) = if (isTailnet(host)) "Tailscale" else "Wi-Fi"

/** Whether [host] is on the network [net]/[prefix] (the phone's own Wi-Fi address and its prefix length). */
fun onSubnet(host: String, net: String, prefix: Int): Boolean {
    val a = octets(host) ?: return false
    val b = octets(net) ?: return false
    if (prefix !in 1..32) return false
    val x = a.fold(0L) { acc, o -> acc * 256 + o }
    val y = b.fold(0L) { acc, o -> acc * 256 + o }
    val mask = (0xFFFFFFFFL shl (32 - prefix)) and 0xFFFFFFFFL
    return (x and mask) == (y and mask)
}

/**
 * The order to try the PC's addresses in: a LAN address on the phone's current Wi-Fi first (the short, direct
 * path), then Tailscale, then any other LAN address. Within each, the one that worked last goes first.
 * [wifi] is the phone's own Wi-Fi addresses with their prefix lengths.
 */
fun tryOrder(hosts: List<String>, wifi: List<Pair<String, Int>>, last: String?): List<String> {
    val local = hosts.filter { h -> isPrivateLan(h) && wifi.any { (ip, n) -> onSubnet(h, ip, n) } }
    val tail = hosts.filter(::isTailnet)
    val other = hosts.filter { isPrivateLan(it) && it !in local }
    fun lastFirst(l: List<String>) = l.sortedByDescending { it == last }
    return (lastFirst(local) + lastFirst(tail) + lastFirst(other)).distinct()
}

/**
 * The PC's addresses after a hello on [to] that listed [said]: what the PC listens on now, plus the address that
 * worked. A hello that lists no Tailscale address (the PC's Tailscale is down for a moment) keeps the saved one,
 * so a LAN hello can't erase the only way back from away.
 */
fun mergeHosts(saved: List<String>, said: List<String>, to: String): List<String> {
    if (said.isEmpty()) return saved
    val tail = if (said.any(::isTailnet)) emptyList() else saved.filter(::isTailnet)
    return (said + to + tail).filter(::isPcAddress).distinct()
}

private val FINGERPRINT = Regex("[0-9a-f]{64}")

/**
 * What `auren phone pair` shows:
 * auren://pair?v=1&hosts=100.x.y.z,192.168.0.5&port=8735&code=...&fp=<sha256 of the PC's certificate>&pc=name
 */
data class Pairing(val hosts: List<String>, val port: Int, val code: String, val fp: String, val pc: String) {
    companion object {
        fun parse(text: String): Pairing? {
            val s = text.trim()
            if (!s.startsWith("auren://pair?")) return null
            // A bad percent-escape (from any QR code or web page) is not a pairing link, not a crash.
            val q = try {
                s.substringAfter('?').split('&').mapNotNull {
                    val k = it.substringBefore('=', "")
                    if (k.isEmpty()) null else k to URLDecoder.decode(it.substringAfter('='), "UTF-8")
                }.toMap()
            } catch (_: IllegalArgumentException) {
                return null
            }
            if ((q["v"]?.toIntOrNull() ?: return null) != API) return null
            val hosts = hosts(q["hosts"].orEmpty().split(','))
            val port = q["port"]?.toIntOrNull() ?: return null
            val code = q["code"]?.takeIf { it.isNotBlank() } ?: return null
            val fp = q["fp"]?.lowercase()?.replace(":", "")?.takeIf { FINGERPRINT.matches(it) } ?: return null
            if (hosts.isEmpty() || port !in 1..65535) return null
            return Pairing(hosts, port, code, fp, q["pc"].orEmpty().ifBlank { "PC" })
        }

        /** The addresses the app will use: Tailscale or private LAN ones, nothing else. */
        fun hosts(raw: List<String>) = raw.map(String::trim).filter(::isPcAddress).distinct()
    }
}

/** The PC's state, as the bar plugin and the mascot see it (state.json), plus who owns the turn. */
data class AurenState(
    val state: String = "off",
    val detail: String = "",
    val since: Double = 0.0,
    val brain: String = "",
    val safety: String = "",
    val voice: Boolean = false,
    val origin: String? = null,          // "desk", "phone" or null: nobody has the turn
    val awaiting: Boolean = false,
    val question: String = "",
    val until: Double = 0.0,
    val ask: String = "",                // which question is open: a Yes/No names it, so it can't approve another
    val transcript: String = "",
    val reply: String = "",
    val tool: String = "",
    val remind: Boolean = false,
    val voiceName: String = "",          // the voice Auren speaks in, on the PC and on this phone (Voices.ALL)
    // Who answers and how hard it thinks. "" from an older PC, which can't change them from here.
    val mode: String = "",               // the setting: auto, claude or codex ([brain] is who answers right now)
    val effort: String = "",             // Claude's: low, medium, high, xhigh, max
    val codexEffort: String = "",        // Codex's: minimal, low, medium, high, xhigh
    val codexModel: String = "",         // e.g. gpt-6-luna; "" when the PC doesn't say
    val blindfold: Boolean = false,
    val proactivePaused: String = "",
    val sessionId: String = "",
    val memoryEnabled: Boolean = false,
) {
    val active get() = state in ACTIVE
    val busyAtDesk get() = origin == "desk"
    /** Codex answers now (Codex only, or Auto after Claude's limit): the effort to show and set is Codex's. */
    val codexAnswers get() = mode == "codex" || brain == "codex"

    /** The PC's value of a setting the phone can change (Outgoing.setting's names); null for any other name. */
    fun setting(name: String): String? = when (name) {
        "brain" -> mode
        "effort" -> effort
        "codex-effort" -> codexEffort
        else -> null
    }

    companion object {
        val ACTIVE = setOf("listening", "thinking", "working", "speaking")

        fun from(o: JSONObject) = AurenState(
            state = o.optString("state", "off"),
            detail = o.optString("detail"),
            since = o.optDouble("since", 0.0),
            brain = o.optString("brain"),
            safety = o.optString("safety"),
            voice = o.optBoolean("voice"),
            origin = o.optNullString("origin"),
            awaiting = o.optBoolean("awaiting"),
            question = o.optString("question"),
            until = o.optDouble("until", 0.0),
            ask = o.optString("ask"),
            transcript = o.optString("transcript"),
            reply = o.optString("reply"),
            tool = o.optString("tool"),
            remind = o.optBoolean("remind"),
            voiceName = o.optString("voiceName"),
            mode = o.optString("mode"),
            effort = o.optString("effort"),
            codexEffort = o.optString("codexEffort"),
            codexModel = o.optString("codexModel"),
            blindfold = o.optBoolean("blindfold"),
            proactivePaused = o.optNullString("proactivePaused").orEmpty(),
            sessionId = o.optNullString("sessionId").orEmpty(),
            memoryEnabled = o.optBoolean("memoryEnabled"),
        )
    }
}

/** Codex's model as people say it, like the bar panel: gpt-6-luna is GPT-6 Luna; other names stay as they are. */
fun codexName(model: String): String {
    val parts = model.split("-")
    if (parts.size < 3 || parts[0] != "gpt") return model
    return "GPT-" + parts[1] + " " + parts.drop(2).joinToString(" ") { w -> w.replaceFirstChar { it.uppercase() } }
}

data class InboxFile(val name: String, val size: Long, val mime: String)

data class InboxItem(
    val id: Long,
    val kind: String,                    // text, link, image, file
    val title: String,
    val at: Double,
    val text: String = "",
    val url: String = "",
    val file: InboxFile? = null,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("id", id); put("kind", kind); put("title", title); put("at", at)
        if (text.isNotEmpty()) put("text", text)
        if (url.isNotEmpty()) put("url", url)
        file?.let { put("file", JSONObject().put("name", it.name).put("size", it.size).put("mime", it.mime)) }
    }

    companion object {
        fun from(o: JSONObject): InboxItem? {
            val id = o.optLong("id", 0)
            val kind = o.optString("kind")
            if (id <= 0 || kind !in setOf("text", "link", "image", "file")) return null
            val f = o.optJSONObject("file")?.let {
                InboxFile(it.optString("name", "file"), it.optLong("size"), it.optString("mime", "application/octet-stream"))
            }
            if ((kind == "image" || kind == "file") && f == null) return null
            return InboxItem(id, kind, o.optString("title"), o.optDouble("at", 0.0), o.optString("text"), o.optString("url"), f)
        }
    }
}

data class Device(val id: String, val name: String)

data class ActivityStep(val stepId: String, val phase: String, val label: String, val tool: String = "", val at: Double = 0.0) {
    internal fun toJson(): JSONObject = JSONObject().put("stepId", stepId).put("phase", phase)
        .put("label", label).put("tool", tool).put("at", at)

    companion object {
        fun from(o: JSONObject): ActivityStep? {
            val id = o.optNullString("stepId") ?: return null
            return ActivityStep(id, o.optString("phase"), o.optString("label"), o.optString("tool"), o.optDouble("at", 0.0))
        }
    }
}

data class JobItem(val name: String, val kind: String, val status: String, val startedAt: Double = 0.0, val folder: String = "")
data class ReminderItem(val id: String, val text: String, val due: String)
data class RoutineItem(val id: String, val title: String, val summary: String)
data class MemoryFact(
    val id: String, val text: String, val file: String, val saved: String = "", val used: String = "",
    val pinned: Boolean = false, val inPrompt: Boolean = true, val aged: Boolean = false, val auto: String = "",
)
data class MemorySnapshot(
    val available: Boolean = false, val enabled: Boolean = false, val facts: Int = 0, val auto: Int = 0,
    val toggles: Map<String, Boolean> = emptyMap(), val core: List<MemoryFact> = emptyList(),
    val recent: List<MemoryFact> = emptyList(),
)
data class DeskSnapshot(
    val observedAt: Double = 0.0, val state: AurenState = AurenState(), val jobsAvailable: Boolean = false,
    val jobs: List<JobItem> = emptyList(), val reminders: List<ReminderItem> = emptyList(),
    val routines: List<RoutineItem> = emptyList(), val memory: MemorySnapshot = MemorySnapshot(),
)
data class HistoryEntry(
    val id: String, val at: Double, val transcript: String, val reply: String, val tools: List<String> = emptyList(),
    val brain: String = "", val thinkS: Double = 0.0,
)

internal fun <T> JSONArray?.objects(parse: (JSONObject) -> T?): List<T> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it)?.let(parse) }

internal fun JSONArray?.strings(): List<String> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { opt(it) as? String }

private fun memoryFact(o: JSONObject): MemoryFact? = o.optNullString("id")?.let { id ->
    MemoryFact(id, o.optString("text"), o.optString("file"), o.optNullString("saved").orEmpty(),
        o.optNullString("used").orEmpty(), o.optBoolean("pinned"), o.optBoolean("inPrompt", true),
        o.optBoolean("aged"), o.optNullString("auto").orEmpty())
}

private fun memorySnapshot(o: JSONObject): MemorySnapshot {
    val toggles = o.optJSONObject("toggles")
    return MemorySnapshot(o.optBoolean("available"), o.optBoolean("enabled"), o.optInt("facts"), o.optInt("auto"),
        toggles?.keys()?.asSequence()?.associateWith { toggles.optBoolean(it) }.orEmpty(),
        o.optJSONArray("core").objects(::memoryFact), o.optJSONArray("recent").objects(::memoryFact))
}

private fun deskSnapshot(o: JSONObject) = DeskSnapshot(
    observedAt = o.optDouble("observedAt", 0.0),
    state = o.optJSONObject("state")?.let(AurenState::from) ?: AurenState(),
    jobsAvailable = o.optBoolean("jobsAvailable"),
    jobs = o.optJSONArray("jobs").objects {
        JobItem(it.optString("name"), it.optString("kind"), it.optString("status"), it.optDouble("startedAt", 0.0), it.optString("folder"))
    },
    reminders = o.optJSONArray("reminders").objects { ReminderItem(it.optString("id"), it.optString("text"), it.optString("due")) },
    routines = o.optJSONArray("routines").objects { RoutineItem(it.optString("id"), it.optString("title"), it.optString("summary")) },
    memory = o.optJSONObject("memory")?.let(::memorySnapshot) ?: MemorySnapshot(),
)

/** A message from the PC. */
sealed interface Incoming {
    data class Hello(
        val api: Int, val pc: String, val device: Device?, val inboxLast: Long, val state: AurenState,
        val addrs: List<String> = emptyList(), val caps: Set<String> = emptySet(), val sessionId: String = "",
    ) : Incoming
    data class TurnActivity(val id: String, val seq: Int, val step: ActivityStep) : Incoming
    data class DeskSnapshotMsg(val id: String, val snapshot: DeskSnapshot) : Incoming
    data class HistoryPage(val id: String, val sessionId: String, val items: List<HistoryEntry>) : Incoming
    data class State(val state: AurenState) : Incoming
    data class Reply(val id: String, val text: String, val at: Double) : Incoming
    data class Inbox(val item: InboxItem) : Incoming
    data class Ack(val id: String, val status: String, val duplicate: Boolean) : Incoming {
        val ok get() = status == "ok" || status.startsWith("approved") || status.startsWith("dropped") ||
            status.startsWith("heard") || status == "cancelled"
        val busy get() = status == "busy"
    }
    data class Busy(val id: String, val owner: String) : Incoming
    /** The PC has no reply for this request and never will (it restarted, or the reply expired). */
    data class Lost(val id: String) : Incoming
    /** The request's turn ended without a reply (nothing was heard, or it was stopped). */
    data class Ended(val id: String) : Incoming
    data object Revoked : Incoming
    data class Error(val id: String, val error: String) : Incoming
    data class Pong(val id: String) : Incoming
    /** Auren offers to show the PC's screen ([action] "start") or stopped showing it ("stop"). */
    data class ScreenOffer(val id: String, val action: String, val monitor: String) : Incoming
    /** Phone control: one action for [HandsService] to do here; answered with [Outgoing.controlResult]. */
    data class Control(val id: String, val body: JSONObject) : Incoming
    /** Focus Lock's state, after every change and on connect. Its offset is set when it is taken ([FocusEngine]). */
    data class FocusUpdate(val state: FocusState) : Incoming
    /** The PC asks this phone for something ([op] with [args]); answered with [Outgoing.phoneRes] and the same id. */
    data class PhoneReq(val id: String, val op: String, val args: JSONObject) : Incoming
    /** Something Auren would say, as a notification here while the user is away from the PC. */
    data class Alert(val alert: PhoneAlert) : Incoming
    /** The alert was answered another way, or expired: its notification goes. */
    data class AlertClear(val id: String) : Incoming

    companion object {
        /** null for anything this version doesn't know (a newer PC may send more). */
        fun parse(text: String): Incoming? {
            val o = try { JSONObject(text) } catch (_: Exception) { return null }
            return when (o.optString("type")) {
                "hello" -> Hello(
                    o.optInt("api"), o.optString("pc"),
                    o.optJSONObject("device")?.let { Device(it.optString("id"), it.optString("name")) },
                    o.optLong("inboxLast"), AurenState.from(o.optJSONObject("state") ?: JSONObject()),
                    o.optJSONArray("addrs")?.let { a ->
                        Pairing.hosts((0 until a.length()).mapNotNull { a.optJSONObject(it)?.optString("ip") })
                    }.orEmpty(), o.optJSONArray("caps").strings().toSet(), o.optNullString("sessionId").orEmpty(),
                )
                "turn.activity" -> ActivityStep.from(o)?.let { TurnActivity(o.optString("id"), o.optInt("seq"), it) }
                "desk.snapshot" -> DeskSnapshotMsg(o.optString("id"), deskSnapshot(o))
                "history.page" -> HistoryPage(o.optString("id"), o.optString("sessionId"), o.optJSONArray("items").objects {
                    val id = it.optNullString("id") ?: return@objects null
                    HistoryEntry(id, it.optDouble("at", 0.0), it.optString("transcript"), it.optString("reply"),
                        it.optJSONArray("tools").strings(), it.optString("brain"), it.optDouble("thinkS", 0.0))
                })
                "state" -> State(AurenState.from(o))
                "reply" -> Reply(o.optString("id"), o.optString("text"), o.optDouble("at", 0.0))
                "inbox" -> o.optJSONObject("item")?.let(InboxItem::from)?.let(::Inbox)
                "ack" -> Ack(o.optString("id"), o.optString("status"), o.optBoolean("duplicate"))
                "busy" -> Busy(o.optString("id"), o.optString("owner", "desk"))
                "lost" -> Lost(o.optString("id"))
                "ended" -> Ended(o.optString("id"))
                "revoked" -> Revoked
                "error" -> Error(o.optString("id"), o.optString("error"))
                "pong" -> Pong(o.optString("id"))
                "screen.offer" -> o.optString("action").takeIf { it == "start" || it == "stop" }
                    ?.let { ScreenOffer(o.optString("id"), it, o.optString("monitor")) }
                "control" -> Control(o.optString("id"), o)
                "focus.state" -> FocusUpdate(FocusState.from(o))
                "phone.req" -> o.optNullString("id")?.let { PhoneReq(it, o.optString("op"), o.optJSONObject("args") ?: JSONObject()) }
                "alert" -> PhoneAlert.from(o)?.let(::Alert)
                "alert.clear" -> o.optNullString("id")?.let(::AlertClear)
                else -> null
            }
        }
    }
}

/**
 * Messages to the PC. Requests with an id are acked; resending one the PC already took is harmless. An answer
 * is never resent: it is only for the question it names, and only while connected.
 */
object Outgoing {
    fun deskGet(id: String) = obj("desk.get").put("id", id).toString()
    fun historyGet(id: String, limit: Int = 40) = obj("history.get").put("id", id).put("limit", limit).toString()
    fun memoryPin(id: String, factId: String, on: Boolean) =
        obj("memory.pin").put("id", id).put("factId", factId).put("on", on).toString()
    fun memoryDelete(id: String, factId: String) = obj("memory.delete").put("id", id).put("factId", factId).toString()
    fun memoryToggle(id: String, key: String, on: Boolean) =
        obj("memory.toggle").put("id", id).put("key", key).put("on", on).toString()
    fun routineRun(id: String, routine: String) = obj("routine.run").put("id", id).put("routine", routine).toString()

    fun ask(id: String, text: String) = obj("ask").put("id", id).put("text", text).toString()
    fun talkStart(id: String, handsFree: Boolean, fresh: Boolean = false) =
        obj("talk.start").put("id", id).put("handsFree", handsFree).put("fresh", fresh).toString()
    fun talkStop() = obj("talk.stop").toString()
    fun cancel() = obj("cancel").toString()
    fun answer(id: String, yes: Boolean, ask: String) = obj("answer").put("id", id).put("yes", yes).put("ask", ask).toString()
    /** After a reconnect: the requests still waiting for a reply. Each gets it, or "lost". */
    fun resume(ids: List<String>) = obj("resume").put("ids", org.json.JSONArray(ids)).toString()
    fun sync(after: Long) = obj("sync").put("after", after).toString()
    fun ping(id: String) = obj("ping").put("id", id).toString()
    /** Speak in [name] from now on, on the PC and on this phone. Acked; the next state carries it. */
    fun voiceSet(id: String, name: String) = obj("voice.set").put("id", id).put("name", name).toString()
    /** Start a fresh conversation on the PC. Acked; the next state follows. */
    fun forget(id: String) = obj("forget").put("id", id).toString()
    /** [name] is brain, effort or codex-effort. Acked "ok" or "error: why"; the next state carries the value. */
    fun setting(id: String, name: String, value: String) =
        obj("setting").put("id", id).put("name", name).put("value", value).toString()

    /** POST /v1/share. `data` is base64, for an image. */
    fun share(id: String, kind: String, action: String, text: String, note: String, data: String? = null, mime: String? = null) =
        JSONObject().put("id", id).put("kind", kind).put("action", action).put("text", text).put("note", note).apply {
            if (data != null) { put("data", data); put("mime", mime ?: "image/png") }
        }.toString()

    /** Phone control is on (the accessibility service runs) or off: the PC sends actions only while on. */
    fun controlReady(on: Boolean) = obj("control.ready").put("on", on).toString()
    /** The answer to a control action: [out] holds ok and the screen, or ok=false and the error. */
    fun controlResult(id: String, out: JSONObject) = out.put("type", "control.result").put("id", id).toString()

    // --- Focus Lock (acked like any request) ---
    fun focusStart(id: String, minutes: Int, reason: String, apps: List<String>, kind: String = "focus", topic: String = "") =
        obj("focus.start").put("id", id).put("minutes", minutes).put("reason", reason).put("apps", JSONArray(apps))
            .put("kind", kind).put("topic", topic).toString()
    // [session]: the `focus.state` id the phone showed; the PC refuses a request for a session that has ended.
    fun focusUndo(id: String, session: String) = obj("focus.undo").put("id", id).put("session", session).toString()
    fun focusExtend(id: String, minutes: Int, session: String) =
        obj("focus.extend").put("id", id).put("minutes", minutes).put("session", session).toString()
    fun focusGrace(id: String, minutes: Int, session: String) =
        obj("focus.grace").put("id", id).put("minutes", minutes).put("session", session).toString()
    fun focusGraceEnd(id: String, session: String) = obj("focus.grace.end").put("id", id).put("session", session).toString()
    /** A locked app was opened. Not acked. */
    fun focusAttempt(id: String, pkg: String) = obj("focus.attempt").put("id", id).put("pkg", pkg).toString()

    /** The answer to a `phone.req`: [out] holds ok and the result's fields, or ok=false and the error. */
    fun phoneRes(id: String, out: JSONObject) = out.put("type", "phone.res").put("id", id).toString()
    /** [signature]: for a biometric action, the approval key's signature over [ApprovalKey.message]. */
    fun alertAction(id: String, action: String, biometric: Boolean, signature: String? = null) =
        obj("alert.action").put("id", id).put("action", action).put("biometric", biometric)
            .apply { if (signature != null) put("signature", signature) }.toString()
    /** This phone's approval key (base64 X.509 SubjectPublicKeyInfo DER), sent on every connect. Acked. */
    fun keyRegister(id: String, publicKey: String) =
        obj("key.register").put("id", id).put("publicKey", publicKey).put("alg", "ES256").toString()
    /** An optional push, not acked: "ring.stopped", "notification". */
    fun phoneEvent(event: String, extra: JSONObject = JSONObject()) = extra.put("type", "phone.event").put("event", event).toString()

    private fun obj(type: String) = JSONObject().put("type", type)
}

/** A button on an alert. [biometric]: the phone signs it with its approval key, behind a strong biometric. */
data class AlertButton(val id: String, val label: String, val biometric: Boolean = false)

data class PhoneAlert(
    val id: String, val kind: String, val title: String, val body: String, val actions: List<AlertButton>,
    val ask: String = "", val ttl: Int = 0,
    /** For an approval: base64 of 32 random bytes the signature covers, single-use. */
    val challenge: String = "",
) {
    /** The same fields as the `alert` message, so a button can carry the whole alert. */
    fun toJson(): JSONObject = JSONObject().put("type", "alert").put("id", id).put("kind", kind).put("title", title)
        .put("body", body).put("ask", ask).put("ttl", ttl).put("challenge", challenge)
        .put("actions", JSONArray(actions.map { JSONObject().put("id", it.id).put("label", it.label).put("biometric", it.biometric) }))

    /** Everything the user is asked to approve: the body, and the question when the body doesn't hold it. */
    val question: String get() = if (ask.isBlank() || ask.trim() in body) body else listOf(body, ask).filter { it.isNotBlank() }.joinToString("\n\n")

    companion object {
        fun from(o: JSONObject): PhoneAlert? {
            val id = o.optNullString("id") ?: return null
            val actions = o.optJSONArray("actions").objects { a ->
                a.optNullString("id")?.let { AlertButton(it, a.optString("label").ifBlank { it }, a.optBoolean("biometric")) }
            }
            return PhoneAlert(id, o.optString("kind", "info"), o.optString("title"), o.optString("body"), actions,
                o.optNullString("ask").orEmpty(), o.optInt("ttl"), o.optNullString("challenge").orEmpty())
        }
    }
}

private fun JSONObject.optNullString(key: String): String? =
    if (!has(key) || isNull(key)) null else optString(key).ifEmpty { null }

// --- the PC's screen, live (/v1/screen) ----------------------------------------------------------------

data class ScreenMonitor(val name: String, val width: Int, val height: Int, val focused: Boolean = false)

/** A JSON message on /v1/screen, from the PC. */
sealed interface ScreenMessage {
    /** The stream (re)starts on [monitor], [width] x [height]. */
    data class Info(val monitors: List<ScreenMonitor>, val monitor: String, val width: Int, val height: Int,
                    val codec: String) : ScreenMessage
    /** Nothing will be shown (Blindfold, no recorder, a Mac). */
    data class Error(val error: String) : ScreenMessage
    /** The stream ended (Stop, Blindfold, another phone, the recorder ended). */
    data class Stopped(val reason: String) : ScreenMessage

    companion object {
        fun parse(text: String): ScreenMessage? {
            val o = try { JSONObject(text) } catch (_: Exception) { return null }
            return when (o.optString("type")) {
                "screen.info" -> Info(
                    o.optJSONArray("monitors").objects { m ->
                        m.optNullString("name")?.let {
                            ScreenMonitor(it, m.optInt("width"), m.optInt("height"), m.optBoolean("focused"))
                        }
                    },
                    o.optString("monitor"), o.optInt("width"), o.optInt("height"), o.optString("codec", "h264"),
                )
                "screen.error" -> Error(o.optString("error"))
                "screen.stopped" -> Stopped(o.optString("reason"))
                else -> null
            }
        }
    }
}

object ScreenOutgoing {
    fun switch(monitor: String) = JSONObject().put("type", "screen.switch").put("monitor", monitor).toString()
    fun stop() = JSONObject().put("type", "screen.stop").toString()
}

/** One binary frame of /v1/screen: `[flags: 1][size: 4, big-endian][payload]`, the payload Annex-B H.264. */
class ScreenFrame(val flags: Int, val data: ByteArray) {
    val isConfig get() = flags and CONFIG != 0
    val isKey get() = flags and KEY != 0
    val isFormat get() = flags and FORMAT != 0

    /** A FORMAT frame's video size. */
    fun size(): Pair<Int, Int>? {
        if (!isFormat || data.size < 4) return null
        val w = (data[0].toInt() and 0xff shl 8) or (data[1].toInt() and 0xff)
        val h = (data[2].toInt() and 0xff shl 8) or (data[3].toInt() and 0xff)
        return if (w > 0 && h > 0) w to h else null
    }

    companion object {
        const val CONFIG = 1
        const val KEY = 2
        const val FORMAT = 4

        /** null for a frame whose size doesn't match its header. */
        fun parse(b: ByteArray): ScreenFrame? {
            if (b.size < 5) return null
            val size = ((b[1].toLong() and 0xff) shl 24) or ((b[2].toLong() and 0xff) shl 16) or
                ((b[3].toLong() and 0xff) shl 8) or (b[4].toLong() and 0xff)
            if (size != (b.size - 5).toLong()) return null
            return ScreenFrame(b[0].toInt() and 0xff, b.copyOfRange(5, b.size))
        }
    }
}

/** The offsets of the first byte after each Annex-B start code (00 00 01) in [b]. */
fun nalStarts(b: ByteArray): List<Int> {
    val out = mutableListOf<Int>()
    var i = 0
    while (i + 2 < b.size) {
        if (b[i] == 0.toByte() && b[i + 1] == 0.toByte() && b[i + 2] == 1.toByte()) {
            out += i + 3
            i += 3
        } else {
            i++
        }
    }
    return out
}

/** The SPS and the PPS of a CONFIG frame, each with a 4-byte start code (MediaCodec's csd-0 and csd-1). */
fun codecConfig(data: ByteArray): Pair<ByteArray, ByteArray>? {
    val starts = nalStarts(data)
    var sps: ByteArray? = null
    var pps: ByteArray? = null
    for ((i, start) in starts.withIndex()) {
        if (start >= data.size) continue
        // A unit ends at the next start code, without the zero bytes before it.
        var end = if (i + 1 < starts.size) starts[i + 1] - 3 else data.size
        while (end > start && data[end - 1] == 0.toByte()) end--
        val unit = byteArrayOf(0, 0, 0, 1) + data.copyOfRange(start, end)
        when (data[start].toInt() and 0x1f) {
            7 -> if (sps == null) sps = unit
            8 -> if (pps == null) pps = unit
        }
    }
    return if (sps != null && pps != null) sps to pps else null
}

/**
 * The zoom and pan of the screen on the phone (Flux's DesktopViewport). At scale 1 the video fits the view with
 * its own shape; a video point (x, y) at scale 1 shows at (x * scale + offsetX, y * scale + offsetY).
 */
data class ScreenViewport(
    val viewWidth: Float, val viewHeight: Float, val videoWidth: Int, val videoHeight: Int,
    val scale: Float = 1f, val offsetX: Float = 0f, val offsetY: Float = 0f,
) {
    private val fit: Float = if (videoWidth <= 0 || videoHeight <= 0) 1f
        else minOf(viewWidth / videoWidth, viewHeight / videoHeight)
    val fitWidth get() = videoWidth * fit
    val fitHeight get() = videoHeight * fit
    val fitLeft get() = (viewWidth - fitWidth) / 2
    val fitTop get() = (viewHeight - fitHeight) / 2

    /** Zoom by [factor] around ([focusX], [focusY]) and move by ([panX], [panY]); the video stays on the view. */
    fun zoom(factor: Float, focusX: Float, focusY: Float, panX: Float = 0f, panY: Float = 0f): ScreenViewport {
        val next = (scale * factor).coerceIn(1f, MAX_SCALE)
        val x = focusX - (focusX - offsetX) / scale * next + panX
        val y = focusY - (focusY - offsetY) / scale * next + panY
        return copy(scale = next, offsetX = x, offsetY = y).clamped()
    }

    /** Move by ([dx], [dy]) view pixels. */
    fun pan(dx: Float, dy: Float): ScreenViewport = copy(offsetX = offsetX + dx, offsetY = offsetY + dy).clamped()

    /** The viewport for a new view or video size, at scale 1. */
    fun resized(viewWidth: Float, viewHeight: Float, videoWidth: Int, videoHeight: Int): ScreenViewport =
        if (viewWidth == this.viewWidth && viewHeight == this.viewHeight && videoWidth == this.videoWidth &&
            videoHeight == this.videoHeight) this
        else ScreenViewport(viewWidth, viewHeight, videoWidth, videoHeight)

    /** Back to scale 1, or zoomed 2.5x around a point (a double tap). */
    fun toggle(focusX: Float, focusY: Float): ScreenViewport =
        if (scale > 1f) copy(scale = 1f, offsetX = 0f, offsetY = 0f) else zoom(2.5f, focusX, focusY)

    private fun clamped(): ScreenViewport {
        fun axis(offset: Float, start: Float, length: Float, view: Float): Float {
            val shown = length * scale
            if (shown <= view) return (view - shown) / 2 - start * scale
            return offset.coerceIn(view - (start + length) * scale, -start * scale)
        }
        return copy(offsetX = axis(offsetX, fitLeft, fitWidth, viewWidth), offsetY = axis(offsetY, fitTop, fitHeight, viewHeight))
    }

    companion object {
        const val MAX_SCALE = 6f
    }
}
