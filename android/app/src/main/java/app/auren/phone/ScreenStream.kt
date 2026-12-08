package app.auren.phone

import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.os.Build
import android.util.Log
import android.view.Surface
import androidx.annotation.RequiresApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import java.nio.ByteBuffer
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

private const val TAG = "AurenScreen"

/**
 * The PC's screen, live over /v1/screen: one stream at a time, decoded with MediaCodec onto the surface the
 * viewer [attach]es. The socket's frames are decoded on a thread of their own, never OkHttp's. A FORMAT frame
 * (a new monitor, a recorder restart) starts a new decoder at the next key frame, and so does a new surface.
 */
object ScreenStream {
    enum class Phase { Idle, Connecting, Live, Error }

    /** [showing] once a frame went to the decoder; [width] x [height] is the video's size. */
    data class Status(
        val phase: Phase = Phase.Idle, val message: String = "", val monitor: String = "",
        val monitors: List<ScreenMonitor> = emptyList(), val width: Int = 0, val height: Int = 0,
        val showing: Boolean = false,
    )

    /** The longest side the PC sends, in pixels: a phone gains nothing from more. */
    const val MAX_SIZE = 1920
    /** Frames waiting for the decoder before deltas are dropped until the next key frame. */
    private const val BACKLOG = 20

    private val _status = MutableStateFlow(Status())
    val status: StateFlow<Status> = _status

    private val lock = Any()
    private val owners = LinkedHashSet<Any>()
    private var run: Run? = null
    private val surfaceLock = Any()
    @Volatile private var surface: Surface? = null
    internal var openSocket: (String?, Int, WebSocketListener) -> WebSocket? =
        { m, max, listener -> Remote.screenSocket(m, max, listener) }

    /** Start or keep watching [monitor] on behalf of [owner]; stays open until all active owners release. */
    fun acquire(owner: Any, monitor: String? = null) {
        synchronized(lock) {
            owners.add(owner)
            startLocked(monitor)
        }
    }

    /** Release [owner]; closes the stream once no active owner remains. */
    fun release(owner: Any) {
        val r = synchronized(lock) {
            owners.remove(owner)
            if (owners.isNotEmpty()) return
            run.also { run = null }
        } ?: return
        r.stop()
        _status.update { if (it.phase == Phase.Error) it else Status(Phase.Idle, monitor = it.monitor) }
    }

    /** Restart the stream after a failure if an owner is still watching; never adds a phantom owner. */
    fun restart(monitor: String? = null) {
        synchronized(lock) {
            if (owners.isEmpty()) return
            startLocked(monitor)
        }
    }

    /** Start watching [monitor] (the focused one when null); a stream already open stays. */
    fun start(monitor: String? = null) = acquire(Unit, monitor)

    private fun startLocked(monitor: String?) {
        val r = run
        if (r != null && !r.ended) {
            if (!monitor.isNullOrEmpty() && monitor != _status.value.monitor) r.switch(monitor)
            return
        }
        _status.value = Status(Phase.Connecting, "Connecting to the PC's screen…", monitor.orEmpty())
        val next = Run()
        run = next
        val ws = openSocket(monitor, MAX_SIZE, next)
        if (ws == null) {
            run = null
            next.end()
            _status.value = Status(Phase.Error, "Pair this phone with your PC first")
            return
        }
        next.ws = ws
    }

    fun switchMonitor(name: String) {
        synchronized(lock) { run?.takeUnless { it.ended }?.switch(name) }
    }

    /** Stop watching unconditionally: the PC stops recording. Safe to call any time, from any thread. */
    fun stop() {
        val r = synchronized(lock) {
            owners.clear()
            run.also { run = null }
        } ?: return
        r.stop()
        _status.update { if (it.phase == Phase.Error) it else Status(Phase.Idle, monitor = it.monitor) }
    }

    /** The surface that shows the video, or null when the view goes (the decoder lets go of it first). */
    fun attach(s: Surface?) {
        val r = synchronized(surfaceLock) {
            surface = s
            if (s != null) return
            synchronized(lock) { run }
        } ?: return
        r.releaseDecoder(wait = true)
    }

    /** Detach [s] if it is active (or still held by the decoder), ignoring any other new surface. */
    fun detach(s: Surface) {
        val (wasActive, r) = synchronized(surfaceLock) {
            val active = surface === s
            if (active) surface = null
            active to synchronized(lock) { run }
        }
        if (r == null) return
        if (wasActive) r.releaseDecoder(wait = true) else r.releaseDecoderIfSurface(s)
    }

    /** One stream: its socket, its decode thread and its decoder. */
    private class Run : WebSocketListener() {
        @Volatile var ws: WebSocket? = null
        @Volatile var ended = false
        private val decode: ExecutorService = Executors.newSingleThreadExecutor { Thread(it, "auren-screen").apply { isDaemon = true } }
        private val backlog = AtomicInteger()
        @Volatile private var needKey = false
        // The decoder, its surface and the stream's codec config belong to the decode thread.
        @Volatile private var decoder: VideoDecoder? = null
        private var decoderSurface: Surface? = null
        private var config: Pair<ByteArray, ByteArray>? = null
        private var size = 0 to 0

        fun switch(name: String) {
            ws?.send(ScreenOutgoing.switch(name))
            _status.update { it.copy(phase = Phase.Connecting, message = "Switching to $name…", monitor = name, showing = false) }
        }

        fun stop() {
            if (ended) return
            ws?.send(ScreenOutgoing.stop())
            ws?.close(1000, null)
            end()
        }

        fun end() {
            ended = true
            releaseDecoder(wait = false)
            decode.shutdown()
        }

        fun releaseDecoder(wait: Boolean) {
            decoder?.halt()                             // a feed waiting on a stuck decoder gives up now
            val job = try {
                decode.submit { dropDecoder() }
            } catch (_: Exception) {
                return                                  // already shut down: the decoder went with it
            }
            if (wait) runCatching { job.get(600, TimeUnit.MILLISECONDS) }
        }

        fun releaseDecoderIfSurface(s: Surface) {
            val job = try {
                decode.submit { if (decoderSurface === s) dropDecoder() }
            } catch (_: Exception) {
                return
            }
            runCatching { job.get(600, TimeUnit.MILLISECONDS) }
        }

        private fun mine() = synchronized(lock) { run === this }

        override fun onOpen(webSocket: WebSocket, response: Response) {
            ws = webSocket
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            if (!mine()) return
            when (val m = ScreenMessage.parse(text)) {
                is ScreenMessage.Info -> _status.update {
                    it.copy(phase = Phase.Live, message = "", monitor = m.monitor, monitors = m.monitors,
                        width = if (it.monitor == m.monitor && it.width > 0) it.width else m.width,
                        height = if (it.monitor == m.monitor && it.height > 0) it.height else m.height)
                }
                is ScreenMessage.Error -> finish(Status(Phase.Error, m.error, _status.value.monitor))
                is ScreenMessage.Stopped -> finish(Status(Phase.Idle, m.reason, _status.value.monitor))
                null -> Unit
            }
        }

        override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
            if (ended) return
            val f = ScreenFrame.parse(bytes.toByteArray()) ?: return
            val queued = backlog.get()
            // Always enqueue FORMAT and CONFIG frames; only throttle video slice frames when backed up.
            if (!f.isConfig && !f.isFormat) {
                if (queued >= BACKLOG * 4) {
                    needKey = true
                    return
                }
                if (f.isKey && queued < BACKLOG * 2) needKey = false
                else if (f.isKey) {
                    needKey = true
                    return
                } else if (needKey || queued >= BACKLOG) {
                    needKey = true
                    return
                }
            }
            backlog.incrementAndGet()
            try {
                decode.execute {
                    backlog.decrementAndGet()
                    frame(f)
                }
            } catch (_: Exception) {
                backlog.decrementAndGet()               // stopped meanwhile
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(1000, null)
            if (!mine()) return
            finish(when (code) {
                4401 -> Status(Phase.Error, "This phone isn't paired with the PC anymore")
                else -> _status.value.let { s ->
                    if (s.phase == Phase.Error || (s.phase == Phase.Idle && s.message.isNotEmpty())) s
                    else Status(Phase.Idle, reason.ifEmpty { "The PC stopped showing its screen" }, s.monitor)
                }
            })
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            if (!mine()) return
            val why = when (response?.code) {
                401 -> "This phone isn't paired with the PC anymore"
                404 -> "The PC's Auren is too old to show its screen"
                else -> "Lost the PC's screen"
            }
            Log.i(TAG, "screen stream failed: ${t.message}")
            val s = _status.value
            finish(if (s.phase == Phase.Error || (s.phase == Phase.Idle && s.message.isNotEmpty())) s
                else Status(Phase.Error, why, s.monitor))
        }

        /** The stream is over: [status] says why. */
        private fun finish(status: Status) {
            synchronized(lock) {
                if (run !== this) return
                run = null
            }
            _status.value = status.copy(monitors = status.monitors.ifEmpty { _status.value.monitors })
            ws?.close(1000, null)
            end()
        }

        private fun frame(f: ScreenFrame) {
            if (ended) return
            when {
                f.isFormat -> {
                    // The recorder started again (another monitor): a new size and config, a new decoder.
                    dropDecoder()
                    config = null
                    f.size()?.let { (w, h) ->
                        size = w to h
                        _status.update { it.copy(width = w, height = h, showing = false) }
                    }
                }
                f.isConfig -> codecConfig(f.data)?.let { c ->
                    val old = config
                    if (old == null || !old.first.contentEquals(c.first) || !old.second.contentEquals(c.second)) {
                        dropDecoder()
                        config = c
                    }
                }
                else -> feed(f)
            }
        }

        private fun feed(f: ScreenFrame) {
            val s = surface
            if (s !== decoderSurface) dropDecoder()     // a new surface needs a new decoder, from a key frame
            val c = config
            try {
                if (decoder == null && s != null && s.isValid && c != null && f.isKey) {
                    val (w, h) = size.takeIf { it.first > 0 } ?: (1920 to 1080)
                    decoder = VideoDecoder(s, w, h, c) { vw, vh -> _status.update { it.copy(width = vw, height = vh) } }
                    decoderSurface = s
                }
                val d = decoder ?: return
                if (d.feed(f.data, f.data.size, f.isKey) && !_status.value.showing) {
                    _status.update { if (it.phase == Phase.Idle || it.phase == Phase.Error) it else it.copy(phase = Phase.Live, message = "", showing = true) }
                }
            } catch (e: Exception) {
                // For example, the surface went away. The next key frame starts a new decoder.
                Log.i(TAG, "decoder failed: ${e.message}")
                dropDecoder()
            }
        }

        private fun dropDecoder() {
            decoder?.release()
            decoder = null
            decoderSurface = null
        }
    }
}

/** The wait for a free input buffer, in microseconds. */
private const val INPUT_WAIT_US = 10_000L

/**
 * A hardware H.264 decoder that shows each frame on [surface] as soon as it is decoded (Flux's). [config] holds
 * the SPS and the PPS. [onSize] gets the video size, without the crop, when the decoder reads it.
 */
private class VideoDecoder(
    surface: Surface, width: Int, height: Int, config: Pair<ByteArray, ByteArray>,
    private val onSize: (Int, Int) -> Unit,
) {
    private val codec: MediaCodec = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
    @Volatile private var running = true
    private val released = AtomicBoolean(false)
    private val render: Thread
    private var frames = 0L

    init {
        val format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height).apply {
            setByteBuffer("csd-0", ByteBuffer.wrap(config.first))
            setByteBuffer("csd-1", ByteBuffer.wrap(config.second))
            // Realtime priority, and no frames held back for smooth playback.
            setInteger(MediaFormat.KEY_PRIORITY, 0)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && lowLatency()) setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
        }
        try {
            codec.configure(format, surface, null, 0)
            codec.start()
        } catch (e: Exception) {
            codec.release()
            throw e
        }
        render = Thread(::renderLoop, "auren-screen-render").apply { isDaemon = true }
        render.start()
    }

    @RequiresApi(Build.VERSION_CODES.R)
    private fun lowLatency(): Boolean = runCatching {
        codec.codecInfo.getCapabilitiesForType(MediaFormat.MIMETYPE_VIDEO_AVC)
            .isFeatureSupported(MediaCodecInfo.CodecCapabilities.FEATURE_LowLatency)
    }.getOrDefault(false)

    /** Queues one frame, waiting while the decoder has no free input buffer. false after [release]. */
    fun feed(data: ByteArray, length: Int, key: Boolean): Boolean {
        try {
            while (running) {
                val index = codec.dequeueInputBuffer(INPUT_WAIT_US)
                if (index < 0) continue
                val buffer = codec.getInputBuffer(index) ?: return false
                if (buffer.capacity() < length) {
                    Log.w(TAG, "dropped a frame of $length bytes, the input buffer holds ${buffer.capacity()}")
                    codec.queueInputBuffer(index, 0, 0, 0, 0)
                    return true
                }
                buffer.clear()
                buffer.put(data, 0, length)
                // The time only orders the frames: each one shows when it is decoded.
                val time = frames++ * 33_333
                codec.queueInputBuffer(index, 0, length, time, if (key) MediaCodec.BUFFER_FLAG_KEY_FRAME else 0)
                return true
            }
        } catch (e: Exception) {
            if (running) throw e
        }
        return false
    }

    private fun renderLoop() {
        val info = MediaCodec.BufferInfo()
        try {
            while (running) {
                val index = codec.dequeueOutputBuffer(info, 10_000)
                when {
                    index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> reportSize(codec.outputFormat)
                    index >= 0 -> codec.releaseOutputBuffer(index, true)
                }
            }
        } catch (e: Exception) {
            if (running) Log.i(TAG, "decoder stopped: ${e.message}")
        } finally {
            running = false
        }
    }

    private fun reportSize(f: MediaFormat) {
        fun int(key: String): Int? = if (f.containsKey(key)) f.getInteger(key) else null
        val left = int("crop-left")
        val right = int("crop-right")
        val top = int("crop-top")
        val bottom = int("crop-bottom")
        val w = if (left != null && right != null) right - left + 1 else int(MediaFormat.KEY_WIDTH) ?: return
        val h = if (top != null && bottom != null) bottom - top + 1 else int(MediaFormat.KEY_HEIGHT) ?: return
        if (w > 0 && h > 0) onSize(w, h)
    }

    /** Stop waiting in [feed] and rendering; [release] still frees the codec. */
    fun halt() {
        running = false
    }

    fun release() {
        if (!released.compareAndSet(false, true)) return
        running = false
        if (Thread.currentThread() !== render) runCatching { render.join(500) }
        runCatching { codec.stop() }
        runCatching { codec.release() }
    }
}
