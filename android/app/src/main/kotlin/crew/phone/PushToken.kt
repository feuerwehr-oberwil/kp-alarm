// The phone's address for pushes. A station that is left may go on sending to it until Firebase knows, and that needs a
// network. So the wish to end it is kept until it is done, also over a restart and a change of the station.
package crew.phone

import android.content.Context
import com.google.firebase.messaging.FirebaseMessaging

object PushToken {
    private val asking = mutableListOf<(Boolean) -> Unit>()
    /** Firebase's own answer; a test puts another one here. */
    internal var delete: ((Boolean) -> Unit) -> Unit = { Firebase.delete(it) }
    internal var ask: ((String?) -> Unit) -> Unit = { Firebase.ask(it) }

    /** This phone's address for pushes. [done] hears null when Firebase does not answer now, and "" in a
     *  build without a google-services.json, which never has one. */
    fun current(context: Context, done: (String?) -> Unit) = settle(context) { clean ->
        if (!clean) done(null)
        else try { ask(done) } catch (_: IllegalStateException) { done("") }
    }

    private object Firebase {
        fun delete(done: (Boolean) -> Unit) {
            val messaging = FirebaseMessaging.getInstance()
            messaging.isAutoInitEnabled = false
            messaging.deleteToken().addOnCompleteListener { done(it.isSuccessful) }
        }
        fun ask(done: (String?) -> Unit) {
            val messaging = FirebaseMessaging.getInstance()
            // from here on Firebase reports a new registration by itself (PushService)
            messaging.isAutoInitEnabled = true
            messaging.token.addOnCompleteListener { done(if (it.isSuccessful) it.result else null) }
        }
    }

    private fun prefs(context: Context) = context.getSharedPreferences("push", Context.MODE_PRIVATE)
    private fun owed(context: Context) = prefs(context).getBoolean("delete", false)

    /** Deletes it now, or as soon as there is a network. [done] hears about now. */
    fun forget(context: Context, done: (Boolean) -> Unit = {}) {
        prefs(context).edit().putBoolean("delete", true).commit()
        WhenOnline.PUSH_TOKEN.wait(context)
        settle(context, done)
    }

    /** Whether nothing is left to delete. Firebase hands out the old registration until then, so a new
     *  one must wait for this. */
    fun settle(context: Context, done: (Boolean) -> Unit) {
        if (!owed(context)) return done(true)
        if (!WhenOnline.online(context)) return done(false)
        // everybody waits for the one deletion that runs: a second one could end the registration made after the first
        synchronized(asking) { asking += done; if (asking.size > 1) return }
        val app = context.applicationContext
        try { delete { ok -> answer(app, ok) } } catch (_: IllegalStateException) { answer(app, true) }
    }

    private fun answer(context: Context, ok: Boolean) {
        if (ok) {
            prefs(context).edit().remove("delete").commit()
            WhenOnline.PUSH_TOKEN.cancel(context)
        }
        synchronized(asking) { asking.toList().also { asking.clear() } }.forEach { it(ok) }
    }
}
