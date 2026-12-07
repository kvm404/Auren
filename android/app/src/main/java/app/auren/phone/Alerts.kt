package app.auren.phone

import android.Manifest
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.widget.Toast
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * What Auren would say while the user is away from the PC, as a notification here: an agent finished, a
 * reminder, an approval. Each button opens [AlertActivity], which asks for a fingerprint first when the
 * button needs one, and answers the PC with `alert.action`.
 */
object Alerts {
    private const val CHANNEL = "alerts"
    private const val CHANNEL_APPROVAL = "approvals"

    fun show(ctx: Context, a: PhoneAlert) {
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
        val open = PendingIntent.getActivity(ctx, tag(a.id), Intent(ctx, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = Notification.Builder(ctx, if (a.kind == "approval") CHANNEL_APPROVAL else CHANNEL)
            .setSmallIcon(R.drawable.ic_tile)
            .setContentTitle(a.title.ifBlank { "Auren" })
            .setContentText(a.body)
            .setStyle(Notification.BigTextStyle().bigText(a.body))
            .setContentIntent(open)
            .setAutoCancel(a.actions.isEmpty())
            .setCategory(if (a.kind == "reminder") Notification.CATEGORY_REMINDER else Notification.CATEGORY_MESSAGE)
        if (a.ttl > 0) b.setTimeoutAfter(a.ttl * 1000L)
        a.actions.take(3).forEachIndexed { i, btn ->
            val intent = Intent(ctx, AlertActivity::class.java)
                .putExtra(AlertActivity.ID, a.id)
                .putExtra(AlertActivity.ACTION, btn.id)
                .putExtra(AlertActivity.BIOMETRIC, btn.biometric)
                .putExtra(AlertActivity.TITLE, a.title)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
            val pi = PendingIntent.getActivity(ctx, tag(a.id) * 4 + i + 1, intent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            b.addAction(Notification.Action.Builder(null, btn.label, pi).build())
        }
        runCatching { nm.notify(TAG, tag(a.id), b.build()) }
    }

    fun clear(ctx: Context, id: String) {
        ctx.getSystemService(NotificationManager::class.java)?.cancel(TAG, tag(id))
    }

    private fun tag(id: String) = id.hashCode() and 0x0fffffff
    private const val TAG = "alert"
}

/**
 * An alert's button: asks for the fingerprint (or the screen lock) when the button needs it, then answers
 * the PC. Opens the link itself, since the app may not be running. Shows nothing of its own.
 */
class AlertActivity : Activity() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var holding = false
    private var cancel: CancellationSignal? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val id = intent.getStringExtra(ID)
        val action = intent.getStringExtra(ACTION)
        if (id.isNullOrEmpty() || action.isNullOrEmpty()) return finish()
        Remote.start()
        holding = true
        if (intent.getBooleanExtra(BIOMETRIC, false)) confirm(id, action) else answer(id, action, biometric = false)
    }

    private fun confirm(id: String, action: String) {
        val title = intent.getStringExtra(TITLE).orEmpty().ifBlank { "Approve on your PC" }
        val b = BiometricPrompt.Builder(this)
            .setTitle(title)
            .setSubtitle("Confirm it's you to send this to your PC.")
        if (Build.VERSION.SDK_INT >= 30) {
            b.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
        } else {
            @Suppress("DEPRECATION")
            b.setDeviceCredentialAllowed(true)
        }
        val signal = CancellationSignal()
        cancel = signal
        try {
            b.build().authenticate(signal, mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    answer(id, action, biometric = true)
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    if (errorCode != BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED && errorCode != BiometricPrompt.BIOMETRIC_ERROR_CANCELED) {
                        Toast.makeText(this@AlertActivity, errString, Toast.LENGTH_LONG).show()
                    }
                    finish()
                }
            })
        } catch (e: Exception) {
            Toast.makeText(this, "Set a screen lock on this phone to approve with it.", Toast.LENGTH_LONG).show()
            finish()
        }
    }

    private fun answer(id: String, action: String, biometric: Boolean) {
        scope.launch {
            val up = withTimeoutOrNull(10_000) { Remote.link.first { it.kind == LinkKind.CONNECTED } } != null
            if (up && Remote.sendRaw(Outgoing.alertAction(id, action, biometric))) {
                Alerts.clear(this@AlertActivity, id)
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
        const val ID = "id"
        const val ACTION = "action"
        const val BIOMETRIC = "biometric"
        const val TITLE = "title"
    }
}
