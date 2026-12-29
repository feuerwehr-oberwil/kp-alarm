// Signing out, also without a network. The page ends its session with DELETE /api/crew/session. The phone takes that
// request over: the session leaves the web view at once, and a sealed note keeps it for one use, to end it at the
// station as soon as that answers. Nothing else of the sign-in stays, and the note goes only to the station it belongs to.
package crew.phone

import android.content.Context
import android.webkit.CookieManager
import java.util.concurrent.Executors
import org.json.JSONArray
import org.json.JSONObject

object Goodbye {
    /** By then the session is over at the station anyway, or the station is gone. */
    private const val KEEP_MS = 90 * 24 * 3600_000L
    private val line = Executors.newSingleThreadExecutor()
    /** Takes the session out of the web view; a test has none. */
    internal var forget: (String) -> Unit = { station ->
        CookieManager.getInstance().run { setCookie("$station/api/crew", "${CrewSync.COOKIE}=; Path=/api/crew; Max-Age=0"); flush() }
    }

    private fun prefs(context: Context) = context.getSharedPreferences("goodbye", Context.MODE_PRIVATE)
    @Synchronized private fun notes(context: Context) = JSONArray(prefs(context).getString("notes", "[]")).let { all -> (0 until all.length()).map(all::getString) }
    @Synchronized private fun change(context: Context, how: (List<String>) -> List<String>) = prefs(context).edit().putString("notes", JSONArray(how(notes(context))).toString()).commit()

    /** The page signs out at [station]. False = the phone could not take it over, and the page's request goes its usual way. */
    fun say(context: Context, station: String): Boolean {
        val session = CrewSync.session(station) ?: return false
        val note = runCatching {
            CrewStore.vault.wrap(JSONObject().put("station", station).put("session", session).put("since", System.currentTimeMillis()).toString().toByteArray())
        }.getOrNull() ?: return false
        if (!change(context) { it + note }) return false
        forget(station)
        WhenOnline.GOODBYE.wait(context)
        run(context.applicationContext) {}
        return true
    }

    /** [then] hears whether nothing is left to say. */
    fun run(context: Context, then: (Boolean) -> Unit) = line.execute { then(runCatching { round(context) }.getOrDefault(false)) }

    internal fun round(context: Context): Boolean {
        for (note in notes(context)) if (said(note)) change(context) { it - note }
        return notes(context).isEmpty()
    }
    private fun said(note: String): Boolean {
        // the phone lost the key that opens it
        val open = runCatching { JSONObject(String(CrewStore.vault.unwrap(note))) }.getOrNull() ?: return true
        if (System.currentTimeMillis() - open.getLong("since") > KEEP_MS) return true
        val reply = CrewSync.ask(open.getString("station"), open.getString("session"), "DELETE", "session", "")
        // a page before the station may say 200 or 401 as well
        return reply.status == 204 || CrewSync.signedOut(reply)
    }
}
