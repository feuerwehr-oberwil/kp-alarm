// The alarm on this phone: it rings at the alarm volume, also on silent, locked and with the app
// closed, until somebody answers, takes «Ton aus» or a minute is over. Then it stays as a silent notice with
// the same two answers. Nothing here needs the page or the network.
// A test rings the same and asks for one press, «Gehört».
//
// `CrewRing` plays the sound itself, so it knows that it sounds. Where that does not work (Android refuses the service, or
// «Bitte nicht stören» mutes alarms) the notice does it: Android plays its channel's sound again and again, and
// lets it through once the member allowed that. It counts as rung then, unless a setting keeps it silent.
//
// Before the first unlock after a restart the phone cannot open a push. It rings with a general text then.
package crew.phone

import android.annotation.SuppressLint
import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import java.util.UUID
import org.json.JSONObject

/** The sounds both apps ship (sounds/make.mjs); Gradle copies them to res/raw. */
object CrewSounds {
    const val FIRST = "pager"
    /** Heard on silent, at the volume of the alarm clock. */
    val LOUD: AudioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build()
    val files = linkedMapOf("pager" to R.raw.crew_pager, "siren" to R.raw.crew_siren, "horn" to R.raw.crew_horn, "bell" to R.raw.crew_bell, "buzzer" to R.raw.crew_buzzer)
    val names = mapOf("pager" to R.string.crew_sound_pager, "siren" to R.string.crew_sound_siren, "horn" to R.string.crew_sound_horn,
        "bell" to R.string.crew_sound_bell, "buzzer" to R.string.crew_sound_buzzer)

    fun player(context: Context, id: String): MediaPlayer? =
        MediaPlayer.create(context, files.getValue(id), LOUD, AudioManager.AUDIO_SESSION_ID_GENERATE)
}

object CrewAlarms {
    /** the sound of one round */
    const val RING_MS = 60_000L
    /** the quiet between two rounds */
    const val PAUSE_MS = 20_000L
    /** An alarm that nobody answers rings three rounds. A test has one. */
    const val RINGS_MS = 3 * RING_MS + 2 * PAUSE_MS
    /** a ring counts so long after its last sound: what ends it comes in this time */
    const val SPARE_MS = 5_000L
    private const val RING_ID = 81
    private const val OPEN_ID = 82
    private const val MESSAGE_ID = 83
    private const val OUT_ID = 84
    /** the messages and the alarms that no longer ring */
    const val NOTICES = "crew-notices"
    /** the ring while the service makes the sound: it needs the whole screen, and no second sound */
    const val SCREEN = "crew-screen"
    private const val RINGS = "crew-alarm-"
    /** extra of a tap on an alarm: its id */
    const val OPEN = "crew.phone.crew"
    /** extra of a tap on a message: the page it opens */
    const val PAGE = "crew.phone.page"
    const val MESSAGES = "messages"
    const val EVENTS = "events"
    /** extra of a button: the ring it ends */
    const val TOKEN = "crew.phone.crew.ring"
    private const val FIXED = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
    private val BUZZ = longArrayOf(0, 800, 400, 800, 400, 800, 1200)

    /** A push. False = none of an alarm or a message. */
    fun receive(context: Context, data: Map<String, String>, now: Long = System.currentTimeMillis()): Boolean {
        val open = CrewStore.unlocked(context)
        if (CrewPush.asks(data)) { if (open) CrewSync.register(context); return true }
        // ⚠️ outside the lock: the Keystore can take its time, and an answer must not wait for it
        val member = CrewStore.device(context)
        val push = CrewPush.read(data, if (open) CrewStore.key(context) else null) ?: return false
        take(context, push, member, now)
        // ⚠️ last, and no fault of it may end a ring
        if (open) runCatching { CrewSync.afterUpdate(context) }
        return true
    }
    /** [member]: the sign-in whose key read [read]. */
    @Synchronized private fun take(context: Context, read: CrewPush, member: String, now: Long) {
        // signed out, or this station is left: the sender does not know it yet
        if (!CrewStore.active(context)) return
        val push = if (CrewStore.device(context) == member) read else read.copy(content = null)
        val muted = CrewStore.muted(context)
        if (push.content == null) {
            if (push.kind == CrewPush.ENDED) return
            val time = SystemClock.elapsedRealtime()
            val rings = CrewStore.ringing(context)?.takeIf { time < it.over }
            val test = push.kind == "test"
            // sounds, or begins to; not when Android ended the app meanwhile
            val sounds = rings != null && rings.sounds(time) && (rings.loud || CrewRing.has(rings.token) || now - rings.since in 0..SPARE_MS)
            // awake already: it stands beside the one that sounds. In a pause nobody would hear it, but a test never takes the rounds of another ring
            if (!muted) if (sounds || test && rings != null) show(context, general(context, now)) else ring(context, null, now, test)
            return
        }
        val known = CrewStore.alarm(context, push.id)
        val rings = CrewStore.ringing(context)?.takeIf { it.id == push.id }
        val move = push.move(known, rings?.let { it.r ?: 0 } ?: -1, CrewStore.serverTime(context))
            // a test never takes the rounds of a real alarm
            .let { if (it == CrewPush.Move.RING && push.kind == "test" && rings == null && real(context)) CrewPush.Move.SHOW else it }
        if (move == CrewPush.Move.NOTHING) return
        if (move == CrewPush.Move.MESSAGE) { if (!muted) message(context, push); return }
        // each call wants its own look
        val alarm = push.alarm(context, known, now).let { if (move == CrewPush.Move.RING && push.calls) it.copy(opened = false) else it }
        // «Gehört» for the test must not reach the station as «Ich komme»
        if (push.turnsReal(known) && known?.stays != true) CrewStore.words(context).filter { it.key == "answer:${push.id}" }.forEach { CrewStore.done(context, it) }
        // new words for the alarm that rings, whose sound and receipt stay its own
        val words = rings != null && move == CrewPush.Move.SHOW && !alarm.ended
        if (rings != null && !words) quiet(context, rings.token)
        when {
            // the sender does not know yet that this phone is switched off: it only stands in the app
            muted -> { CrewStore.keep(context, alarm); CrewSync.receipt(context, push, now) }
            words -> {
                CrewStore.keep(context, alarm)
                CrewScreen.renew()
                post(context, rings!!, again = true)
                CrewSync.receipt(context, push, now)
            }
            move == CrewPush.Move.RING -> { CrewStore.keep(context, alarm); ring(context, push, now) }
            else -> {
                CrewStore.keep(context, alarm)
                show(context, alarm)
                CrewScreen.renew()
                CrewSync.receipt(context, push, now)
            }
        }
        CrewPhone.tell("alarm", push.id)
    }

    /** The member's switch for this phone: off [until] then, null = on. Off = no ring and no notice; what arrives stands in the app. */
    @Synchronized fun mute(context: Context, until: Long?) {
        CrewStore.muteUntil(context, until)
        if (until == null) return
        quiet(context)
        hide(context)
    }

    /** [push] null = the general alarm. A [test] has one round. */
    private fun ring(context: Context, push: CrewPush?, now: Long, test: Boolean = push != null && CrewStore.alarm(context, push.id)?.test == true) {
        // ⚠️ asked first: the notice of the one before can light the screen
        val dark = !context.getSystemService(PowerManager::class.java).isInteractive
        // the one before ends here and stays as a notice
        quiet(context)
        val ring = CrewRinging(UUID.randomUUID().toString(), push?.id.orEmpty(), push?.rev ?: 0, push?.r, now, SystemClock.elapsedRealtime() + (if (test) RING_MS else RINGS_MS) + SPARE_MS, CrewStore.boot(context))
        CrewStore.ring(context, ring)
        // still open from the alarm before: Android does not start it again, and its buttons must answer this one
        CrewScreen.rings(dark)
        channels(context)
        timers(context, ring)
        start(context, ring)
    }

    /**
     * Wakes this app for the start of each further round and for the end, also when Android ended it meanwhile. ⚠️ A timer is only a
     * wake-up: some phones (Xiaomi) fire those of an app together, more than a minute early. What is due, [tick] asks the clock.
     */
    private fun timers(context: Context, ring: CrewRinging) {
        val alarms = context.getSystemService(AlarmManager::class.java)
        val now = SystemClock.elapsedRealtime()
        for (n in TIMERS) {
            val at = if (n == 0) ring.over + 2_000 else ring.over - RINGS_MS + n * (RING_MS + PAUSE_MS)
            if (at <= now) continue
            if (CrewChecks.mayRing(context)) alarms.setExactAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, at, timerIntent(context, ring, n))
            else alarms.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, at, timerIntent(context, ring, n))
        }
    }
    /** A ring is under way that is no test. */
    private fun real(context: Context) = CrewStore.ringing(context)?.let { SystemClock.elapsedRealtime() < it.over && stored(context, it)?.test != true } == true
    /** The app starts. A ring that was under way when Android ended it goes on at once: its timers can come late. */
    fun resume(context: Context) { CrewStore.ringing(context)?.let { tick(context, it.token) } }
    /** A timer of the ring [token], early, late or on time: over is over, else it goes on. */
    @Synchronized fun tick(context: Context, token: String) {
        val ring = CrewStore.ring(context)?.takeIf { it.token == token } ?: return
        val time = SystemClock.elapsedRealtime()
        if (ring.boot != CrewStore.boot(context) || time >= ring.over || CrewStore.muted(context)) return quiet(context, token)
        // The app ended between the answer and the end of its ring. ⚠️ An answer from before this ring does not count: a new call rings all its rounds
        val alarm = stored(context, ring)
        if (alarm != null && (alarm.ended || CrewStore.waitsSince(context, ring.id)?.let { time - it >= ring.over - RINGS_MS } == true)) return quiet(context, token)
        // the one that fired early is gone
        timers(context, ring)
        // Android ended the app meanwhile
        if (!CrewRing.has(token) && ring.sounds(time)) start(context, ring)
    }

    /** The service makes the sound, or else the notice. */
    private fun start(context: Context, ring: CrewRinging) {
        val served = CrewRing.may(context) && runCatching {
            ContextCompat.startForegroundService(context, Intent(context, CrewRing::class.java).putExtra(TOKEN, ring.token))
        }.isSuccess
        if (served) return
        if (CrewChecks.mayShow(context)) aloud(context, ring) else quiet(context, ring.token)
    }

    /** The notice makes the sound of [ring]. */
    @Synchronized fun aloud(context: Context, ring: CrewRinging) {
        val loud = CrewStore.ringing(context)?.takeIf { it.token == ring.token }?.copy(loud = true) ?: return
        CrewStore.ring(context, loud)
        CrewRing.raise(context, ring.token)
        post(context, loud)
        if (CrewChecks.noticeLoud(context)) sounded(context, loud)
    }

    /** The tone of [ring] is there. It counts once: the notice may go on for a player that broke off. */
    @Synchronized fun sounded(context: Context, ring: CrewRinging) {
        val now = CrewStore.ringing(context)?.takeIf { it.token == ring.token && !it.heard } ?: return
        CrewStore.ring(context, now.copy(heard = true))
        val alarm = stored(context, ring) ?: return
        CrewStore.keep(context, alarm.copy(rung = maxOf(alarm.rung, ring.r ?: 0)))
        CrewSync.receipt(context, ring, true)
        CrewPhone.tell("alarm", alarm.id)
    }

    private fun stored(context: Context, ring: CrewRinging) = if (ring.id.isEmpty() || !CrewStore.unlocked(context)) null else CrewStore.alarm(context, ring.id)
    private fun general(context: Context, at: Long) = CrewAlarm("", 0, "alarm", context.getString(R.string.crew_unreadable), receivedAt = at)
    /** What [ring] shows. */
    fun shown(context: Context, ring: CrewRinging) = stored(context, ring) ?: general(context, ring.since)

    /** The ringing notice. [again]: new words for the one that rings, whose sound goes on. */
    @SuppressLint("MissingPermission") private fun post(context: Context, ring: CrewRinging, again: Boolean = false) {
        if (CrewChecks.mayShow(context)) NotificationManagerCompat.from(context).notify(RING_ID, ringNote(context, ring, again))
    }

    /** No sound any more; the alarm that rang stays as a silent notice. [token]: only that ring, null = whatever rings. */
    @Synchronized fun quiet(context: Context, token: String? = null) = end(context, token, true)
    private fun end(context: Context, token: String?, stays: Boolean) {
        val ring = CrewStore.ring(context)?.takeIf { token == null || it.token == token } ?: return
        CrewStore.ring(context, null)
        context.getSystemService(AlarmManager::class.java).run { TIMERS.forEach { cancel(timerIntent(context, ring, it)) } }
        // it never sounded for sure
        if (!ring.heard && stored(context, ring) != null) CrewSync.receipt(context, ring, false)
        if (stays) show(context, shown(context, ring))
        // ⚠️ before the service ends: from Android 17 on only a running one may change the volume
        CrewRing.volumeBack(context)
        CrewRing.end(ring.token)
        NotificationManagerCompat.from(context).cancel(RING_ID)
        CrewScreen.renew()
    }

    /** The app is open: the general alarm said what it had to say. */
    @Synchronized fun opened(context: Context) {
        CrewStore.ringing(context)?.takeIf { it.id.isEmpty() }?.let { end(context, it.token, false) }
        NotificationManagerCompat.from(context).run { cancel("", OPEN_ID); cancel(OUT_ID) }
    }

    /** The station ended the sign-in, and nobody looks at the app: one silent notice says that this phone rings no more. Its page says it
     *  from then on. */
    @SuppressLint("MissingPermission") fun signedOut(context: Context) {
        if (!CrewChecks.mayShow(context)) return
        noticeChannel(context)
        NotificationManagerCompat.from(context).notify(OUT_ID, NotificationCompat.Builder(context, NOTICES)
            .setSmallIcon(R.drawable.ic_stat_alarm).setColor(ContextCompat.getColor(context, R.color.alarm))
            .setContentTitle(context.getString(R.string.crew_out, context.getString(R.string.app_name))).setContentText(context.getString(R.string.crew_out_text))
            .setContentIntent(open(context, "")).setAutoCancel(true).setSilent(true).build())
    }

    /** The member looks at this alarm: its ring ends, and no repeat of it rings. */
    @Synchronized fun looked(context: Context, id: String) {
        CrewStore.alarm(context, id)?.let { CrewStore.keep(context, it.copy(opened = true)) }
        CrewStore.ringing(context)?.takeIf { it.id == id }?.let { quiet(context, it.token) }
    }

    /**
     * The member's word, from the page or the lock screen. It ends the ring and goes to the station. [member]: the sign-in that
     * the button was made for. [heard]: it said «Gehört», which is no word about an alarm that is no test any more. [rev]: the words that
     * the page or the notice showed. Null for both = what this phone has. The `at` it is known by here, null = nothing happened.
     */
    @Synchronized fun answer(context: Context, id: String, answer: String, member: String = CrewStore.device(context), heard: Boolean? = null, rev: Long? = null): String? {
        if (!CrewStore.active(context) || member != CrewStore.device(context)) return null
        val known = CrewStore.alarm(context, id)
        if (heard == true && known?.test == false) return null
        val press = CrewStore.press(context, answer, rev ?: known?.rev, heard ?: known?.test)
        // ⚠️ on the disk before anything else: this start of the app may be over at any moment
        CrewStore.say(context, "answer:$id", press)
        val alarm = CrewStore.alarm(context, id)?.copy(answer = answer, refused = false, unsent = false, real = !press.optBoolean("test", true))
        alarm?.let { CrewStore.keep(context, it) }
        val rings = CrewStore.ringing(context)?.takeIf { it.id == id }
        if (rings != null) quiet(context, rings.token) else alarm?.let { show(context, it) }
        CrewScreen.renew()
        CrewPhone.answered(id, answer, false)
        return press.getString("at")
    }

    /** What the station holds now: [answer], or it [refused] it for good and the alarm is open again. Both are shown. */
    @Synchronized fun settled(context: Context, id: String, answer: String, refused: Boolean) {
        val before = CrewStore.alarm(context, id) ?: return
        val alarm = before.copy(answer = answer, refused = refused, unsent = false)
        if (alarm != before) CrewStore.keep(context, alarm)
        // a notice that somebody swiped away comes back only with news
        val shown = context.getSystemService(NotificationManager::class.java).activeNotifications.any { it.tag == id && it.id == OPEN_ID }
        if (CrewStore.ringing(context)?.id != id && (shown || alarm != before)) show(context, alarm)
        CrewScreen.renew()
    }

    /** Nobody tries any more to send the answer: it goes on to look unsent. */
    @Synchronized fun givenUp(context: Context, id: String) { CrewStore.alarm(context, id)?.let { CrewStore.keep(context, it.copy(unsent = true)) } }

    /** Alarms, notices and what they left. Whether it is gone. */
    fun clear(context: Context): Boolean {
        val shown = NotificationManagerCompat.from(context)
        // Android lists a notice of this moment only later: `hide` would miss it
        end(context, null, false)
        hide(context)
        if (Build.VERSION.SDK_INT >= 26) shown.notificationChannels.filter { it.id.startsWith("crew-") }.forEach { drop(context, it.id) }
        return true
    }

    /** Every notice of an alarm or a message goes. */
    private fun hide(context: Context) = context.getSystemService(NotificationManager::class.java)
        .run { activeNotifications.filter { it.tag != null && it.id in listOf(OPEN_ID, MESSAGE_ID) }.forEach { cancel(it.tag, it.id) } }

    // --- notices

    /** ⚠️ It stands on the locked screen: what and where, never the further text of the alarm. */
    private fun note(context: Context, channel: String, alarm: CrewAlarm) = NotificationCompat.Builder(context, channel)
        .setSmallIcon(R.drawable.ic_stat_alarm).setColor(ContextCompat.getColor(context, R.color.alarm))
        .setContentTitle(alarm.title).setContentText(alarm.address)
        .setWhen(alarm.receivedAt).setShowWhen(true).setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
        // one notice each: folded together, their answers are taps away
        .setGroup("crew-${alarm.id}").setContentIntent(open(context, alarm.id))
    /** None for one that is over, and for the general alarm: the phone does not know which one it is. A test asks for nothing but «Gehört».
     *  [short]: there is a third button. */
    private fun NotificationCompat.Builder.answers(context: Context, alarm: CrewAlarm, short: Boolean = false) = apply {
        if (alarm.id.isEmpty() || alarm.ended) return@apply
        if (alarm.test) { addAction(0, context.getString(R.string.crew_heard), act(context, HEARD, alarm)); return@apply }
        addAction(0, context.getString(if (short) R.string.crew_coming_short else R.string.crew_coming), act(context, CrewStore.COMING, alarm))
        addAction(0, context.getString(if (short) R.string.crew_not_coming_short else R.string.crew_not_coming), act(context, CrewStore.NOT_COMING, alarm))
    }

    fun ringNote(context: Context, ring: CrewRinging, again: Boolean = false): Notification {
        channels(context)
        val alarm = shown(context, ring)
        val screen = PendingIntent.getActivity(context, 0, Intent(context, CrewScreen::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION), FIXED)
        return note(context, if (ring.loud) ringChannel(context) else SCREEN, alarm).answers(context, alarm, short = true)
            // «Gehört» ends the ring of a test as well
            .apply { if (!alarm.test) addAction(0, context.getString(R.string.crew_quiet), quietIntent(context, ring)) }
            .setSubText(if (alarm.test) context.getString(R.string.crew_test_text) else null)
            .setCategory(NotificationCompat.CATEGORY_ALARM).setPriority(NotificationCompat.PRIORITY_MAX)
            .setFullScreenIntent(screen, true).setOngoing(true).setOnlyAlertOnce(again)
            // Android ends the notice that rings alone, also when it holds the timer back; it leaves a service's notice alone
            .setTimeoutAfter((ring.over - SystemClock.elapsedRealtime()).coerceAtLeast(1))
            .apply { if (ring.loud) setSound(soundUri(context), AudioManager.STREAM_ALARM).setVibrate(BUZZ) }
            // Android 12 holds a service's notice back for 10 s
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .build().apply { if (ring.loud) flags = flags or Notification.FLAG_INSISTENT }
    }

    /** For the moment in which the service puts the volume back: silent, and the screen stays as it is. */
    fun volumeNote(context: Context): Notification {
        channels(context)
        return NotificationCompat.Builder(context, NOTICES).setSmallIcon(R.drawable.ic_stat_alarm).setColor(ContextCompat.getColor(context, R.color.alarm))
            .setContentTitle(context.getString(R.string.crew_volume_back)).setSilent(true).build()
    }

    /** The member's answer in words; [waits]: the station does not have it yet. */
    fun said(alarm: CrewAlarm, waits: Boolean) = when (alarm.answer) {
        CrewStore.COMING -> if (waits) R.string.crew_you_come_unsent else R.string.crew_you_come
        CrewStore.NOT_COMING -> if (waits) R.string.crew_you_do_not_unsent else R.string.crew_you_do_not
        else -> R.string.crew_open
    }

    /** The alarm without its ring, silent. */
    @SuppressLint("MissingPermission") private fun show(context: Context, alarm: CrewAlarm) {
        if (!CrewChecks.mayShow(context) || CrewStore.muted(context)) return
        if (alarm.test && alarm.given != null) return NotificationManagerCompat.from(context).cancel(alarm.id, OPEN_ID)
        channels(context)
        val note = note(context, NOTICES, alarm).setAutoCancel(true).setSilent(true).setCategory(NotificationCompat.CATEGORY_EVENT)
        val waits = alarm.given != null && !alarm.test && !alarm.ended && CrewStore.waits(context, alarm.id)
        if (waits) note.setColor(ContextCompat.getColor(context, R.color.crew_waits))
        note.answers(context, alarm).setSubText(context.getString(if (alarm.test) R.string.crew_test_text else if (alarm.ended) R.string.crew_ended else if (alarm.refused) R.string.crew_refused else said(alarm, waits))
            .takeIf { alarm.id.isNotEmpty() })
        NotificationManagerCompat.from(context).notify(alarm.id, OPEN_ID, note.build())
    }

    @SuppressLint("MissingPermission") private fun message(context: Context, push: CrewPush) {
        if (!CrewChecks.mayShow(context)) return
        channels(context)
        val text = push.content?.optString("text").orEmpty()
        NotificationManagerCompat.from(context).notify(push.id, MESSAGE_ID, NotificationCompat.Builder(context, NOTICES)
            .setSmallIcon(R.drawable.ic_stat_alarm).setColor(ContextCompat.getColor(context, R.color.alarm))
            .setContentTitle(push.content?.optString("title").orEmpty().ifBlank { context.getString(R.string.crew_message) })
            .setContentText(text).setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setCategory(NotificationCompat.CATEGORY_MESSAGE).setContentIntent(tap(context, openIntent(context, if (push.content?.optString("page") == EVENTS) EVENTS else MESSAGES, PAGE))).setAutoCancel(true).build())
    }

    /** The data makes one intent per alarm. */
    private fun open(context: Context, id: String) = tap(context, openIntent(context, id))
    private fun tap(context: Context, intent: Intent) = PendingIntent.getActivity(context, 0, intent, FIXED)
    /** [what] is part of the data: a station's id for an alarm can be the name of a page. */
    fun openIntent(context: Context, id: String, what: String = OPEN): Intent {
        val app = Intent(context, MainActivity::class.java).setAction(Intent.ACTION_VIEW).setData(Uri.fromParts("crew", id, what)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        // the general alarm: the app opens and says itself what is there
        return if (id.isEmpty()) app else OwnTap.sign(context, app.putExtra(what, id))
    }
    /** ⚠️ The sign-in is part of the address: extras do not tell two of these apart, and an old button would answer for the next member. */
    private fun act(context: Context, what: String, alarm: CrewAlarm) = PendingIntent.getBroadcast(context, 0, Intent(context, CrewReceiver::class.java)
        .setAction(what).setData(Uri.fromParts("crew", alarm.id, CrewStore.device(context))).putExtra(REV, alarm.rev), FIXED)
    private fun quietIntent(context: Context, ring: CrewRinging) = PendingIntent.getBroadcast(context, 0,
        Intent(context, CrewReceiver::class.java).setAction(QUIET).setData(Uri.fromParts("ring", ring.token, null)).putExtra(TOKEN, ring.token), FIXED)
    private fun timerIntent(context: Context, ring: CrewRinging, n: Int) = PendingIntent.getBroadcast(context, 0,
        Intent(context, CrewReceiver::class.java).setAction(TIMER).setData(Uri.fromParts("ring", ring.token, "$n")).putExtra(TOKEN, ring.token), FIXED)
    /** the button: it ends the ring at once */
    const val QUIET = "quiet"
    const val TIMER = "timer"
    /** 0: the end, 1 and 2: the rounds after the first one */
    private val TIMERS = 0..2
    /** the button of a test */
    const val HEARD = "heard"
    const val REV = "rev"

    // --- channels

    /** Android never changes the sound of a channel. So each sound has its own, and only the chosen one exists. */
    fun ringChannel(context: Context) = RINGS + CrewStore.sound(context)
    private fun soundUri(context: Context) = Uri.parse("android.resource://${context.packageName}/raw/crew_${CrewStore.sound(context)}")

    /** Refused while the ring still uses it; the next `channels` does it then. */
    private fun drop(context: Context, id: String) = runCatching { NotificationManagerCompat.from(context).deleteNotificationChannel(id) }

    fun channels(context: Context) {
        if (Build.VERSION.SDK_INT < 26) return
        val manager = context.getSystemService(NotificationManager::class.java)
        val ring = ringChannel(context)
        manager.notificationChannels.filter { it.id.startsWith(RINGS) && it.id != ring }.forEach { drop(context, it.id) }
        manager.createNotificationChannel(NotificationChannel(ring, context.getString(R.string.crew_channel), NotificationManager.IMPORTANCE_HIGH).apply {
            description = context.getString(R.string.crew_channel_text)
            setSound(soundUri(context), CrewSounds.LOUD)
            enableVibration(true)
            vibrationPattern = BUZZ
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            // counts only once the member allowed the app to pass «Bitte nicht stören»
            setBypassDnd(true)
        })
        manager.createNotificationChannel(NotificationChannel(SCREEN, context.getString(R.string.crew_channel_screen), NotificationManager.IMPORTANCE_HIGH).apply {
            setSound(null, null)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            setBypassDnd(true)
        })
        noticeChannel(context)
    }
    private fun noticeChannel(context: Context) {
        if (Build.VERSION.SDK_INT < 26) return
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel(NOTICES, context.getString(R.string.crew_notices), NotificationManager.IMPORTANCE_DEFAULT).apply {
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
        })
    }
}

/** The buttons of the notices, the end of a ring, and a phone that restarted. */
class CrewReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (!CrewStore.active(context)) return
        when (intent.action) {
            CrewStore.COMING, CrewStore.NOT_COMING, CrewAlarms.HEARD -> {
                val heard = intent.action == CrewAlarms.HEARD
                CrewAlarms.answer(context, intent.data?.schemeSpecificPart ?: return, if (heard) CrewStore.COMING else intent.action!!, intent.data?.fragment.orEmpty(), heard,
                    intent.getLongExtra(CrewAlarms.REV, -1).takeIf { it >= 0 }) ?: return
                // Android lets the app live until this is done
                val hold = goAsync()
                CrewSync.now(context) { hold?.finish() }
            }
            CrewAlarms.QUIET -> intent.getStringExtra(CrewAlarms.TOKEN)?.let { CrewAlarms.quiet(context, it) }
            CrewAlarms.TIMER -> intent.getStringExtra(CrewAlarms.TOKEN)?.let { CrewAlarms.tick(context, it) }
            Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED -> {
                // A ring ended with the old app or before the restart. The first unlock comes here too, and may find one that goes on.
                if (intent.action != Intent.ACTION_BOOT_COMPLETED || CrewStore.ringing(context) == null) CrewAlarms.quiet(context)
                // an update before the first unlock: the rest comes with the unlock
                if (!CrewStore.unlocked(context)) return
                CrewAreas.arm(context)
                CrewSync.daily(context)
                val hold = goAsync()
                CrewSync.register(context) { hold?.finish() }
            }
        }
    }
}

/**
 * Lives as long as the ring: keeps the phone awake, plays the sound and vibrates, up to three times a minute with a pause between. ⚠️ Its type is
 * «systemExempted», which Android gives to an app with exact alarms: the «shortService» type stays silent from
 * Android 17 on, without an error.
 */
class CrewRing : Service() {
    private val main = Handler(Looper.getMainLooper())
    private val audio by lazy { getSystemService(AudioManager::class.java) }
    private var ring: CrewRinging? = null
    private var start = 0
    private var own: MediaPlayer? = null
    private var awake: PowerManager.WakeLock? = null
    /** when it last began to sound: at its start, and after each pause */
    private var since = 0L
    private var heard = false
    /** so long it tries to raise the volume: Android can see the service a moment late. 0 = done */
    private var raiseUntil = 0L
    /** its own sound does not work: the notice has it */
    private var handed = false

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.hasExtra(VOLUME) == true && ring == null) {
            runCatching { foreground(CrewAlarms.volumeNote(this)) }
            back(startId, SystemClock.elapsedRealtime() + RAISE_MS)
            return START_NOT_STICKY
        }
        val now = CrewStore.ringing(this)
        // Android ends an app whose service shows no notice at all, also when that ring is over by now
        val shows = runCatching { foreground(CrewAlarms.ringNote(this, now ?: CrewRinging("", "", 0, null, System.currentTimeMillis(), 0, 0))) }.isSuccess
        if (now == null || now.token != intent?.getStringExtra(CrewAlarms.TOKEN)) {
            // a newer start keeps the service
            stopSelf(startId)
            return START_NOT_STICKY
        }
        // the notice rings alone, and Android does not let the app live
        if (!shows) {
            CrewAlarms.aloud(this, now)
            stopSelf(startId)
            return START_NOT_STICKY
        }
        current = this
        hush()
        ring = now
        start = startId
        since = SystemClock.elapsedRealtime()
        raiseUntil = since + RAISE_MS
        heard = false
        // Android ended the app after the notice had taken over
        handed = now.loud
        if (awake == null) awake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "alarm:ring").apply { setReferenceCounted(false) }
        awake?.acquire((now.until - since).coerceAtLeast(1))
        main.removeCallbacksAndMessages(null)
        look()
        return START_NOT_STICKY
    }

    /** Puts the volume back and ends. A ring that starts meanwhile takes the service over. ⚠️ It comes a while after the ring. */
    private fun back(startId: Int, until: Long) {
        if (synchronized(CrewAlarms) { putBackLater(this) } || SystemClock.elapsedRealtime() >= until) stopSelf(startId)
        else main.postDelayed({ back(startId, until) }, STEP_MS)
    }

    private fun foreground(note: Notification) = ServiceCompat.startForeground(this, RING_ID, note,
        if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SYSTEM_EXEMPTED else 0)

    /** Its sound plays, all the time: a phone call or another setting can end it, and it comes back. */
    private fun look() {
        val ring = ring ?: return
        // it ended while this service was starting
        if (CrewStore.ring(this)?.token != ring.token) return over(ring.token)
        val time = SystemClock.elapsedRealtime()
        if (time >= ring.over) return CrewAlarms.quiet(this, ring.token)
        if (time <= raiseUntil && raise(this, ring.token)) raiseUntil = 0
        // a notice that makes the sound itself goes on without a pause
        if (!ring.sounds(time) && !handed) {
            since = time
            hush()
            still()
            main.postDelayed(::look, STEP_MS)
            return
        }
        // not into somebody's ear during a phone call: the phone vibrates then
        val call = audio.mode == AudioManager.MODE_IN_CALL || audio.mode == AudioManager.MODE_IN_COMMUNICATION
        // «Bitte nicht stören» without alarms: only the notice's channel may pass
        val mute = audio.isStreamMute(AudioManager.STREAM_ALARM)
        if (call || mute || handed) hush()
        else if (own == null) own = runCatching { CrewSounds.player(this, CrewStore.sound(this))?.apply { isLooping = true; start() } }.getOrNull()
        buzz()
        val plays = runCatching { own?.isPlaying }.getOrNull() == true
        if (plays && !heard && CrewChecks.audible(this)) { heard = true; CrewAlarms.sounded(this, ring) }
        if (!plays && !call && !handed && time - since >= HEAR_MS) hand(ring)
        main.postDelayed(::look, STEP_MS)
    }
    private fun hand(ring: CrewRinging) { handed = true; hush(); CrewAlarms.aloud(this, ring) }
    private fun hush() { own?.release(); own = null }

    private var buzzes = false
    private fun buzz() {
        if (buzzes) return
        buzzes = true
        @Suppress("DEPRECATION") val motor = getSystemService(Context.VIBRATOR_SERVICE) as Vibrator
        @Suppress("DEPRECATION") if (Build.VERSION.SDK_INT >= 26) motor.vibrate(VibrationEffect.createWaveform(BUZZ, 0), CrewSounds.LOUD) else motor.vibrate(BUZZ, 0, CrewSounds.LOUD)
    }

    private fun still() {
        if (!buzzes) return
        buzzes = false
        @Suppress("DEPRECATION") (getSystemService(Context.VIBRATOR_SERVICE) as Vibrator).cancel()
    }

    /** Ends when its own ring did; the next one has its own start. */
    private fun over(token: String) {
        if (ring?.token != token) return
        ring = null
        main.removeCallbacksAndMessages(null)
        hush()
        stopSelf(start)
    }

    override fun onDestroy() {
        ring = null
        main.removeCallbacksAndMessages(null)
        hush()
        still()
        awake?.release()
        if (current === this) current = null
    }
    override fun onBind(intent: Intent?) = null

    companion object {
        private const val RING_ID = 81
        private const val HEAR_MS = 1_000L
        private const val STEP_MS = 250L
        private const val RAISE_MS = 2_000L
        /** extra of a start for the volume alone */
        private const val VOLUME = "crew.phone.crew.volume"
        private val BUZZ = longArrayOf(0, 800, 400)
        @Volatile private var current: CrewRing? = null

        /** From Android 14 on the type needs «Wecker und Erinnerungen». */
        fun may(context: Context) = Build.VERSION.SDK_INT < 34 || CrewChecks.mayRing(context)
        /** The service runs, with this ring. */
        fun has(token: String) = current?.ring?.token == token
        fun end(token: String) { current?.run { if (Looper.myLooper() == main.looper) over(token) else main.post { over(token) } } }

        /**
         * A clock that somebody turned down must not turn down the fire alarm. Afterwards it is as before. Whether nothing is left to do:
         * it is loud, or this ring ended meanwhile on another thread.
         * ⚠️ From Android 17 on a volume changes only while the page is on the screen or this service runs; any other try ends
         * without an error.
         */
        fun raise(context: Context, token: String): Boolean = synchronized(CrewAlarms) {
            if (CrewStore.ring(context)?.token != token) return true
            val audio = context.getSystemService(AudioManager::class.java)
            val now = audio.getStreamVolume(AudioManager.STREAM_ALARM)
            if (now >= loud(audio)) return true
            // on the disk first: Android may end the app at any moment
            CrewStore.volume(context, now)
            set(audio, loud(audio))
            return (audio.getStreamVolume(AudioManager.STREAM_ALARM) > now).also { if (!it) CrewStore.volume(context, null) }
        }
        /** The volume from before the ring. Android ended the app that raised it: then the service comes for this alone. */
        fun volumeBack(context: Context) {
            if (!putBack(context) && may(context)) runCatching { ContextCompat.startForegroundService(context, Intent(context, CrewRing::class.java).putExtra(VOLUME, true)) }
        }
        /** The page is on the screen: what no service could put back. A volume that the member chose since stays. */
        fun volumeLater(context: Context) {
            synchronized(CrewAlarms) {
                if (CrewStore.ringing(context) == null) putBackLater(context)
            }
        }
        /** As [putBack], some time after the ring: a volume that the member chose since stays. */
        private fun putBackLater(context: Context): Boolean {
            val audio = context.getSystemService(AudioManager::class.java)
            if (audio.getStreamVolume(AudioManager.STREAM_ALARM) == loud(audio)) return putBack(context)
            CrewStore.volume(context, null)
            return true
        }
        /** Whether nothing is left to put back. */
        private fun putBack(context: Context): Boolean {
            val before = CrewStore.volume(context) ?: return true
            val audio = context.getSystemService(AudioManager::class.java)
            set(audio, before)
            return (audio.getStreamVolume(AudioManager.STREAM_ALARM) == before).also { if (it) CrewStore.volume(context, null) }
        }
        private fun loud(audio: AudioManager) = audio.getStreamMaxVolume(AudioManager.STREAM_ALARM) * 7 / 10
        private fun set(audio: AudioManager, volume: Int) { runCatching { audio.setStreamVolume(AudioManager.STREAM_ALARM, volume, 0) } }
    }
}
