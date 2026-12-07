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
            val shots = newest(ctx, uri, count + SPARE)
            // The reply is measured as it's built, as the UTF-8 JSON it will be (org.json writes "/" as "\/", so
            // base64 grows a little): each photo gets an even share of the room left, and shrinks until it fits.
            val res = ok()
            val out = JSONArray()
            res.put("photos", out)
            var used = utf8(res) + ENVELOPE
            var tooBig = false
            for (shot in shots) {
                if (out.length() >= count) break
                val item = ContentUris.withAppendedId(uri, shot.id)
                val share = (MAX_RES - used) / (count - out.length())
                var budget = (share - ITEM_JSON) / 4 * 3 * 96 / 100     // raw JPEG bytes that should fit the share
                var entry: JSONObject? = null
                var size = 0
                try {
                    for (attempt in 0 until 4) {
                        val bytes = if (budget > 0) jpeg(ctx, item, maxSide, budget) else null
                        if (bytes == null) break
                        val e = JSONObject().put("name", shot.name).put("takenAt", shot.at)
                            .put("mime", "image/jpeg").put("data", Base64.encodeToString(bytes, Base64.NO_WRAP))
                        size = utf8(e) + 1                                 // and the comma between items
                        if (size <= share) {
                            entry = e
                            break
                        }
                        budget = budget * 9 / 10
                    }
                } catch (_: Exception) {
                    continue                        // unreadable: the next one
                }
                if (entry == null) {
                    tooBig = true
                    break
                }
                out.put(entry)
                used += size
            }
            // The whole reply, measured as it will go: drop photos from the end until it fits.
            while (out.length() > 0 && utf8(res) + ENVELOPE > MAX_RES) out.remove(out.length() - 1)
            when {
                out.length() > 0 -> res
                tooBig -> fail("the photo is too big to send, even made smaller")
                else -> fail("there are no photos on the phone")
            }
        }
    }

    private class Shot(val id: Long, val name: String, val at: Double)

    /**
     * The [n] newest photos by when they were taken, across the whole library: those with a capture time by it
     * (ms), and those without by when they were added (s), merged here. Two plain queries, so no SQL expression
     * depends on MediaProvider's grammar.
     */
    private fun newest(ctx: Context, uri: android.net.Uri, n: Int): List<Shot> {
        val taken = MediaStore.Images.Media.DATE_TAKEN
        val added = MediaStore.Images.Media.DATE_ADDED
        val cols = arrayOf(MediaStore.Images.Media._ID, MediaStore.Images.Media.DISPLAY_NAME, taken, added)
        val shots = ArrayList<Shot>()
        fun read(selection: String, order: String) {
            ctx.contentResolver.query(uri, cols, selection, null, order)?.use { c ->
                var read = 0
                while (read < n && c.moveToNext()) {
                    read++
                    val id = c.getLong(0)
                    val at = c.getLong(2).takeIf { it > 0 }?.div(1000.0) ?: c.getLong(3).toDouble()
                    shots += Shot(id, c.getString(1) ?: "photo-$id.jpg", at)
                }
            }
        }
        read("$taken > 0", "$taken DESC")
        read("$taken IS NULL OR $taken <= 0", "$added DESC")
        return shots.sortedByDescending { it.at }.take(n)
    }

    private fun utf8(o: JSONObject) = o.toString().toByteArray(Charsets.UTF_8).size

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
     * The PC takes messages up to 8 MiB; a whole `phone.res` stays under this (protocol-v2 §3), measured as the
     * UTF-8 text that is sent. [Remote] refuses any bigger reply with an error instead.
     */
    const val MAX_RES = 6 * 1024 * 1024
    /** `{"type":"phone.res","id":"..."}` around the reply: the id is at most 64 characters, escaped. */
    private const val ENVELOPE = 512
    /** A photo's JSON around its data: the name (up to 255 characters, escaped), takenAt, mime. */
    private const val ITEM_JSON = 2048
    /** Candidates past [count]: one that can't be read is skipped for the next. */
    private const val SPARE = 10
    private val QUALITIES = intArrayOf(85, 70, 55, 40)
    private const val MIN_SIDE = 480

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
