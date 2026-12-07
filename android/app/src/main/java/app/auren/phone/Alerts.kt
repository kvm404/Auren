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
 */
object Alerts {
    private const val CHANNEL = "alerts"
    private const val CHANNEL_APPROVAL = "approvals"
    /** Every alert is its own notification: the tag is the whole alert id, the id is always this. */
    private const val NOTE = 1

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    /** The alerts on screen, by id: a busy or failed answer shows its reason on the same notification. */
    private val live = HashMap<String, PhoneAlert>()
    /** Answers sent and waiting for the PC's ack, by alert id: each holds the link open until the ack or a timeout. */
    private val waiting = HashMap<String, Job>()

    fun show(ctx: Context, a: PhoneAlert, status: String = "") {
        live[a.id] = a
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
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
        val open = PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val text = if (status.isBlank()) a.question else status + "\n\n" + a.question
        val b = Notification.Builder(ctx, if (a.kind == "approval") CHANNEL_APPROVAL else CHANNEL)
            .setSmallIcon(R.drawable.ic_tile)
            .setContentTitle(a.title.ifBlank { "Auren" })
            .setContentText(status.ifBlank { a.body })
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open)
            .setAutoCancel(a.actions.isEmpty())
            .setOnlyAlertOnce(true)
            .setCategory(if (a.kind == "reminder") Notification.CATEGORY_REMINDER else Notification.CATEGORY_MESSAGE)
        if (a.ttl > 0) b.setTimeoutAfter(a.ttl * 1000L)
        val alert = a.toJson().toString()
        a.actions.take(3).forEach { btn ->
            val intent = Intent(ctx, AlertActivity::class.java)
                // The data makes each alert's each button its own PendingIntent (extras don't count for that).
                .setData(Uri.Builder().scheme("auren-alert").authority("action").appendPath(a.id).appendPath(btn.id).build())
                .putExtra(AlertActivity.ALERT, alert)
                .putExtra(AlertActivity.ACTION, btn.id)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
            val pi = PendingIntent.getActivity(ctx, 0, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            b.addAction(Notification.Action.Builder(null, btn.label, pi).build())
        }
        runCatching { nm.notify(a.id, NOTE, b.build()) }
    }

    /** The PC answered it another way, or it expired, or the PC took the answer as final. */
    fun clear(ctx: Context, id: String) {
        live.remove(id)
        release(id)
        ctx.getSystemService(NotificationManager::class.java)?.cancel(id, NOTE)
    }

    /** `alert.action` for [a] went out: keep the link until the PC acks it. Main thread. */
    fun sent(ctx: Context, a: PhoneAlert) {
        live[a.id] = a
        if (waiting.containsKey(a.id)) return
        Remote.start()
        waiting[a.id] = scope.launch {
            delay(ACK_WAIT)
            if (waiting.remove(a.id) != null) {
                Remote.stop()
                live[a.id]?.let { show(ctx.applicationContext, it, "Your PC didn't answer. Try again.") }
            }
        }
    }

    /** The PC's ack (or error) for [id]: true when it answered an alert's button. Main thread. */
    fun onAck(ctx: Context, id: String, status: String): Boolean {
        if (!waiting.containsKey(id)) return false
        release(id)
        val why = ackProblem(status)
        if (why == null) clear(ctx, id) else live[id]?.let { show(ctx, it, why) }
        return true
    }

    private fun release(id: String) {
        waiting.remove(id)?.let {
            it.cancel()
            Remote.stop()
        }
    }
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
 * An alert's button. An approval (a biometric button) first shows the whole question, then a strong
 * biometric prompt (no screen-lock fallback) that unlocks the [ApprovalKey] to sign it; anything else is sent
 * as it is. Opens the link itself, since the app may not be running. Shows nothing else of its own.
 */
class AlertActivity : Activity() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var holding = false
    private var cancel: CancellationSignal? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val a = intent.getStringExtra(ALERT)?.let { runCatching { PhoneAlert.from(JSONObject(it)) }.getOrNull() }
        val action = intent.getStringExtra(ACTION)
        val button = a?.actions?.firstOrNull { it.id == action }
        if (a == null || button == null) return finish()
        Remote.start()
        holding = true
        if (button.biometric) review(a, button) else answer(a, button.id, biometric = false, signature = null)
    }

    /** The whole question first, so the fingerprint approves what was read. */
    private fun review(a: PhoneAlert, button: AlertButton) {
        AlertDialog.Builder(this)
            .setTitle(a.title.ifBlank { "Approve on your PC" })
            .setMessage(a.question)
            .setPositiveButton(button.label) { _, _ -> confirm(a, button) }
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
            if (up && Remote.sendRaw(Outgoing.alertAction(a.id, action, biometric, signature))) {
                Alerts.sent(applicationContext, a)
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
            Remote.stop()
        }
        super.onDestroy()
    }

    companion object {
        const val ALERT = "alert"
        const val ACTION = "action"
    }
}

private const val ACK_WAIT = 20_000L
