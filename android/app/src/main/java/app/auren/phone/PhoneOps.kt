package app.auren.phone

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentUris
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.MediaStore
import android.util.Base64
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import kotlin.math.max

/**
 * The PC's `phone.req` ops (docs/plans/focus-and-phone.md): each returns the `phone.res` body, `ok: true` with
 * the result's fields, or `ok: false` with what to turn on, in plain words. Called on the main thread.
 */
object PhoneOps {
    suspend fun run(ctx: Context, op: String, args: JSONObject): JSONObject = when (op) {
        "apps.list" -> withContext(Dispatchers.IO) {
            val apps = JSONArray()
            PhoneApps.launchable(ctx).forEach { apps.put(JSONObject().put("pkg", it.pkg).put("name", it.name).put("category", it.category)) }
            ok().put("apps", apps)
        }
        "notifications.list" -> notes { it.list(args.optInt("sinceMinutes", 240), args.optInt("limit", 50)) }
        "notifications.reply" -> {
            val key = args.optString("key")
            val text = args.optString("text")
            if (key.isBlank() || text.isBlank()) fail("say which notification and what to reply")
            else notes { it.reply(key, text, if (args.has("postTime")) args.optLong("postTime") else null) }
        }
        "notifications.dismiss" -> notes {
            val keys = args.optJSONArray("keys").strings()
            it.dismiss(keys, args.optBoolean("all"))
        }
        "dnd.set" -> notes { it.dnd(args.optBoolean("on", true)) }
        "ring" -> Ring.start(ctx, args.optInt("seconds", 60))?.let(::fail) ?: ok()
        "ring.stop" -> {
            Ring.stop(ctx)
            ok()
        }
        "status" -> status(ctx)
        "clipboard.set" -> {
            val text = args.optString("text")
            ctx.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Auren", text))
            ok()
        }
        "clipboard.get" -> clipboard(ctx)
        "photos.latest" -> photos(ctx, args.optInt("count", 1).coerceIn(1, 10), args.optInt("maxSide", 1600).coerceIn(160, 4096))
        else -> fail("unknown op $op")
    }

    private inline fun notes(block: (NotesService) -> JSONObject): JSONObject =
        NotesService.instance?.let(block) ?: fail(NotesService.OFF)

    private fun status(ctx: Context): JSONObject {
        val battery = ctx.getSystemService(BatteryManager::class.java)
        val cm = ctx.getSystemService(ConnectivityManager::class.java)
        val caps = cm.getNetworkCapabilities(cm.activeNetwork)
        val nm = ctx.getSystemService(NotificationManager::class.java)
        return ok()
            .put("battery", battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY))
            .put("charging", battery.isCharging)
            .put("wifi", caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true)
            .put("dnd", nm.currentInterruptionFilter > NotificationManager.INTERRUPTION_FILTER_ALL)
            .put("screenOn", ctx.getSystemService(PowerManager::class.java).isInteractive)
            .put("controlOn", HandsService.instance != null)
            .put("listenerOn", NotesService.instance != null)
            .put("version", Updates.version)
    }

    // --- clipboard.get: Android lets only the focused app read the clipboard -----------------------------

    private var clip: CompletableDeferred<String?>? = null

    private suspend fun clipboard(ctx: Context): JSONObject {
        clip?.complete(null)
        val wait = CompletableDeferred<String?>()
        clip = wait
        val intent = Intent(ctx, ClipActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION or Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS)
        // An accessibility service may open an activity from the background; the app alone may not.
        val opener: Context = HandsService.instance ?: ctx
        try {
            opener.startActivity(intent)
        } catch (_: Exception) {
            clip = null
            return fail(CLIP_OFF)
        }
        val text = withTimeoutOrNull(5_000) { wait.await() }
        if (clip === wait) clip = null
        return if (text == null) fail(CLIP_OFF) else ok().put("text", text)
    }

    /** From [ClipActivity] once it has focus: the clipboard's text, "" when it holds none. */
    internal fun clipRead(text: String?) {
        clip?.complete(text ?: "")
    }

    private const val CLIP_OFF = "couldn't read the clipboard: turn on Phone control in Auren's Settings, so Auren can open for a moment to read it"

    // --- photos.latest --------------------------------------------------------------------------------

    private suspend fun photos(ctx: Context, count: Int, maxSide: Int): JSONObject {
        val permission = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_IMAGES else Manifest.permission.READ_EXTERNAL_STORAGE
        if (ctx.checkSelfPermission(permission) != PackageManager.PERMISSION_GRANTED) {
            return fail("Auren can't see your photos: allow Photos in Auren's Settings, under Setup")
        }
        return withContext(Dispatchers.IO) {
            val uri = MediaStore.Images.Media.EXTERNAL_CONTENT_URI
            val cols = arrayOf(MediaStore.Images.Media._ID, MediaStore.Images.Media.DISPLAY_NAME, MediaStore.Images.Media.DATE_TAKEN,
                MediaStore.Images.Media.DATE_ADDED)
            // Newest by when it was taken (ms), else when it was added (s): among the most recently added, since
            // a photo is added when it's taken. Sorted here, so no SQL expression depends on MediaProvider's grammar.
            class Shot(val id: Long, val name: String, val at: Double)
            val shots = ArrayList<Shot>()
            ctx.contentResolver.query(uri, cols, null, null, "${MediaStore.Images.Media.DATE_ADDED} DESC")?.use { c ->
                while (c.moveToNext() && shots.size < CANDIDATES) {
                    val id = c.getLong(0)
                    val taken = c.getLong(2).takeIf { it > 0 }?.div(1000.0) ?: c.getLong(3).toDouble()
                    shots += Shot(id, c.getString(1) ?: "photo-$id.jpg", taken)
                }
            }
            shots.sortByDescending { it.at }
            val out = JSONArray()
            var left = PHOTO_BYTES                  // raw JPEG bytes the whole reply can still carry
            var tooBig = false
            for (shot in shots) {
                if (out.length() >= count) break
                val item = ContentUris.withAppendedId(uri, shot.id)
                // Each photo gets an even share of what's left, so the later ones still fit.
                val share = left / (count - out.length())
                val bytes = try {
                    jpeg(ctx, item, maxSide, share)
                } catch (_: Exception) {
                    continue
                }
                if (bytes == null) {
                    tooBig = true
                    break
                }
                left -= bytes.size
                out.put(JSONObject().put("name", shot.name).put("takenAt", shot.at)
                    .put("mime", "image/jpeg").put("data", Base64.encodeToString(bytes, Base64.NO_WRAP)))
            }
            when {
                out.length() > 0 -> ok().put("photos", out)
                tooBig -> fail("the photo is too big to send, even made smaller")
                else -> fail("there are no photos on the phone")
            }
        }
    }

    /**
     * The photo as a JPEG of at most [budget] bytes: [maxSide] at quality 85, then lower quality, then smaller
     * (down to 480 px); null when even that doesn't fit.
     */
    private fun jpeg(ctx: Context, uri: android.net.Uri, maxSide: Int, budget: Int): ByteArray? {
        var side = maxSide
        while (true) {
            val bitmap = decode(ctx, uri, side)
            try {
                for (quality in QUALITIES) {
                    val bytes = ByteArrayOutputStream().use { o ->
                        bitmap.compress(Bitmap.CompressFormat.JPEG, quality, o)
                        o.toByteArray()
                    }
                    if (bytes.size <= budget) return bytes
                }
            } finally {
                bitmap.recycle()
            }
            if (side <= MIN_SIDE) return null
            side = max(MIN_SIDE, side * 3 / 4)
        }
    }

    private fun decode(ctx: Context, uri: android.net.Uri, maxSide: Int): Bitmap {
        val src = ImageDecoder.createSource(ctx.contentResolver, uri)
        // ImageDecoder applies the EXIF rotation; the target size keeps memory to what's sent.
        return ImageDecoder.decodeBitmap(src) { decoder, info, _ ->
            val w = info.size.width
            val h = info.size.height
            val scale = maxSide.toDouble() / max(w, h)
            if (scale < 1) decoder.setTargetSize(max(1, (w * scale).toInt()), max(1, (h * scale).toInt()))
            decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
        }
    }

    /**
     * The PC takes messages up to 8 MiB; the whole `phone.res` stays under 6 MiB (protocol-v2 §3). Base64 makes
     * 4 bytes of 3, and 64 KiB is left for the names and the JSON around them.
     */
    private const val PHOTO_BYTES = (6 * 1024 * 1024 - 64 * 1024) / 4 * 3
    private val QUALITIES = intArrayOf(85, 70, 55, 40)
    private const val MIN_SIDE = 480
    private const val CANDIDATES = 50

    private fun ok() = JSONObject().put("ok", true)
    private fun fail(why: String) = JSONObject().put("ok", false).put("error", why)
}

/** Opens for a moment, without showing anything, so Android lets Auren read the clipboard. */
class ClipActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        noAnimation(open = true)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus) return
        val cm = getSystemService(ClipboardManager::class.java)
        val text = runCatching { cm.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString() }.getOrNull()
        PhoneOps.clipRead(text)
        finish()
        noAnimation(open = false)
    }

    @Suppress("DEPRECATION")
    private fun noAnimation(open: Boolean) {
        if (Build.VERSION.SDK_INT >= 34) overrideActivityTransition(if (open) OVERRIDE_TRANSITION_OPEN else OVERRIDE_TRANSITION_CLOSE, 0, 0)
        else overridePendingTransition(0, 0)
    }
}
