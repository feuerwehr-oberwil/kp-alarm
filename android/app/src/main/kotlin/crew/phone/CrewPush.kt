// The push of an alarm or a message: what is in it, and what the phone does with it. The sender encrypts
// the text with this phone's key, so Google sees only the id, a number and the kind.
//
// ⚠️ In doubt it rings: an unknown kind, an update of an alarm that never sounded and nobody answered here, a time it cannot judge.
// A push it cannot open rings with a general text, and none of its words counts: neither id, number nor kind.
package crew.phone

import android.content.Context
import android.util.Base64
import crew.phone.CrewAlarm.Companion.number
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import org.json.JSONObject

/** One push. [content] null = this phone could not open it, and the rest may be wrong. [at]: when the sender made it, null = not said. */
data class CrewPush(val id: String, val rev: Long, val kind: String, val at: Long?, val content: JSONObject?) {
    enum class Move { NOTHING, RING, SHOW, MESSAGE }

    /**
     * What to do, when the phone already holds [known] of this alarm. [ringing]: the revision that rings now, -1 = none.
     * [server]: the station's time, null = unknown.
     */
    fun move(known: CrewAlarm?, ringing: Long, server: Long?): Move = when {
        kind == "message" -> Move.MESSAGE
        // The same again, or overtaken. A call counts by what sounded: a silent update may come before it.
        known != null && rev <= (if (kind == "update") known.rev else maxOf(known.rung, ringing)) -> Move.NOTHING
        // late: somebody who hears it now would drive to an Einsatz that is over
        server != null && at != null && server - at > LATE_MS -> Move.SHOW
        // it sounded here, or the member answered here: they know
        kind == "update" && (known?.rangAt != null || known?.answer != null) -> Move.SHOW
        else -> Move.RING
    }

    companion object {
        const val LATE_MS = 10 * 60_000L

        /** Null = no push of an alarm or a message. */
        fun read(data: Map<String, String>, key: ByteArray?): CrewPush? {
            // «v» with one of its two: also a damaged one counts
            if ("v" !in data || "k" !in data && "c" !in data) return null
            val content = runCatching {
                val open = Cipher.getInstance("AES/GCM/NoPadding")
                open.init(Cipher.DECRYPT_MODE, SecretKeySpec(key!!, "AES"), GCMParameterSpec(128, Base64.decode(data["n"], Base64.DEFAULT)))
                open.updateAAD("${data["id"]}|${data["rev"]}|${data["k"]}|${data["ts"]}".toByteArray())
                JSONObject(String(open.doFinal(Base64.decode(data["c"], Base64.DEFAULT)), Charsets.UTF_8))
            }.getOrNull().takeUnless { data["id"].isNullOrEmpty() }
            return CrewPush(data["id"].orEmpty(), data["rev"]?.toLongOrNull() ?: 0, data["k"].orEmpty(), data["ts"]?.toLongOrNull()?.let { it * 1000 }, content)
        }
    }

    /** The alarm as the phone keeps it. */
    fun alarm(context: Context, known: CrewAlarm?, now: Long): CrewAlarm {
        // overtaken: the newer text stays
        if (known != null && rev <= known.rev) return known
        val before = known ?: CrewAlarm(id, rev, kind, "", receivedAt = now)
        return before.copy(rev = rev, kind = if (kind == "test" || kind == "update" && known?.kind == "test") "test" else "alarm",
            title = content!!.optString("title").ifBlank { context.getString(R.string.crew_alarm) }, address = content.optString("address"),
            text = content.optString("text"), group = content.optString("group"), lat = content.number("lat"), lng = content.number("lng"))
    }
}

/** Every push of the app. Without a google-services.json nobody starts it. */
class PushService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) { CrewAlarms.receive(this, message.data) }
    override fun onNewToken(token: String) = CrewSync.register(this)
}
