package app.auren.phone

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.util.Base64
import android.widget.Toast
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject

/**
 * What Auren would say while the user is away from the PC, as a notification here: an agent finished, a
 * reminder, an approval. Each button opens [AlertActivity], which signs an approval with the phone's
 * [ApprovalKey] behind a strong biometric, and answers the PC with `alert.action`. A notification with
 * buttons stays until the PC clears it or acks an answer as final; a busy or failed answer shows why on it.
 *
 * One alert per id is authoritative here: the last the PC sent (its challenge, its absolute deadline). An
 * activity opened from an older copy (a replaced challenge) or after the PC cleared it can't answer, and
 * nothing it holds is ever posted again. Main thread only.
 */
object Alerts {
    private const val CHANNEL = "alerts"
    private const val CHANNEL_APPROVAL = "approvals"
    /** Every alert is its own notification: the tag is the whole alert id, the id is always this. */
    private const val NOTE = 1

    /** An alert as the PC last sent it, and when it stops counting (epoch ms; 0: no end). */
    private class Entry(val alert: PhoneAlert, val deadline: Long)

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    /** The alerts on screen, by id: a busy or failed answer shows its reason on the same notification. */
    private val live = HashMap<String, Entry>()
    /** Ids the PC cleared (or acked as final): a late activity or retry never brings them back. */
    private val cleared = LinkedHashSet<String>()
    /** Answers sent and waiting for the PC's ack, by alert id: each keeps the link (not a screen) until the ack or a timeout. */
    private val waiting = HashMap<String, Job>()

    /** A new `alert` from the PC: it replaces any older copy of the same id (and its challenge). */
    fun show(ctx: Context, a: PhoneAlert) {
        cleared.remove(a.id)
        val e = Entry(a, if (a.ttl > 0) System.currentTimeMillis() + a.ttl * 1000L else 0L)
        live[a.id] = e
        post(ctx, e)
    }

    /**
     * The alert an activity opened from [a] may answer: the live one when it is that same alert (id and
     * challenge), null when it's stale (replaced, cleared, or past [deadline]). After a restart (nothing live,
     * nothing cleared) the activity's copy is adopted, with the deadline the notification carried.
     */
    fun current(a: PhoneAlert, deadline: Long): PhoneAlert? {
        val e = live[a.id]
        val now = System.currentTimeMillis()
        return when (alertStanding(e?.alert, e?.deadline ?: deadline, a, a.id in cleared, now)) {
            Standing.LIVE -> e!!.alert
            Standing.ADOPT -> a.also { live[a.id] = Entry(a, deadline) }
            Standing.STALE -> null
        }
    }

    /** A live approval for the open question [askId] (the state's `ask`) that takes a fingerprint, or null. */
    fun approvalFor(askId: String): PhoneAlert? =
        live[APPROVAL + askId]?.alert?.takeIf { askId.isNotEmpty() && it.actions.any { b -> b.biometric } }

    /** Opens [a]'s review (its fingerprint button), as the notification's body tap does. */
    fun review(ctx: Context, a: PhoneAlert): Intent? {
        val btn = a.actions.firstOrNull { it.biometric } ?: return null
        return intent(ctx, a, btn.id, live[a.id]?.deadline ?: 0L, "open")
    }

    private fun intent(ctx: Context, a: PhoneAlert, action: String, deadline: Long, kind: String) =
        Intent(ctx, AlertActivity::class.java)
            // The data makes each alert's each button its own PendingIntent (extras don't count for that).
            .setData(Uri.Builder().scheme("auren-alert").authority(kind).appendPath(a.id).appendPath(action).build())
            .putExtra(AlertActivity.ALERT, a.toJson().toString())
            .putExtra(AlertActivity.ACTION, action)
            .putExtra(AlertActivity.DEADLINE, deadline)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)

    /** Posts [e] (again), with [status] when an answer didn't take; past its deadline it's dropped instead. */
    private fun post(ctx: Context, e: Entry, status: String = "") {
        val a = e.alert
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        val left = if (e.deadline > 0) e.deadline - System.currentTimeMillis() else 0L
        if (e.deadline > 0 && left <= 0) {
            live.remove(a.id)
            nm.cancel(a.id, NOTE)
            return
        }
        if (Build.VERSION.SDK_INT >= 33 &&
            ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Alerts while away", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "What Auren would say at your PC while you're away from it"
            })
        }
        if (nm.getNotificationChannel(CHANNEL_APPROVAL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL_APPROVAL, "Approvals", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Something Auren asks you to approve"
            })
        }
        // An approval shows only that one waits (it may be on the lock screen): what it asks is read in the
        // review, behind the tap, and in the fingerprint prompt. Its body tap opens that review, not Home.
        val approval = a.actions.any { it.biometric }
        val open = if (approval) {
            PendingIntent.getActivity(ctx, 0, review(ctx, a)!!, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        } else {
            PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }
        val short = if (approval) FINGERPRINT else a.body
        val text = if (approval) status.ifBlank { short }
            else if (status.isBlank()) a.question else status + "\n\n" + a.question
        val b = Notification.Builder(ctx, if (a.kind == "approval" || approval) CHANNEL_APPROVAL else CHANNEL)
            .setSmallIcon(R.drawable.ic_tile)
            .setContentTitle(a.title.ifBlank { "Auren" })
            .setContentText(status.ifBlank { short })
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open)
            .setAutoCancel(a.actions.isEmpty())
            .setOnlyAlertOnce(true)
            .setCategory(if (a.kind == "reminder") Notification.CATEGORY_REMINDER else Notification.CATEGORY_MESSAGE)
        if (left > 0) b.setTimeoutAfter(left)
        a.actions.take(3).forEach { btn ->
            val pi = PendingIntent.getActivity(ctx, 0, intent(ctx, a, btn.id, e.deadline, "action"),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            b.addAction(Notification.Action.Builder(null, btn.label, pi).build())
        }
        runCatching { nm.notify(a.id, NOTE, b.build()) }
    }

    /** The PC answered it another way, or it expired, or the PC took the answer as final. */
    fun clear(ctx: Context, id: String) {
        live.remove(id)
        cleared += id
        while (cleared.size > 100) cleared.remove(cleared.first())
        release(id)
        ctx.getSystemService(NotificationManager::class.java)?.cancel(id, NOTE)
    }

    /**
     * `alert.action` for the live alert [id] (with [challenge]) went out: keep the link until the PC acks it.
     * The live alert stays as the PC sent it; a retry posts that one.
     */
    fun sent(ctx: Context, id: String, challenge: String) {
        if (live[id]?.alert?.challenge != challenge) return
        if (waiting.containsKey(id)) return
        Remote.keep()
        val app = ctx.applicationContext
        waiting[id] = scope.launch {
            delay(ACK_WAIT)
            if (waiting.remove(id) != null) {
                Remote.unkeep()
                live[id]?.let { post(app, it, "Your PC didn't answer. Try again.") }
            }
        }
    }

    /** The PC's ack (or error) for [id]: true when it answered an alert's button. */
    fun onAck(ctx: Context, id: String, status: String): Boolean {
        if (!waiting.containsKey(id)) return false
        release(id)
        val why = ackProblem(status)
        if (why == null) clear(ctx, id) else live[id]?.let { post(ctx, it, why) }
        return true
    }

    private fun release(id: String) {
        waiting.remove(id)?.let {
            it.cancel()
            Remote.unkeep()
        }
    }

    private const val APPROVAL = "approval-"        // the PC's approval alert ids: this, then the question's ask id
    private const val FINGERPRINT = "Fingerprint required"
}

enum class Standing { LIVE, ADOPT, STALE }

/**
 * Whether an activity opened from [asked] may answer it. [live]: the alert the phone holds under that id (null
 * after a restart, or once cleared), [deadline] its end (epoch ms, 0: none), [cleared]: the PC cleared that id.
 * Only the same challenge answers a live alert; a cleared one never comes back; a restart adopts the asker's copy
 * until its deadline.
 */
fun alertStanding(live: PhoneAlert?, deadline: Long, asked: PhoneAlert, cleared: Boolean, now: Long): Standing = when {
    deadline in 1..now -> Standing.STALE
    live != null -> if (live.id == asked.id && live.challenge == asked.challenge) Standing.LIVE else Standing.STALE
    cleared -> Standing.STALE
    else -> Standing.ADOPT
}

/**
 * Why an ack for an alert's answer leaves the notification up, in words for it; null when the status is
 * final (approved, denied, refused, or a plain ok) and the notification goes (protocol-v2 §5).
 */
fun ackProblem(status: String): String? {
    val s = status.trim()
    if (s == "ok" || s.startsWith("ok:") || FINAL_ACKS.any { s == it || s.startsWith("$it:") || s.startsWith("$it ") }) return null
    if (s == "busy") return "Auren is busy. Try again in a moment."
    val why = s.removePrefix("error:").trim().ifBlank { "Your PC couldn't take that." }
    return why.replaceFirstChar { it.uppercase() }
}

private val FINAL_ACKS = listOf("approved", "denied", "refused")

/**
 * An alert's button (or an approval's body tap). An approval (a biometric button) first shows the whole
 * question, then a strong biometric prompt (no screen-lock fallback) that unlocks the [ApprovalKey] to sign
 * it; anything else is sent as it is. Each step first asks [Alerts.current]: a copy the PC has replaced (a new
 * challenge) or cleared stops here. Keeps the link itself (not a screen), since the app may not be running.
 */
class AlertActivity : Activity() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var holding = false
    private var cancel: CancellationSignal? = null
    private var deadline = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val a = intent.getStringExtra(ALERT)?.let { runCatching { PhoneAlert.from(JSONObject(it)) }.getOrNull() }
        val action = intent.getStringExtra(ACTION)
        deadline = intent.getLongExtra(DEADLINE, 0L)
        val button = a?.actions?.firstOrNull { it.id == action }
        if (a == null || button == null) return finish()
        val live = Alerts.current(a, deadline) ?: return fail(STALE)
        Remote.keep()
        holding = true
        if (button.biometric) review(live, button) else answer(live, button.id, biometric = false, signature = null)
    }

    /** Still the alert the PC holds open (not replaced or cleared since this opened): else says so and closes. */
    private fun still(a: PhoneAlert): Boolean {
        if (Alerts.current(a, deadline) != null) return true
        fail(STALE)
        return false
    }

    /** The whole question first, so the fingerprint approves what was read. */
    private fun review(a: PhoneAlert, button: AlertButton) {
        val other = a.actions.firstOrNull { !it.biometric }
        AlertDialog.Builder(this)
            .setTitle(a.title.ifBlank { "Approve on your PC" })
            .setMessage(a.question)
            .setPositiveButton(button.label) { _, _ -> if (still(a)) confirm(a, button) }
            .apply { if (other != null) setNeutralButton(other.label) { _, _ -> if (still(a)) answer(a, other.id, false, null) } }
            .setNegativeButton("Cancel") { _, _ -> finish() }
            .setOnCancelListener { finish() }
            .show()
    }

    private fun confirm(a: PhoneAlert, button: AlertButton) {
        if (a.challenge.isBlank()) return fail("This approval can't be signed on the phone. Approve it at your PC.")
        val signature = when (val s = ApprovalKey.signer(this)) {
            is ApprovalKey.Signer.Missing -> return fail(s.why)
            is ApprovalKey.Signer.Ready -> s.signature
        }
        val b = BiometricPrompt.Builder(this)
            .setTitle(a.title.ifBlank { "Approve on your PC" })
            .setSubtitle("Your fingerprint signs this for your PC.")
            .setDescription(a.question)
            .setNegativeButton("Cancel", mainExecutor) { _, _ -> finish() }
        if (Build.VERSION.SDK_INT >= 30) b.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
        val signal = CancellationSignal()
        cancel = signal
        try {
            b.build().authenticate(BiometricPrompt.CryptoObject(signature), signal, mainExecutor,
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                        if (!still(a)) return
                        val signed = try {
                            val sig = result.cryptoObject?.signature ?: error("no signature")
                            sig.update(ApprovalKey.message(a.id, button.id, a.challenge))
                            Base64.encodeToString(sig.sign(), Base64.NO_WRAP)
                        } catch (_: Exception) {
                            return fail("Couldn't sign the approval. Try again.")
                        }
                        answer(a, button.id, biometric = true, signature = signed)
                    }

                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                        // Cancel (the negative button) calls its own listener, not this.
                        if (errorCode != BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED &&
                            errorCode != BiometricPrompt.BIOMETRIC_ERROR_CANCELED) {
                            Toast.makeText(this@AlertActivity, errString, Toast.LENGTH_LONG).show()
                        }
                        finish()
                    }
                })
        } catch (_: Exception) {
            fail(ApprovalKey.NO_BIOMETRIC)
        }
    }

    private fun fail(why: String) {
        Toast.makeText(this, why, Toast.LENGTH_LONG).show()
        finish()
    }

    private fun answer(a: PhoneAlert, action: String, biometric: Boolean, signature: String?) {
        scope.launch {
            val up = withTimeoutOrNull(10_000) { Remote.link.first { it.kind == LinkKind.CONNECTED } } != null
            // The wait may have let a new challenge or a clear arrive: only the alert still live is answered.
            if (Alerts.current(a, deadline) == null) return@launch fail(STALE)
            if (up && Remote.sendRaw(Outgoing.alertAction(a.id, action, biometric, signature))) {
                Alerts.sent(applicationContext, a.id, a.challenge)
            } else {
                Toast.makeText(this@AlertActivity, "Couldn't reach your PC. Try again when it's on.", Toast.LENGTH_LONG).show()
            }
            finish()
        }
    }

    override fun onDestroy() {
        cancel?.cancel()
        scope.cancel()
        if (holding) {
            holding = false
            Remote.unkeep()
        }
        super.onDestroy()
    }

    companion object {
        const val ALERT = "alert"
        const val ACTION = "action"
        const val DEADLINE = "deadline"
        private const val STALE = "That request has changed or is over. Use the newest notification."
    }
}

private const val ACK_WAIT = 20_000L
