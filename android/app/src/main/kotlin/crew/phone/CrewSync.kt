// What this phone tells the station for its member: itself, the answers, the receipts
// and «in» or «out». Each word waits in CrewStore until the station has it, over a restart too. It is sent at once
// and, when that fails, by a job of Android (WhenOnline.CREW).
//
// The session is the member's own cookie out of the web view. Only that cookie goes along, and only to /api/crew. Everything
// here belongs to one sign-in: with another cookie nothing is sent, and the end of the session ends it. Nothing here logs.
package crew.phone

import android.app.job.JobInfo
import android.app.job.JobScheduler
import android.content.ComponentName
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Base64
import android.webkit.CookieManager
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/** [status] 0 = the station itself did not answer. [date]: its time, null = not said. */
data class CrewReply(val status: Int, val body: String = "", val date: Long? = null)

object CrewSync {
    const val COOKIE = "crew_session"
    /** not sent: another member's session, or none */
    private const val NOT_OURS = -1
    /** The station's codes behind a 401: it ended this session, or it does not know it. */
    private const val SIGNED_OUT = "signed_out"
    private const val UNKNOWN = "session_unknown"
    /** the form of the push that this app reads (push/) */
    private const val PROTO = 2
    /** What a person calls this phone, to tell a lost one from the new one. ⚠️ Never a serial number or the owner's own name for it. */
    internal fun model() = (if (Build.MODEL.startsWith(Build.MANUFACTURER, ignoreCase = true)) Build.MODEL else "${Build.MANUFACTURER} ${Build.MODEL}").replaceFirstChar(Char::uppercase).take(60)
    /** the checks that every server takes */
    private val OLDEST = arrayOf("notifications", "loud", "battery", "location")
    private val line = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    /** The network; a test answers itself. */
    internal var ask: (station: String, session: String, method: String, path: String, body: String) -> CrewReply = ::request
    /** The session of now at this station; a test has its own. */
    internal var session: (String) -> String? = { station ->
        CookieManager.getInstance().getCookie("$station/api/crew").orEmpty().split(';').map { it.trim() }.firstOrNull { it.startsWith("$COOKIE=") }?.substringAfter('=')
    }
    private fun mark(session: String) = Base64.encodeToString(MessageDigest.getInstance("SHA-256").digest(session.toByteArray()), Base64.NO_WRAP)

    /** The last answer to an alarm that the station decided on: its `at`, and what became of it. */
    private val outcomes = ConcurrentHashMap<String, Pair<String, Said>>()
    /** OTHER: another phone of the member said something later, and that holds. */
    enum class Said { SENT, REFUSED, OTHER }
    /** Null = still waiting. */
    fun outcome(id: String, at: String) = outcomes[id]?.takeIf { it.first == at }?.second

    /** The phone belongs to the session of now, with its own id and key. What another sign-in left goes. False = nobody is signed in. */
    fun signIn(context: Context): Boolean = synchronized(CrewAlarms) {
        val now = StationAddress.chosen(context)?.let(session)?.let(::mark) ?: return false
        if (CrewStore.session(context) != now) {
            CrewPhone.clear(context)
            CrewStore.session(context, now)
        }
        CrewStore.identity(context)
        true
    }

    /** This phone and what it found out about itself. Nothing when no member is signed in. */
    fun register(context: Context, done: () -> Unit = {}) {
        if (!CrewStore.active(context)) return done()
        CrewStore.say(context, "device:", JSONObject())
        now(context, done)
    }

    private const val DAILY = 5
    /** From now on `register` runs once a day, also when nobody opens the app: the station sees a phone that would stay silent. ⚠️ Not
     *  from the job itself: scheduled again, Android would stop the one that runs. */
    fun daily(context: Context) {
        context.getSystemService(JobScheduler::class.java).schedule(JobInfo.Builder(DAILY, ComponentName(context, CrewJob::class.java))
            .setPeriodic(24 * 3600_000L).setPersisted(true).setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).build())
    }
    /**
     * After an update of the app the station has to hear which build this is, or it goes on in the form of the old one. ⚠️ Xiaomi does
     * not start an updated app, so every push and every round looks. Whether there is something to say.
     */
    private fun renew(context: Context): Boolean = synchronized(CrewAlarms) {
        if (!CrewStore.active(context)) return false
        if (context.getSystemService(JobScheduler::class.java).getPendingJob(DAILY) == null) daily(context)
        val build = CrewStore.confirmed(context)?.substringAfterLast(' ')
        if (build == null || build == "${BuildConfig.VERSION_CODE}") return false
        if (CrewStore.words(context).none { it.key == "device:" }) CrewStore.say(context, "device:", JSONObject())
        true
    }
    fun afterUpdate(context: Context) { if (renew(context)) now(context) }
    fun isDaily(job: Int) = job == DAILY
    fun clear(context: Context) = context.getSystemService(JobScheduler::class.java).cancel(DAILY)

    /** What became of one push. Said again it replaces what still waits; the station keeps a `rang` once it has it. */
    fun receipt(context: Context, ring: CrewRinging, rang: Boolean) = receipt(context, ring.id, ring.rev, ring.r, ring.since, rang)
    /** A push that made no sound. */
    fun receipt(context: Context, push: CrewPush, at: Long) = receipt(context, push.id, push.rev, push.r, at, false)
    private fun receipt(context: Context, id: String, rev: Long, r: Long?, at: Long, rang: Boolean) {
        val key = "receipt:$id:$rev:${r ?: 1}"
        // that it rang stays true, whatever comes after it under the same numbers
        val sounded = rang || CrewStore.words(context).any { it.key == key && it.body.optBoolean("rang") }
        CrewStore.say(context, key, JSONObject().put("alarm_id", id).put("rev", rev).put("r", r ?: 1)
            .put("device_id", CrewStore.device(context)).put("received_at", CrewStore.iso(at)).put("rang", sounded))
        now(context)
    }

    fun later(context: Context) { if (CrewStore.words(context).isNotEmpty()) WhenOnline.CREW.wait(context) }

    /** Sends what waits, now. [done] comes once, after 8 s at the latest: a broadcast may not wait longer. */
    fun now(context: Context, done: () -> Unit = {}) {
        val app = context.applicationContext
        later(app)
        var open = true
        val once = Runnable { if (open) { open = false; done() } }
        main.postDelayed(once, 8_000)
        // the job stays: it may already belong to a newer word, and with nothing left it does nothing
        run(app) { main.post(once) }
    }

    /** One round. [then] hears whether nothing is left to try. */
    fun run(context: Context, then: (Boolean) -> Unit) = line.execute { then(runCatching { round(context) }.getOrDefault(false)) }

    internal fun round(context: Context): Boolean {
        if (!CrewStore.active(context)) return true
        // One round is for one member at one station: whoever signs in meanwhile must not say these words.
        val station = StationAddress.chosen(context) ?: return true
        val phone = CrewStore.device(context)
        renew(context)
        fun ours() = StationAddress.chosen(context) == station && CrewStore.device(context) == phone
        fun once(method: String, path: String, body: String): CrewReply {
            val now = session(station)
            if (now == null || !ours() || CrewStore.session(context) != mark(now)) return CrewReply(NOT_OURS)
            val reply = ask.invoke(station, now, method, path, body)
            // a page or a refusal of something before the station
            val own = json(reply)?.takeIf { reply.status in 200..299 || it.has("detail") }
            if (own == null) return CrewReply(0)
            synchronized(CrewAlarms) {
                if (!ours()) return CrewReply(NOT_OURS)
                reply.date?.let { CrewStore.serverTime(context, it) }
            }
            return reply
        }
        /** ⚠️ Only «signed_out», said to «who am I» as well, ends the sign-in: a wrong end makes the phone silent. After any other 401 all
         *  of it stays, rings, and is sent again. */
        fun ask(method: String, path: String, body: String): CrewReply {
            val reply = once(method, path, body)
            if (reply.status != 401) return reply
            val me = once("GET", "me", "")
            if (me.status == NOT_OURS) return me
            if (!signedOut(me)) return CrewReply(0)
            // its alarms and buttons go too
            synchronized(CrewAlarms) {
                if (!ours()) return@synchronized
                CrewPhone.clear(context)
                CrewPhone.tell("state")
                if (!CrewPhone.looked) CrewAlarms.signedOut(context)
            }
            return CrewReply(NOT_OURS)
        }
        /** Something that has a moment, at `at`. */
        fun timed(word: CrewWord, path: String, body: JSONObject): CrewReply {
            // any reply of the station tells its time
            if (CrewStore.serverTime(context) == null) ask("GET", "me", "").let { if (it.status == 0 || it.status == NOT_OURS) return it }
            val at = synchronized(CrewAlarms) { if (ours()) CrewStore.moment(context, word) else return CrewReply(NOT_OURS) }
            return ask("PUT", path, body.put("at", at).toString())
        }
        fun press(word: CrewWord): CrewReply {
            val reply = timed(word, "alarms/${URLEncoder.encode(word.alarm, "UTF-8").replace("+", "%20")}/answer", JSONObject().put("answer", word.body.getString("answer")).put("rev", word.body.opt("rev")).put("test", word.body.opt("test")).put("press", word.body.opt("press")))
            return if (reply.status in 200..299 && holds(reply) == null) CrewReply(0) else reply
        }
        // Somebody presses a button and waits: the answers first. The phone itself last: it may wait for Google.
        val words = CrewStore.words(context).sortedBy { listOf("answer", "status", "receipt", "device").indexOf(it.key.substringBefore(':')) }
        val receipts = words.filter { it.key.startsWith("receipt:") }.take(200)
        for (word in words) {
            val reply = try { when (word.key.substringBefore(':')) {
                "answer" -> press(word)
                "status" -> timed(word, "status", JSONObject().put("available", word.body.getBoolean("available")).put("source", word.body.getString("source")))
                else -> continue
            } } catch (_: JSONException) {
                // a word that nobody can read goes alone
                CrewStore.done(context, word)
                continue
            }
            if (reply.status == NOT_OURS) return true
            // whoever presses or signs in now waits: this is for the word that still stands
            synchronized(CrewAlarms) { if (settled(context, word, reply) && word.key.startsWith("answer:")) answered(context, word, reply) }
        }
        if (receipts.isNotEmpty()) {
            val reply = ask("POST", "receipts", JSONArray(receipts.map { it.body }).toString())
            if (reply.status == NOT_OURS) return true
            val unknown = json(reply)?.optJSONArray("unknown")?.let { all -> (0 until all.length()).map(all::getString).toSet() }.orEmpty()
            receipts.forEach { settled(context, it, if (it.body.getString("alarm_id") in unknown) CrewReply(404) else reply) }
        }
        words.firstOrNull { it.key == "device:" }?.let {
            val reply = device(context, phone, ::ask)
            if (reply.status == NOT_OURS) return true
            settled(context, it, reply)
        }
        CrewPhone.tell("state")
        return CrewStore.words(context).isEmpty()
    }

    private fun code(reply: CrewReply) = json(reply)?.optJSONObject("detail")?.opt("code") as? String
    /** The station ended this session. */
    private fun signedOut(reply: CrewReply) = reply.status == 401 && code(reply) == SIGNED_OUT
    /** After a sign-out: the station has no such session any more. */
    internal fun ended(reply: CrewReply) = reply.status == 204 || reply.status == 401 && code(reply) in listOf(SIGNED_OUT, UNKNOWN)
    /** Null = no JSON object, so nothing the station said. */
    private fun json(reply: CrewReply) = runCatching { JSONObject(reply.body) }.getOrNull()
    /** The member's answer as the station has it now. */
    private fun holds(reply: CrewReply) = json(reply)?.optString("my_answer")?.takeIf { it == CrewStore.COMING || it == CrewStore.NOT_COMING }

    /** The station decided on an answer. */
    private fun answered(context: Context, word: CrewWord, reply: CrewReply) {
        val given = word.body.getString("answer")
        val holds = holds(reply) ?: given
        val said = when (outcome(reply)) {
            // its time is over
            Outcome.LATER -> return CrewAlarms.givenUp(context, word.alarm)
            Outcome.NEVER -> Said.REFUSED
            Outcome.DONE -> if (holds == given) Said.SENT else Said.OTHER
        }
        outcomes[word.alarm] = word.body.getString("at") to said
        CrewAlarms.settled(context, word.alarm, holds, said == Said.REFUSED)
        CrewPhone.answered(word.alarm, holds, said == Said.SENT, said == Said.REFUSED)
    }

    /**
     * What a reply means for a word, the same on the iPhone (CrewCall.outcome). NEVER = the station refuses it for good: it
     * says so with a code of its own, `{"detail": {"code": …}}`. ⚠️ Any other refusal may come from something before the station,
     * or mean «not yet» (the push of an alarm may overtake the station's own copy of it): it goes again.
     */
    private enum class Outcome { DONE, LATER, NEVER }
    private fun outcome(reply: CrewReply) = when (reply.status) {
        in 200..299 -> Outcome.DONE
        in 400..499 -> if (code(reply).isNullOrEmpty()) Outcome.LATER else Outcome.NEVER
        else -> Outcome.LATER
    }
    /** Whether [word] is off the list. After [CrewStore.WORD_MS] nobody waits for it any more. */
    private fun settled(context: Context, word: CrewWord, reply: CrewReply): Boolean {
        if (outcome(reply) == Outcome.LATER && System.currentTimeMillis() - word.since < CrewStore.WORD_MS) return false
        return CrewStore.done(context, word)
    }

    private fun device(context: Context, phone: String, ask: (String, String, String) -> CrewReply): CrewReply {
        var token: String? = null
        val answered = CountDownLatch(1)
        PushToken.current(context) { token = it; answered.countDown() }
        // an answer may wait behind this; what Google gives later is there at the next try
        if (!answered.await(5, TimeUnit.SECONDS) || token == null) return CrewReply(0)
        val muted = CrewStore.mutedUntil(context)
        // ⚠️ before the lock: the Keystore can take its time, and an answer must not wait for it
        val known = CrewStore.key(context)
        // not while the member signs out: this would make a key and channels again
        val (key, checks) = synchronized(CrewAlarms) {
            if (CrewStore.device(context) != phone) return CrewReply(NOT_OURS)
            // from here on nothing is confirmed until the station says so
            CrewStore.confirmed(context, null)
            (known?.let { Base64.encodeToString(it, Base64.NO_WRAP) } ?: CrewStore.identity(context).second) to CrewChecks.all(context)
        }
        fun say(checks: JSONObject) = ask("PUT", "devices/$phone", JSONObject().put("platform", "android").put("push_token", token!!.ifEmpty { JSONObject.NULL })
            .put("payload_key", key).put("app_version", BuildConfig.VERSION_NAME).put("build", BuildConfig.VERSION_CODE).put("proto", PROTO).put("model", model())
            .put("checks", checks).put("muted", muted != null).put("muted_until", muted?.let { CrewStore.iso(CrewStore.atStation(context, it)) } ?: JSONObject.NULL).toString())
        // the end of a silence goes there by the station's clock, and any reply tells it
        if (muted != null && CrewStore.serverTime(context) == null) ask("GET", "me", "")
        // a server from before a check refuses all of it because of that one
        val reply = say(checks).let { if (it.status == 422) say(JSONObject(checks, OLDEST)) else it }
        synchronized(CrewAlarms) { if (reply.status in 200..299 && CrewStore.device(context) == phone) CrewStore.confirmed(context, "${token!!.isNotEmpty()} ${said(checks, muted)}") }
        return reply
    }
    /** What the station knows of this phone, to see when that is old. */
    private fun said(checks: JSONObject, muted: Long?) = "$checks $muted ${BuildConfig.VERSION_CODE}"
    fun registered(context: Context) = CrewStore.confirmed(context)?.startsWith("true ") == true && CrewStore.words(context).none { it.key == "device:" }
    /** Whether the checks, the member's switch or the app changed since the station heard of them. */
    fun outdated(context: Context) = CrewStore.confirmed(context)?.substringAfter(' ') != said(CrewChecks.all(context), CrewStore.mutedUntil(context))

    private fun request(station: String, session: String, method: String, path: String, body: String): CrewReply {
        val connection = URL("$station/api/crew/$path").openConnection() as HttpURLConnection
        return try {
            connection.requestMethod = method
            connection.connectTimeout = 5_000
            connection.readTimeout = 8_000
            // the session goes to this station and nowhere else
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.setRequestProperty("Cookie", "$COOKIE=$session")
            connection.setRequestProperty("Content-Type", "application/json")
            if (method != "GET") { connection.doOutput = true; connection.outputStream.use { it.write(body.toByteArray()) } }
            val status = connection.responseCode
            val text = if (status in 200..299) connection.inputStream else connection.errorStream
            CrewReply(status, text?.use { String(it.readUpTo(100_000), Charsets.UTF_8) }.orEmpty(), connection.date.takeIf { it > 0 })
        } catch (_: IOException) { CrewReply(0) } finally { connection.disconnect() }
    }
}
