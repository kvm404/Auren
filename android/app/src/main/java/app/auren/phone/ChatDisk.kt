package app.auren.phone

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException

enum class Who { YOU, AUREN, NOTE }
enum class Delivery { NONE, SENDING, WAITING, ANSWERED, UNKNOWN }

data class Line(
    val id: String, val who: Who, val text: String, val waiting: Boolean = false,
    val at: Long = System.currentTimeMillis(), val steps: List<ActivityStep> = emptyList(),
    val delivery: Delivery = Delivery.NONE,
)

data class ChatState(
    val owner: String, val sessionId: String = "", val lines: List<Line> = emptyList(),
    val draft: String = "", val recentAsks: List<String> = emptyList(),
    val pending: Map<String, String> = emptyMap(),
)

class ChatDisk(private val file: File) {
    @Synchronized
    fun load(owner: String): ChatState {
        val empty = ChatState(owner)
        if (owner.isEmpty()) return empty
        return try {
            val o = JSONObject(file.readText())
            if (o.optString("owner") != owner) return empty
            val pObj = o.optJSONObject("pending")
            val pending = pObj?.keys()?.asSequence()?.associateWith { pObj.optString(it) }
                ?.filterValues { it.isNotEmpty() }.orEmpty()
            ChatState(owner, o.optString("sessionId"), o.optJSONArray("lines").objects(::lineFrom).takeLast(LINES),
                o.optString("draft"), o.optJSONArray("recentAsks").strings().take(ASKS), pending)
        } catch (_: IOException) {
            empty
        } catch (_: org.json.JSONException) {
            empty
        }
    }

    @Synchronized
    fun save(state: ChatState) {
        val lines = JSONArray()
        for (line in state.lines.takeLast(LINES)) {
            val steps = JSONArray()
            line.steps.forEach { steps.put(it.toJson()) }
            lines.put(JSONObject().put("id", line.id).put("who", line.who.name).put("text", line.text)
                .put("at", line.at).put("steps", steps).put("delivery", line.delivery.name).put("waiting", line.waiting))
        }
        val pendingObj = JSONObject()
        state.pending.forEach { (k, v) -> pendingObj.put(k, v) }
        file.atomicWrite(JSONObject().put("owner", state.owner).put("sessionId", state.sessionId)
            .put("lines", lines).put("draft", state.draft).put("recentAsks", JSONArray(state.recentAsks.take(ASKS)))
            .put("pending", pendingObj).toString())
    }

    @Synchronized
    fun clear() {
        file.delete()
    }

    private fun lineFrom(o: JSONObject): Line? {
        val id = o.optString("id").takeIf { it.isNotEmpty() } ?: return null
        val who = Who.entries.find { it.name == o.optString("who") } ?: return null
        val delivery = Delivery.entries.find { it.name == o.optString("delivery") } ?: Delivery.NONE
        val open = delivery == Delivery.SENDING || delivery == Delivery.WAITING || (delivery == Delivery.NONE && o.optBoolean("waiting"))
        return Line(id, who, o.optString("text"), open, o.optLong("at"), o.optJSONArray("steps").objects(ActivityStep::from), delivery)
    }

    companion object {
        const val LINES = 80
        const val ASKS = 5 // most recent first
    }
}
