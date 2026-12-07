package app.auren.phone

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.Build
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Find my phone: the alarm stream at full volume (it plays on silent), vibration and the torch blinking, with
 * a Stop notification. Stops on Stop, on unlock, on `ring.stop` or after its seconds; the alarm volume goes
 * back to what it was. Main thread.
 */
object Ring {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var player: MediaPlayer? = null
    private var job: Job? = null
    private var savedVolume = -1
    private var unlock: BroadcastReceiver? = null
    private lateinit var app: Context

    val ringing get() = player != null

    fun start(context: Context, seconds: Int) {
        app = context.applicationContext
        stop(context, tell = false)
        val audio = app.getSystemService(AudioManager::class.java)
        savedVolume = audio.getStreamVolume(AudioManager.STREAM_ALARM)
        runCatching { audio.setStreamVolume(AudioManager.STREAM_ALARM, audio.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0) }
        val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM) ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
        player = MediaPlayer().apply {
            setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
            try {
                setDataSource(app, uri)
                isLooping = true
                prepare()
                start()
            } catch (_: Exception) {
                // No alarm sound to play: the vibration and the torch still find it.
            }
        }
        val pattern = VibrationEffect.createWaveform(longArrayOf(0, 800, 400), 0)
        if (Build.VERSION.SDK_INT >= 33) {
            vibrator()?.vibrate(pattern, VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM))
        } else {
            @Suppress("DEPRECATION")
            vibrator()?.vibrate(pattern, AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build())
        }
        unlock = object : BroadcastReceiver() {
            override fun onReceive(c: Context, i: Intent) = stop(c)
        }.also { ContextCompat.registerReceiver(app, it, IntentFilter(Intent.ACTION_USER_PRESENT), ContextCompat.RECEIVER_NOT_EXPORTED) }
        showStop()
        val torch = torchId()
        job = scope.launch {
            val end = System.currentTimeMillis() + seconds.coerceIn(5, 600) * 1000L
            var lit = false
            while (System.currentTimeMillis() < end) {
                if (torch != null) {
                    lit = !lit
                    runCatching { app.getSystemService(CameraManager::class.java).setTorchMode(torch, lit) }
                }
                delay(500)
            }
            stop(app)
        }
    }

    /** Stop ringing; [tell]: let the PC know it stopped (not when a new ring replaces it). */
    fun stop(context: Context, tell: Boolean = true) {
        val was = player != null
        job?.cancel()
        job = null
        player?.let { runCatching { it.stop() }; it.release() }
        player = null
        if (!::app.isInitialized) app = context.applicationContext
        vibrator()?.cancel()
        torchId()?.let { id -> runCatching { app.getSystemService(CameraManager::class.java).setTorchMode(id, false) } }
        unlock?.let { runCatching { app.unregisterReceiver(it) } }
        unlock = null
        if (savedVolume >= 0) {
            runCatching { app.getSystemService(AudioManager::class.java).setStreamVolume(AudioManager.STREAM_ALARM, savedVolume, 0) }
            savedVolume = -1
        }
        app.getSystemService(NotificationManager::class.java)?.cancel(NOTIFICATION_ID)
        if (was && tell) Remote.sendRaw(Outgoing.phoneEvent("ring.stopped"))
    }

    private fun vibrator(): Vibrator? = if (Build.VERSION.SDK_INT >= 31) {
        app.getSystemService(VibratorManager::class.java)?.defaultVibrator
    } else {
        @Suppress("DEPRECATION")
        app.getSystemService(Vibrator::class.java)
    }

    private fun torchId(): String? = runCatching {
        val cm = app.getSystemService(CameraManager::class.java)
        cm.cameraIdList.firstOrNull { cm.getCameraCharacteristics(it).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true }
    }.getOrNull()

    private fun showStop() {
        val nm = app.getSystemService(NotificationManager::class.java) ?: return
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Find my phone", NotificationManager.IMPORTANCE_HIGH).apply {
                setSound(null, null)
                enableVibration(false)
            })
        }
        val stop = PendingIntent.getBroadcast(app, 50, Intent(app, RingStopReceiver::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = Notification.Builder(app, CHANNEL)
            .setSmallIcon(R.drawable.ic_tile)
            .setContentTitle("Finding your phone")
            .setContentText("Auren is ringing this device from ${Remote.pcFlow.value?.name?.ifBlank { null } ?: "your PC"}.")
            .setCategory(Notification.CATEGORY_ALARM)
            .setOngoing(true)
            .setContentIntent(stop)
            .addAction(Notification.Action.Builder(null, "Stop ringing", stop).build())
            .build()
        runCatching { nm.notify(NOTIFICATION_ID, n) }
    }

    private const val CHANNEL = "ring"
    private const val NOTIFICATION_ID = 51
}

/** The ring notification's Stop. Not exported: only that PendingIntent sends it. */
class RingStopReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = Ring.stop(context)
}
