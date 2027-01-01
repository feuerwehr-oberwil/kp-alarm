// The page's way to the alarm on this phone (web/src/lib/native/crewPhone.ts has the interface and what each
// call means). The work is in CrewAlarms (rings), CrewSync (the station) and CrewAreas («Im Dorf»); all of
// them run without the page. A phone without a signed-in member holds no key, and then nothing of it runs and no
// permission is asked.
package crew.phone

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.media.AudioManager
import android.media.MediaPlayer
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.CalendarContract
import android.provider.Settings
import androidx.activity.result.ActivityResult
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.IntentCompat
import androidx.core.content.PackageManagerCompat
import androidx.core.content.UnusedAppRestrictionsConstants
import androidx.core.location.LocationManagerCompat
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.PermissionState
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.ActivityCallback
import com.getcapacitor.annotation.CapacitorPlugin
import com.getcapacitor.annotation.Permission
import com.getcapacitor.annotation.PermissionCallback
import org.json.JSONObject

/** ⚠️ Each is only true when it holds now: a phone that would stay silent must say so. */
object CrewChecks {
    fun mayShow(context: Context) = NotificationManagerCompat.from(context).areNotificationsEnabled()
    /** «Wecker und Erinnerungen» */
    fun mayRing(context: Context) = Build.VERSION.SDK_INT < 31 || context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()
    /** The alarm may be shown, also over the lock screen. */
    fun notifications(context: Context) = mayShow(context) && off(context) == null && overLock(context)
    /** The channel of the alarm that the member switched off, null = none. */
    fun off(context: Context) = CrewAlarms.channels(context).let {
        listOf(CrewAlarms.ringChannel(context), CrewAlarms.SCREEN).firstOrNull { NotificationManagerCompat.from(context).getNotificationChannelCompat(it)?.importance == NotificationManagerCompat.IMPORTANCE_NONE }
    }
    fun overLock(context: Context) = fullScreen(context) && Xiaomi.overLock(context)
    fun fullScreen(context: Context) = Build.VERSION.SDK_INT < 34 || context.getSystemService(NotificationManager::class.java).canUseFullScreenIntent()

    /** It would be heard on silent and in «Bitte nicht stören». */
    fun loud(context: Context) = channelLoud(context) && mayRing(context) && passes(context) && !silenced(context)
    fun channelLoud(context: Context) = channel(context)?.let { it.importance >= NotificationManagerCompat.IMPORTANCE_HIGH && it.sound != null } != false
    /** «Bitte nicht stören» lets it through, whatever the member sets there later. */
    fun passes(context: Context) = context.getSystemService(NotificationManager::class.java).isNotificationPolicyAccessGranted
    /** «Lautlos» in the sense of total silence: nothing passes that. */
    fun silenced(context: Context) = context.getSystemService(NotificationManager::class.java).currentInterruptionFilter == NotificationManager.INTERRUPTION_FILTER_NONE

    /** Android does not hold the app back. */
    fun battery(context: Context) = context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName)

    /** The alarm volume is on. While it is off nobody knows that a tone was heard, also where «Bitte nicht stören» lets the notice through. */
    fun audible(context: Context) = context.getSystemService(AudioManager::class.java).run { !isStreamMute(AudioManager.STREAM_ALARM) && getStreamVolume(AudioManager.STREAM_ALARM) > 0 }

    /** The notice makes itself heard now, as far as Android says. */
    fun noticeLoud(context: Context) = audible(context) && mayShow(context) && off(context) == null && channelLoud(context) && !silenced(context) &&
        (passes(context) || context.getSystemService(NotificationManager::class.java).currentInterruptionFilter == NotificationManager.INTERRUPTION_FILTER_ALL)

    /** The areas are watched with the app closed. */
    fun location(context: Context) = place(context) && background(context) && locationOn(context) && CrewStore.fenced(context)
    fun place(context: Context) = granted(context, Manifest.permission.ACCESS_FINE_LOCATION)
    fun background(context: Context) = Build.VERSION.SDK_INT < 29 || granted(context, Manifest.permission.ACCESS_BACKGROUND_LOCATION)
    fun locationOn(context: Context) = LocationManagerCompat.isLocationEnabled(context.getSystemService(LocationManager::class.java))

    /** Android does not put the app to sleep and take its permissions after months without a look at it. Null = not known. */
    fun unused(context: Context): Boolean? {
        fun read(status: Int) = when (status) {
            UnusedAppRestrictionsConstants.ERROR -> null
            UnusedAppRestrictionsConstants.DISABLED, UnusedAppRestrictionsConstants.FEATURE_NOT_AVAILABLE -> true
            else -> false
        }
        val asked = PackageManagerCompat.getUnusedAppRestrictionsStatus(context)
        if (asked.isDone) return runCatching { read(asked.get()) }.getOrNull()
        // before Android 11 the Play Store has the switch, and answers later
        asked.addListener({
            val now = runCatching { read(asked.get()) }.getOrNull()
            if (CrewStore.active(context) && CrewStore.unused(context) != now) { CrewStore.unused(context, now); CrewPhone.tell("state") }
        }, ContextCompat.getMainExecutor(context))
        return CrewStore.unused(context)
    }

    fun all(context: Context): JSONObject = JSONObject().put("notifications", notifications(context)).put("loud", loud(context))
        .put("battery", battery(context)).put("location", location(context))
        // absent while it is not known
        .apply { unused(context)?.let { put("unused", it) } }

    private fun granted(context: Context, permission: String) = ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED
    /** Null where Android has no channels. */
    private fun channel(context: Context) = CrewAlarms.channels(context).let { NotificationManagerCompat.from(context).getNotificationChannelCompat(CrewAlarms.ringChannel(context)) }
}

@CapacitorPlugin(name = "CrewPhone", permissions = [
    Permission(alias = "notifications", strings = [Manifest.permission.POST_NOTIFICATIONS]),
    Permission(alias = "place", strings = [Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION]),
    Permission(alias = "background", strings = [Manifest.permission.ACCESS_BACKGROUND_LOCATION]),
])
class CrewPhone : Plugin() {
    private var trial: MediaPlayer? = null
    /** the page is on the screen: no sound is tried out behind it */
    private var open = false

    override fun load() { page = this }
    override fun handleOnDestroy() { hush(); if (page === this) page = null }
    override fun handleOnStart() {
        synchronized(this) { open = true }
        // awake and in the app, where the alarm stands
        CrewAlarms.opened(context)
        CrewRing.volumeLater(context)
    }
    override fun handleOnStop() { synchronized(this) { open = false; hush() } }

    @PluginMethod fun state(call: PluginCall) {
        // a permission that was given or taken in the settings: the station's list shows whether this phone rings
        if (CrewStore.active(context) && CrewStore.confirmed(context) != null && CrewSync.outdated(context)) {
            CrewSync.register(context)
            CrewAreas.arm(context)
        }
        answerState(call)
    }
    private fun answerState(call: PluginCall) = call.resolve(JSObject()
        .put("deviceId", CrewStore.device(context)).put("registered", CrewSync.registered(context))
        // without a member no channel is made, so nothing is looked at
        .put("checks", if (CrewStore.active(context)) CrewChecks.all(context) else JSONObject().put("notifications", false).put("loud", false).put("battery", false).put("location", false))
        .put("xiaomi", Xiaomi.here).put("samsung", Maker.samsung).put("sound", CrewStore.sound(context)).put("muted", CrewStore.muted(context)).put("mutedUntil", CrewStore.mutedUntil(context) ?: JSONObject.NULL).put("build", BuildConfig.VERSION_CODE)
        .put("area", JSObject().put("on", CrewStore.areas(context) != null).put("inside", CrewStore.inside(context) ?: JSONObject.NULL).put("version", CrewStore.areaVersion(context) ?: JSONObject.NULL))
        .put("waiting", CrewStore.words(context).count { it.key.startsWith("answer:") }))

    /** After the sign-in and at each start. The first call makes the key: from then on the phone rings. */
    @PluginMethod fun register(call: PluginCall) {
        if (StationAddress.chosen(context) == null) return call.reject("No station")
        // without a session there is no member
        if (!CrewSync.signIn(context)) return call.reject("Not signed in")
        CrewAlarms.channels(context)
        CrewAreas.arm(context)
        CrewSync.daily(context)
        CrewSync.register(context) { call.resolve() }
    }

    /** One step per call: the first thing that is missing. The page asks again while its check is still false. */
    @PluginMethod fun ask(call: PluginCall) {
        when (call.getString("what")) {
            "notifications" -> when {
                !CrewChecks.mayShow(context) -> dialog(call, "notifications", if (Build.VERSION.SDK_INT >= 33) "notifications" else null)
                CrewChecks.off(context) != null -> channel(call, CrewChecks.off(context)!!)
                !CrewChecks.fullScreen(context) -> page(call, "android.settings.MANAGE_APP_USE_FULL_SCREEN_INTENT")
                !Xiaomi.overLock(context) -> open(call, listOf(Xiaomi.permissions(context), details()))
                else -> answerState(call)
            }
            "loud" -> when {
                !CrewChecks.channelLoud(context) -> channel(call, CrewAlarms.ringChannel(context))
                !CrewChecks.mayRing(context) -> page(call, Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM)
                // only newer phones open the app's own line; the others show the list
                !CrewChecks.passes(context) -> page(call, "android.settings.NOTIFICATION_POLICY_ACCESS_DETAIL_SETTINGS", Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS)
                CrewChecks.silenced(context) -> page(call, null, "android.settings.ZEN_MODE_SETTINGS")
                else -> answerState(call)
            }
            "battery" -> if (CrewChecks.battery(context)) answerState(call) else page(call, "android.settings.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS", Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
            "unused" -> if (CrewChecks.unused(context) == true) answerState(call) else open(call,
                listOfNotNull(runCatching { IntentCompat.createManageUnusedAppRestrictionsIntent(context, context.packageName) }.getOrNull(), details()))
            "location" -> when {
                !CrewChecks.place(context) -> dialog(call, "location", "place")
                // Android asks for this one only on its own, after the first
                !CrewChecks.background(context) -> dialog(call, "background", "background")
                !CrewChecks.locationOn(context) -> page(call, null, Settings.ACTION_LOCATION_SOURCE_SETTINGS)
                else -> answerState(call)
            }
            "maker" -> open(call, Maker.lists() + details())
            else -> call.reject("what is missing")
        }
    }
    /** ⚠️ Capacitor gives every plugin this door, past the page's words about the place. */
    @PluginMethod override fun requestPermissions(call: PluginCall) = call.reject("Use ask")
    /** Android's question, once; after a refusal the app's page in the settings. */
    private fun dialog(call: PluginCall, what: String, alias: String?) {
        val asked = CrewStore.asked(context, what)
        if (alias != null && getPermissionState(alias) != PermissionState.GRANTED && !(asked && getPermissionState(alias) == PermissionState.DENIED)) requestPermissionForAlias(alias, call, "answered")
        else page(call, Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
    }
    @PermissionCallback private fun answered(call: PluginCall) = settled(call)

    private fun channel(call: PluginCall, id: String) = open(call, listOf(Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
        .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName).putExtra(Settings.EXTRA_CHANNEL_ID, id)))
    /** The app's own line of a settings page, or the page [list] where that is missing. */
    @SuppressLint("BatteryLife") private fun page(call: PluginCall, own: String?, list: String? = null) = open(call,
        listOfNotNull(own?.let { Intent(it, Uri.parse("package:${context.packageName}")) }, list?.let(::Intent), details()))
    private fun details() = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${context.packageName}"))
    private fun open(call: PluginCall, pages: List<Intent>) {
        for (page in pages) if (runCatching { startActivityForResult(call, page, "returned") }.isSuccess) return
        answerState(call)
    }
    @ActivityCallback private fun returned(call: PluginCall?, @Suppress("UNUSED_PARAMETER") result: ActivityResult) {
        call ?: return
        // Xiaomi writes its battery choice only after its page has closed
        if (Xiaomi.here && call.getString("what") == "battery" && !CrewChecks.battery(context)) Handler(Looper.getMainLooper()).postDelayed({ settled(call) }, 1_000)
        else settled(call)
    }

    private fun settled(call: PluginCall) {
        CrewAreas.arm(context)
        if (CrewStore.active(context) && CrewSync.outdated(context)) CrewSync.register(context)
        answerState(call)
    }

    @PluginMethod fun alarms(call: PluginCall) = call.resolve(JSObject().put("alarms", JSArray(CrewStore.alarms(context).map {
        JSObject().put("id", it.id).put("rev", it.rev).put("kind", it.kind).put("title", it.title).put("address", it.address).put("text", it.text)
            .put("group", it.group).put("lat", it.lat ?: JSONObject.NULL).put("lng", it.lng ?: JSONObject.NULL)
            .put("received_at", CrewStore.iso(it.receivedAt)).put("rang", it.rang).put("answer", it.answer).put("answer_test", if (it.real) false else null).put("refused", it.refused)
    })))

    /** The page shows this alarm. */
    @PluginMethod fun opened(call: PluginCall) {
        CrewAlarms.looked(context, call.getString("alarmId") ?: return call.reject("No alarm"))
        call.resolve()
    }

    @PluginMethod fun answer(call: PluginCall) {
        val id = call.getString("alarmId")
        val answer = call.getString("answer")
        if (id.isNullOrEmpty() || answer != CrewStore.COMING && answer != CrewStore.NOT_COMING) return call.reject("Not an answer")
        // the phone's own moment: only that is by the station's time and after the press before
        val at = CrewAlarms.answer(context, id, answer!!, heard = call.getBoolean("test"), rev = call.data.optLong("rev", -1).takeIf { it >= 0 }) ?: return call.reject("No member")
        CrewSync.now(context) {
            val outcome = CrewSync.outcome(id, at)
            call.resolve(JSObject().put("sent", outcome == CrewSync.Said.SENT).put("refused", outcome == CrewSync.Said.REFUSED))
        }
    }

    @PluginMethod fun sounds(call: PluginCall) = call.resolve(JSObject().put("sounds", JSArray(CrewSounds.names.map { (id, name) -> JSObject().put("id", id).put("name", context.getString(name)) })))
    @PluginMethod fun playSound(call: PluginCall) {
        val id = call.getString("id").takeIf { it in CrewSounds.files } ?: return call.reject("No such sound")
        synchronized(this) {
            hush()
            if (open) trial = CrewSounds.player(context, id)?.apply { setOnCompletionListener { hush() }; start() }
        }
        call.resolve()
    }
    @PluginMethod fun stopSound(call: PluginCall) { hush(); call.resolve() }
    @PluginMethod fun chooseSound(call: PluginCall) {
        val id = call.getString("id").takeIf { it in CrewSounds.files } ?: return call.reject("No such sound")
        CrewStore.sound(context, id)
        if (CrewStore.active(context)) CrewAlarms.channels(context)
        call.resolve()
    }
    @Synchronized private fun hush() { trial?.release(); trial = null }

    /** The member's switch for the alarms and messages of this phone, off `until` then (CrewStore · mutedUntil). A sign-out forgets it. */
    @PluginMethod fun setMuted(call: PluginCall) {
        val muted = call.getBoolean("muted") ?: return call.reject("muted is missing")
        if (!CrewStore.active(context)) return call.reject("No member")
        val until = (call.data.opt("until") as? Number)?.toLong() ?: Long.MAX_VALUE
        CrewAlarms.mute(context, until.takeIf { muted })
        CrewSync.register(context)
        answerState(call)
    }

    @PluginMethod fun setAreas(call: PluginCall) {
        val shape = call.getObject("areas")
        val coordinates = shape?.optJSONArray("coordinates")?.toString()
        if (shape != null && (shape.optString("type") != "MultiPolygon" || coordinates == null || CrewArea.read(coordinates) == null)) return call.reject("Not an area")
        CrewAreas.set(context, coordinates, if (coordinates == null) null else call.getString("version"))
        call.resolve()
    }

    /** KP Front as if tapped on the home screen; without it the page in the browser. Nothing goes along. */
    @PluginMethod fun openEinsatz(call: PluginCall) {
        if (toEinsatz(activity, call.getString("url").orEmpty())) call.resolve() else call.reject("Nothing opens it")
    }

    /** The calendar's own form, filled in: no permission, and the app learns nothing back. */
    @PluginMethod fun addEvent(call: PluginCall) {
        val allDay = call.getBoolean("allDay") == true
        val start = call.getLong("start") ?: return call.reject("No event")
        val end = call.getLong("end") ?: return call.reject("No event")
        val form = Intent(Intent.ACTION_INSERT, CalendarContract.Events.CONTENT_URI)
            .putExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME, start)
            // whole days: there too midnight UTC, and the end is the day after the last one
            .putExtra(CalendarContract.EXTRA_EVENT_END_TIME, if (allDay) end + DAY else end)
            .putExtra(CalendarContract.EXTRA_EVENT_ALL_DAY, allDay)
            .putExtra(CalendarContract.Events.TITLE, call.getString("title"))
            .putExtra(CalendarContract.Events.EVENT_LOCATION, call.getString("place"))
            .putExtra(CalendarContract.Events.DESCRIPTION, call.getString("notes"))
        if (runCatching { activity.startActivity(form) }.isSuccess) call.resolve() else call.reject("No calendar")
    }

    @PluginMethod fun stop(call: PluginCall) { hush(); if (clear(context)) call.resolve() else call.reject("Not all of it is gone") }

    /** A tap on a notice, also when it started the app: kept until the page listens. */
    override fun handleOnNewIntent(intent: Intent) {
        OwnTap.take(context, intent, CrewAlarms.PAGE)?.let { notifyListeners("message", JSObject().put("page", it), true) }
        OwnTap.take(context, intent, CrewAlarms.OPEN)?.let {
            CrewAlarms.looked(context, it)
            notifyListeners("alarm", JSObject().put("id", it), true)
        }
    }

    companion object {
        /** the app for the Einsatz; the manifest names it too, or Android hides it from this app */
        const val EINSATZ = "ch.kpfront.app"
        private const val DAY = 86_400_000L
        internal fun toEinsatz(from: Activity, url: String): Boolean {
            val page = Uri.parse(url).takeIf { it.scheme == "https" }?.let { Intent(Intent.ACTION_VIEW, it) }
            // not every phone has a browser
            return listOfNotNull(from.packageManager.getLaunchIntentForPackage(EINSATZ), page).any { runCatching { from.startActivity(it) }.isSuccess }
        }

        /** the page, while the app lives */
        @SuppressLint("StaticFieldLeak") private var page: CrewPhone? = null

        /** Somebody looks at the page. */
        val looked get() = page?.open == true
        fun tell(event: String, id: String? = null) { page?.notifyListeners(event, JSObject().apply { if (id != null) put("id", id) }) }
        /** [refused]: the station does not take it, and nobody tries again. */
        fun answered(id: String, answer: String, sent: Boolean, refused: Boolean = false) { page?.notifyListeners("answer", JSObject().put("alarmId", id).put("answer", answer).put("sent", sent).put("refused", refused)) }

        /** The member is out: key, alarms, queue, areas, fences and shared files go. Whether all of it is gone. */
        fun clear(context: Context): Boolean = synchronized(CrewAlarms) {
            // not between two steps of a push that arrives now
            CrewAreas.clear(context)
            CrewAlarms.clear(context)
            WhenOnline.CREW.cancel(context)
            CrewSync.clear(context)
            context.clearCache() and CrewStore.clear(context)
        }
    }
}
