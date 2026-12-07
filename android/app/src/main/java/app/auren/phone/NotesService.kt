package app.auren.phone

import android.app.Notification
import android.app.NotificationManager
import android.app.RemoteInput
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject

/**
 * Notification access: reads the phone's notifications for "what did I miss", replies to a message through
 * its RemoteInput, dismisses, and sets Do Not Disturb. Bound by Android while the user has allowed it.
 */
class NotesService : NotificationListenerService() {
    override fun onListenerConnected() {
        instance = this
        _on.value = true
    }

    override fun onListenerDisconnected() {
        if (instance === this) instance = null
        _on.value = false
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        _on.value = false
        super.onDestroy()
    }

    private fun active(): List<StatusBarNotification> = try {
        activeNotifications?.toList().orEmpty()
    } catch (_: SecurityException) {
        emptyList()
    }

    /** What a person would want to catch up on: newest first, no ongoing, group summaries or Auren's own. */
    fun list(sinceMinutes: Int, limit: Int): JSONObject {
        val since = System.currentTimeMillis() - sinceMinutes.coerceIn(1, 7 * 24 * 60) * 60_000L
        val items = JSONArray()
        active().asSequence()
            .filter { !it.isOngoing && it.packageName != packageName && it.postTime >= since }
            .filter { it.notification.flags and Notification.FLAG_GROUP_SUMMARY == 0 }
            .filter { it.notification.category != Notification.CATEGORY_SERVICE && it.notification.category != Notification.CATEGORY_SYSTEM }
            .sortedByDescending { it.postTime }
            .take(limit.coerceIn(1, 200))
            .forEach { sbn ->
                val e = sbn.notification.extras
                val title = e.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
                val text = (e.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: e.getCharSequence(Notification.EXTRA_TEXT))
                    ?.toString().orEmpty()
                if (title.isBlank() && text.isBlank()) return@forEach
                items.put(JSONObject()
                    .put("key", sbn.key)
                    .put("pkg", sbn.packageName)
                    .put("app", PhoneApps.label(this, sbn.packageName))
                    .put("title", title)
                    .put("text", text.take(1000))
                    .put("when", sbn.postTime / 1000.0)
                    .put("canReply", replyAction(sbn.notification) != null)
                    .put("conversation", sbn.notification.category == Notification.CATEGORY_MESSAGE ||
                        e.containsKey(Notification.EXTRA_MESSAGES)))
            }
        return ok().put("items", items)
    }

    fun reply(key: String, text: String): JSONObject {
        val sbn = active().firstOrNull { it.key == key } ?: return fail("that notification is gone")
        val (action, input) = replyAction(sbn.notification) ?: return fail("can't reply to this one")
        val intent = Intent().addFlags(Intent.FLAG_RECEIVER_FOREGROUND)
        val results = Bundle().apply { putCharSequence(input.resultKey, text) }
        RemoteInput.addResultsToIntent(action.remoteInputs, intent, results)
        return try {
            action.actionIntent.send(this, 0, intent)
            ok()
        } catch (e: Exception) {
            fail("the app didn't take the reply")
        }
    }

    fun dismiss(keys: List<String>, all: Boolean): JSONObject {
        val present = active()
        val targets = if (all) present.filter { it.isClearable && it.packageName != packageName } else present.filter { it.key in keys }
        targets.forEach { cancelNotification(it.key) }
        return ok().put("dismissed", targets.size)
    }

    fun dnd(on: Boolean): JSONObject {
        requestInterruptionFilter(if (on) INTERRUPTION_FILTER_PRIORITY else INTERRUPTION_FILTER_ALL)
        return ok()
    }

    companion object {
        @Volatile var instance: NotesService? = null
            private set
        private val _on = MutableStateFlow(false)
        val on: StateFlow<Boolean> = _on

        /** Allowed in Settings, even when Android hasn't bound it yet. */
        fun allowed(ctx: Context): Boolean = try {
            ctx.getSystemService(NotificationManager::class.java)
                .isNotificationListenerAccessGranted(ComponentName(ctx, NotesService::class.java))
        } catch (_: Exception) {
            false
        }

        private fun replyAction(n: Notification): Pair<Notification.Action, RemoteInput>? {
            val actions = n.actions ?: return null
            for (a in actions) {
                val input = a.remoteInputs?.firstOrNull { it.allowFreeFormInput } ?: continue
                return a to input
            }
            return null
        }

        const val OFF = "Notification access is off. Turn it on in Auren's Settings, under Setup."

        private fun ok() = JSONObject().put("ok", true)
        private fun fail(why: String) = JSONObject().put("ok", false).put("error", why)
    }
}
