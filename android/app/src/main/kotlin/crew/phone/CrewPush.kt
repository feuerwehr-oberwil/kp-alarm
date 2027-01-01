// The push of an alarm or a message: what is in it, and what the phone does with it. The sender encrypts
// the text with this phone's key, so Google sees only the id, some numbers and the kind.
//
// Two numbers for two questions: `rev` says which words are the newest, `r` whether this is a ring the phone did not
// make yet. push/cases.json has the cases, the same for the iPhone.
//
// ⚠️ In doubt it rings: an unknown kind, no `r`, an update of an alarm that never sounded and nobody answered here, a time it cannot judge.
// A push it cannot open rings with a general text, and neither its id nor its numbers count. Only the end of an alarm and
// a check stay silent then too: their kind stands in the open.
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

/** One push. [content] null = this phone could not open it, and the rest may be wrong. [at]: when the sender made it, [r]: which
 *  ring of the alarm it is, from 1; null = not said. */
data class CrewPush(val id: String, val rev: Long, val kind: String, val at: Long?, val content: JSONObject?, val r: Long? = null) {
    enum class Move { NOTHING, RING, SHOW, MESSAGE }

    /**
     * What to do, when the phone already holds [known] of this alarm. [ringing]: the `r` that rings now, -1 = none.
     * [server]: the station's time, null = unknown.
     */
    fun move(known: CrewAlarm?, ringing: Long, server: Long?): Move = when {
        kind == "message" -> Move.MESSAGE
        // late: somebody who hears it now would drive to an Einsatz that is over
        rings(known, ringing) && !(server != null && at != null && server - at > LATE_MS) -> Move.RING
        // the same words again, or older ones
        known != null && !newer(known) && !turnsReal(known) -> Move.NOTHING
        else -> Move.SHOW
    }

    private fun rings(known: CrewAlarm?, ringing: Long): Boolean {
        val rung = maxOf(known?.rung ?: -1, ringing)
        return when {
            kind == ENDED || known?.kind == ENDED && rev <= known.rev -> false
            // it sounded here, or the member answered here: they know
            kind == "update" -> rung < 0 && known?.answer == null
            r == null || turnsReal(known) -> true
            // a repeat is for somebody who did not look yet
            !calls && (known?.answer != null || known?.opened == true) -> false
            else -> r > rung
        }
    }
    /** The first ring of a call: 1, 11, 21 … The numbers behind it are its repeats. */
    val calls get() = r != null && r % 10 == 1L
    /** The alarm was only a test so far: it rings, and what the member did with the test says nothing about this. An answer that was
     *  [CrewAlarm.stays] is kept. */
    fun turnsReal(known: CrewAlarm?) = known?.test == true && kind !in listOf("test", "update", ENDED) && names(known)
    /** It says what the alarm is. Test or not goes by the ring, not by the words: the higher `r`; with the same `r` or none an alarm is one,
     *  whatever its `rev`. */
    private fun names(known: CrewAlarm) = when {
        kind == ENDED || kind == "update" || known.ended -> newer(known)
        r != null && known.call != null && r != known.call -> r > known.call
        else -> kind != "test" || newer(known)
    }
    /** Its words count. The end of an alarm may have the number of the words before it. */
    private fun newer(known: CrewAlarm) = rev > known.rev || rev == known.rev && kind == ENDED && known.kind != ENDED

    companion object {
        const val LATE_MS = 10 * 60_000L
        const val ENDED = "ended"

        /** The station only asks how this phone is: nothing to open, and nothing to see or hear. */
        fun asks(data: Map<String, String>) = "v" in data && data["k"] == "check"

        /** Null = no push of an alarm or a message. */
        fun read(data: Map<String, String>, key: ByteArray?): CrewPush? {
            // «v» with one of its two: also a damaged one counts
            if ("v" !in data || "k" !in data && "c" !in data) return null
            val content = runCatching {
                val open = Cipher.getInstance("AES/GCM/NoPadding")
                open.init(Cipher.DECRYPT_MODE, SecretKeySpec(key!!, "AES"), GCMParameterSpec(128, Base64.decode(data["n"], Base64.DEFAULT)))
                open.updateAAD("${data["id"]}|${data["rev"]}|${data["k"]}|${data["ts"]}${data["r"]?.let { "|$it" }.orEmpty()}".toByteArray())
                JSONObject(String(open.doFinal(Base64.decode(data["c"], Base64.DEFAULT)), Charsets.UTF_8))
            }.getOrNull().takeUnless { data["id"].isNullOrEmpty() }
            return CrewPush(data["id"].orEmpty(), data["rev"]?.toLongOrNull() ?: 0, data["k"].orEmpty(), data["ts"]?.toLongOrNull()?.let { it * 1000 }, content, data["r"]?.toLongOrNull()?.takeIf { it > 0 })
        }
    }

    /** The alarm as the phone keeps it. */
    fun alarm(context: Context, known: CrewAlarm?, now: Long): CrewAlarm {
        val what = if (kind == ENDED) ENDED else if (kind == "test" || kind == "update" && known?.kind == "test") "test" else "alarm"
        val before = known?.let { if (!turnsReal(it)) it else if (it.stays) it.copy(opened = false) else it.copy(answer = null, refused = false, unsent = false, opened = false) } ?: CrewAlarm(id, rev, what, "", receivedAt = now)
        val named = if (known == null || names(known)) before.copy(kind = what, call = r.takeUnless { kind == ENDED || kind == "update" } ?: before.call) else before
        // overtaken: the newer text stays
        if (known != null && !newer(known)) return named
        return named.copy(rev = rev, title = content!!.optString("title").ifBlank { context.getString(R.string.crew_alarm) }, address = content.optString("address"),
            text = content.optString("text"), group = content.optString("group"), lat = content.number("lat"), lng = content.number("lng"))
    }
}

/** Every push of the app. Without a google-services.json nobody starts it. */
class PushService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) { CrewAlarms.receive(this, message.data) }
    override fun onNewToken(token: String) = CrewSync.register(this)
}
