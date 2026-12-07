package app.auren.phone

import android.accessibilityservice.AccessibilityService
import android.graphics.PixelFormat
import android.view.Gravity
import android.view.WindowManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import app.auren.phone.ui.AurenTheme
import app.auren.phone.ui.LockOverlay

/**
 * The lock over a blocked app: a full-screen accessibility overlay (no "draw over other apps" permission
 * needed), drawn with Compose. A service has no lifecycle of its own for Compose, so this is its owner.
 */
class LockWindow(private val service: AccessibilityService, private val onNotNow: () -> Unit, private val onEmergency: () -> Unit) :
    LifecycleOwner, SavedStateRegistryOwner {
    private val registry = LifecycleRegistry(this)
    private val saved = SavedStateRegistryController.create(this)
    override val lifecycle: Lifecycle get() = registry
    override val savedStateRegistry: SavedStateRegistry get() = saved.savedStateRegistry

    private var view: ComposeView? = null
    private var label by mutableStateOf("")
    private var tries by mutableIntStateOf(0)
    var pkg: String = ""
        private set

    val showing get() = view != null

    init {
        saved.performRestore(null)
        registry.currentState = Lifecycle.State.CREATED
    }

    fun show(pkg: String, app: String, tries: Int) {
        this.pkg = pkg
        label = app
        this.tries = tries
        if (view != null) return
        val wm = service.getSystemService(WindowManager::class.java)
        val v = ComposeView(service).apply {
            setViewTreeLifecycleOwner(this@LockWindow)
            setViewTreeSavedStateRegistryOwner(this@LockWindow)
            setContent { AurenTheme { LockOverlay(label, this@LockWindow.tries, onNotNow, onEmergency) } }
        }
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            // Focusable: while it covers, keys (a hardware keyboard too) come here, not to the app under it.
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.OPAQUE,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            title = "Focus Lock"
        }
        try {
            wm.addView(v, lp)
        } catch (_: Exception) {
            return              // the service is going away
        }
        view = v
        registry.currentState = Lifecycle.State.RESUMED
    }

    fun hide() {
        val v = view ?: return
        view = null
        registry.currentState = Lifecycle.State.CREATED
        runCatching { service.getSystemService(WindowManager::class.java).removeView(v) }
    }

    /** The service is done: nothing more is drawn. */
    fun destroy() {
        hide()
        registry.currentState = Lifecycle.State.DESTROYED
    }
}
