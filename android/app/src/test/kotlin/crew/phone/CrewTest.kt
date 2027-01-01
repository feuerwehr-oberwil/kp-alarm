package crew.phone

import android.app.Activity
import android.app.AlarmManager
import android.app.AppOpsManager
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.SharedPreferences
import android.media.AudioManager
import android.media.MediaPlayer
import android.net.Uri
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import android.os.UserManager
import android.provider.Settings
import android.util.Base64
import android.view.View
import android.widget.TextView
import java.io.File
import java.time.Duration
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlin.concurrent.thread
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.ShadowAlarmManager
import org.robolectric.shadows.ShadowAudioManager
import org.robolectric.shadows.ShadowBuild
import org.robolectric.shadows.ShadowMediaPlayer
import org.robolectric.util.ReflectionHelpers

/** Drops a volume without an error while the app [may] not change it. */
@Implements(AudioManager::class) class StrictAudio : ShadowAudioManager() {
    @Implementation override fun setStreamVolume(streamType: Int, index: Int, flags: Int) { if (may()) super.setStreamVolume(streamType, index, flags) }
    companion object { var may: () -> Boolean = { true } }
}

@RunWith(RobolectricTestRunner::class)
class CrewTest {
    private val context: Application = RuntimeEnvironment.getApplication()
    private val manager get() = context.getSystemService(NotificationManager::class.java)
    private val key get() = CrewStore.key(context)!!
    /** what the station was asked, and what it answers */
    private val asked = mutableListOf<Triple<String, String, String>>()
    /** the request that this thread asks: a round in the background can run beside the test's own */
    private val said = ThreadLocal<String>()
    private var reply: (String) -> CrewReply = { fine() }
    /** The station took it, whatever it was; an answer holds as it was sent. */
    private fun fine(): CrewReply = CrewReply(200, JSONObject().put("stored", 1).put("unknown", JSONArray())
        .put("my_answer", said.get().let { runCatching { JSONObject(it!!).getString("answer") }.getOrNull() }).toString(), clock())
    private fun refusal(status: Int) = CrewReply(status, """{"detail":"Nein"}""", clock())
    private fun code(code: String) = CrewReply(401, """{"detail":{"code":"$code","message":"Nein"}}""", clock())
    /** the station's own word that it never takes this */
    private fun never(status: Int) = CrewReply(status, """{"detail":{"code":"alarm_over","message":"Nein"}}""", clock())
    /** the station's clock */
    private var clock: () -> Long? = { System.currentTimeMillis() }
    private val now = System.currentTimeMillis()

    @Before fun aMember() {
        // the PC has no Android Keystore
        CrewStore.vault = object : Vault {
            override fun wrap(key: ByteArray) = Base64.encodeToString(key, Base64.NO_WRAP)
            override fun unwrap(text: String) = Base64.decode(text, Base64.NO_WRAP)
        }
        CrewSync.session = { "secret" }
        CrewSync.ask = { _, _, method, path, body -> synchronized(asked) { asked += Triple(method, path, body) }; said.set(body); reply(path) }
        PushToken.ask = { it("token") }
        CrewAreas.fence = { _, _ -> }
        Goodbye.forget = {}
        ShadowAlarmManager.setCanScheduleExactAlarms(true)
        shadowOf(manager).setNotificationPolicyAccessGranted(true)
        shadowOf(context).grantPermissions(android.Manifest.permission.POST_NOTIFICATIONS)
        StationAddress.save(context, "https://station.example", "Musterdorf")
        shadowOf(context.getSystemService(UserManager::class.java)).setUserUnlocked(true)
        assertTrue(CrewSync.signIn(context))
        ShadowMediaPlayer.setMediaInfoProvider { ShadowMediaPlayer.MediaInfo(28_000, 0) }
        ShadowMediaPlayer.setCreateListener { player, _ -> players += player }
    }
    @After fun out() { CrewPhone.clear(context) }

    /** [r] null = a server that does not know it. */
    private fun push(kind: String = "alarm", id: String = "a", rev: Long = 100, at: Long = now, title: String = "Brand mittel", key: ByteArray = this.key, r: Any? = 1, page: String? = null): Map<String, String> {
        val head = "$id|$rev|$kind|${at / 1000}${r?.let { "|$it" }.orEmpty()}"
        val nonce = ByteArray(12) { 7 }
        val seal = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce)); updateAAD(head.toByteArray()) }
        val text = seal.doFinal(JSONObject().put("title", title).put("address", "Lindenweg 14").put("page", page).toString().toByteArray())
        return mapOf("v" to "1", "id" to id, "rev" to "$rev", "k" to kind, "ts" to "${at / 1000}", "n" to b64(nonce), "c" to b64(text)) + if (r == null) emptyMap() else mapOf("r" to "$r")
    }
    private fun Triple<String, String, String>.body() = JSONObject(third)
    private fun answers(id: String) = synchronized(asked) { asked.filter { it.second == "alarms/$id/answer" } }.map { it.body() }
    private fun b64(bytes: ByteArray) = Base64.encodeToString(bytes, Base64.NO_WRAP)
    private fun receive(push: Map<String, String>, at: Long = now) = CrewAlarms.receive(context, push, at)
    /** Whether the ring service was started since the last look. */
    private fun rang(): Boolean = generateSequence { shadowOf(context).nextStartedService }.any { it.component?.className == CrewRing::class.java.name }
    private fun ringing() = CrewStore.ringing(context)?.id
    private fun alarm(id: String = "a") = CrewStore.alarm(context, id)
    /** The service of the ring of now, as Android would start it. */
    private fun play() = Robolectric.buildService(CrewRing::class.java, Intent().putExtra(CrewAlarms.TOKEN, CrewStore.ringing(context)!!.token)).create().startCommand(0, 1)
    private fun pass(ms: Long) = shadowOf(context.mainLooper).idleFor(Duration.ofMillis(ms))
    /** The page moves on 10 s after the last news. The station's answer is news too, and comes from another thread. */
    private fun turn(moved: () -> Boolean) = waitFor { pass(10_100); moved() }
    private fun receipts() = synchronized(asked) { asked.filter { it.second == "receipts" } }.flatMap { sent -> JSONArray(sent.third).let { all -> (0 until all.length()).map(all::getJSONObject) } }
    private fun press(note: Notification, title: String) = CrewReceiver().onReceive(context, shadowOf(note.actions.single { it.title == title }.actionIntent).savedIntent)
    /** Only the notice can make the sound, and it may not. */
    private fun silent() {
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        CrewAlarms.channels(context)
        shadowOf(manager).setNotificationsEnabled(false)
    }
    private fun loud() { ShadowAlarmManager.setCanScheduleExactAlarms(true); shadowOf(manager).setNotificationsEnabled(true) }
    /** What somebody can read there. */
    private fun words(view: View): String = when {
        view.visibility != View.VISIBLE -> ""
        view is android.view.ViewGroup -> (0 until view.childCount).joinToString(" ") { words(view.getChildAt(it)) }
        else -> (view as? TextView)?.text?.toString().orEmpty()
    }
    private fun notice(id: String): Notification? = shadowOf(manager).getNotification(id, 82)

    /** /push, the same files as for the iPhone. */
    private fun shared(name: String) = JSONObject(File("../../push/$name").readText())
    private fun JSONObject.map() = keys().asSequence().associateWith(::getString)

    @Test fun `the shared test vector opens, and not with another key or head`() {
        val vector = shared("push_vector.json")
        val key = Base64.decode(vector.getString("payload_key"), Base64.DEFAULT)
        val data = vector.getJSONObject("payload").map()
        val alarm = CrewAlarm("test-0001", 2, "alarm", "Brand mittel, Teststrasse 37", "Musterdorf, Teststrasse 37", "Rauch aus Dachstock – Übung", "Alarmgruppe 1", 47.5, 7.5, now)
        CrewPush.read(data, key)!!.let { assertEquals(alarm.copy(call = 1) to 1L, it.alarm(context, null, now) to it.r) }
        CrewPush.read(vector.getJSONObject("without_r").getJSONObject("payload").map(), key)!!.let { assertEquals(alarm to null, it.alarm(context, null, now) to it.r) }
        for (other in listOf(data + ("rev" to "3"), data + ("r" to "2"), data - "r")) assertNull(CrewPush.read(other, key)!!.content)
        assertNull(CrewPush.read(data, ByteArray(32))!!.content)
        assertNull("something else", CrewPush.read(mapOf("url" to "/"), key))
    }

    @Test fun `every case that both phones agree on`() {
        val cases = shared("cases.json").getJSONArray("cases").let { all -> (0 until all.length()).map(all::getJSONObject) }
        assertTrue(cases.size > 20)
        val vault = CrewStore.vault
        for (case in cases) {
            CrewPhone.clear(context)
            CrewSync.signIn(context)
            rang()
            var before = key
            val steps = case.getJSONArray("steps").let { all -> (0 until all.length()).map(all::getJSONObject) }
            steps.forEachIndexed { n, step ->
                val name = "${case.getString("name")}, step ${n + 1}"
                when (step.optString("do")) {
                    "answer" -> return@forEachIndexed assertNotNull(CrewAlarms.answer(context, "a", CrewStore.COMING))
                    "open" -> return@forEachIndexed CrewAlarms.looked(context, "a")
                    "reinstall" -> { before = key; CrewPhone.clear(context); CrewSync.signIn(context); return@forEachIndexed }
                }
                val seal = step.optString("seal")
                val sent = push(step.getString("k"), rev = step.getLong("rev"), r = step.opt("r"), title = step.optString("title"), key = when (seal) { "broken" -> ByteArray(32); "old key" -> before; else -> key })
                if (seal == "no key") CrewStore.vault = object : Vault { override fun wrap(key: ByteArray) = ""; override fun unwrap(text: String) = throw IllegalStateException() }
                receive(if (step.has("title")) sent else sent - "c" - "n")
                CrewStore.vault = vault
                assertEquals(name, step.getBoolean("rings"), rang())
                if (step.getBoolean("rings")) play().also { pass(500); CrewAlarms.quiet(context) }.destroy()
                val holds = step.optJSONArray("holds")?.let { listOf(it.getString(0), it.getString(1)) }
                assertEquals(name, holds, alarm()?.let { listOf(it.kind, it.title) })
            }
        }
    }

    @Test fun `a push that came late is shown and does not ring`() {
        fun move(kind: String, known: CrewAlarm?, at: Long?, server: Long?) = CrewPush("a", 5, kind, at, JSONObject(), 1).move(known, -1, server)
        val late = now - 11 * 60_000
        assertEquals(CrewPush.Move.SHOW, move("alarm", null, late, now))
        assertEquals("the phone does not know the time", CrewPush.Move.RING, move("alarm", null, late, null))
        assertEquals("without a time", CrewPush.Move.RING, move("alarm", null, null, now))
        assertEquals(CrewPush.Move.MESSAGE, move("message", null, late, now))
        assertEquals("the member answered on the page before it came", CrewPush.Move.SHOW, move("update", CrewAlarm("a", 4, "alarm", "x", receivedAt = now, answer = CrewStore.COMING), now, now))
    }

    @Test fun `the end of an alarm takes its ring, its buttons and its place on the page`() {
        receive(push())
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        receive(push("ended", rev = 101))
        shadowOf(context.mainLooper).idle()
        assertNull(ringing())
        assertEquals(listOf("Brand mittel", "Beendet"), listOf(Notification.EXTRA_TITLE, Notification.EXTRA_SUB_TEXT).map(notice("a")!!.extras::getString))
        assertTrue(notice("a")!!.actions.isNullOrEmpty())
        assertEquals("Beendet", line(page, R.id.crew_said))
        for (id in listOf(R.id.crew_coming, R.id.crew_not_coming)) assertEquals(View.GONE, page.findViewById<View>(id).visibility)
        assertTrue(CrewStore.open(context, now).isEmpty())
        pass(10_100)
        assertTrue(page.isFinishing)
    }

    @Test fun `a question of the station is answered with the checks, and nobody sees it`() {
        val ask = mapOf("v" to "1", "id" to "check", "rev" to "1", "k" to "check", "ts" to "${now / 1000}", "r" to "1")
        assertTrue(receive(ask))
        waitFor { asked.any { it.second.startsWith("devices/") } }
        assertEquals(0, shadowOf(manager).size())
        shadowOf(context.getSystemService(UserManager::class.java)).setUserUnlocked(false)
        assertTrue(receive(ask))
        assertFalse(rang())
    }

    @Test fun `a tapped message opens the page it is about`() {
        fun opens(push: Map<String, String>) = receive(push).let { shadowOf(shadowOf(manager).getNotification("m", 83).contentIntent).savedIntent.getStringExtra(CrewAlarms.PAGE) }
        assertEquals("messages", opens(push("message", id = "m")))
        assertEquals("events", opens(push("message", id = "m", page = "events")))
        assertEquals("messages", opens(push("message", id = "m", page = "elsewhere")))
    }

    @Test fun `an alarm whose id is the name of a page opens as an alarm`() {
        receive(push("message", id = "m", page = "events"))
        receive(push(id = "events"))
        val tap = shadowOf(CrewAlarms.ringNote(context, CrewStore.ringing(context)!!).contentIntent).savedIntent
        assertEquals("events" to null, tap.getStringExtra(CrewAlarms.OPEN) to tap.getStringExtra(CrewAlarms.PAGE))
        assertEquals("events", shadowOf(shadowOf(manager).getNotification("m", 83).contentIntent).savedIntent.getStringExtra(CrewAlarms.PAGE))
    }

    @Test fun `that it rang stays true when the end comes before the receipt has left`() {
        reply = { CrewReply(0) }
        receive(push())
        play()
        receive(push("ended"))
        assertTrue(CrewStore.words(context).single { it.key == "receipt:a:100:1" }.body.getBoolean("rang"))
    }

    @Test fun `«Gehört» for a test never goes out as an answer to the real alarm`() {
        reply = { CrewReply(0) }
        receive(push("test"))
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        receive(push(rev = 99, r = 11))
        assertNull(alarm()!!.answer)
        assertTrue(CrewStore.words(context).none { it.key == "answer:a" })
        assertNull("it does not say that it is a test", CrewAlarms.ringNote(context, CrewStore.ringing(context)!!).extras.getString(Notification.EXTRA_SUB_TEXT))
    }

    @Test fun `an answer to the real alarm outlives the push that says it is real`() {
        reply = { CrewReply(0) }
        receive(push("test"))
        // the page knows it from the station, and there is no network since
        CrewAlarms.answer(context, "a", CrewStore.NOT_COMING, heard = false, rev = 99)
        receive(push(rev = 99, r = 11))
        assertEquals("it rings all the same", "a", ringing())
        assertEquals(CrewStore.NOT_COMING, alarm()!!.answer)
        val kept = CrewStore.words(context).single { it.key == "answer:a" }.body
        assertEquals(99L to false, kept.getLong("rev") to kept.getBoolean("test"))
    }

    @Test fun `an answer to the real alarm outlives both pushes that come after it`() {
        reply = { CrewReply(0) }
        // the page knows the alarm from the station before any push is here
        CrewAlarms.answer(context, "a", CrewStore.NOT_COMING, heard = false, rev = 99)
        receive(push("test"))
        receive(push(rev = 99, r = 11))
        assertEquals("it rings all the same", "a", ringing())
        assertEquals(CrewStore.NOT_COMING, CrewStore.words(context).single { it.key == "answer:a" }.body.getString("answer"))
    }

    /** Android can end the app between two writes. */
    @Test fun `an answer and what it was given to are kept in one step`() {
        reply = { CrewReply(0) }
        receive(push("test"))
        val kept = mutableListOf<Pair<Boolean, Boolean>>()
        val look = SharedPreferences.OnSharedPreferenceChangeListener { _, _ -> kept += CrewStore.waits(context, "a") to (alarm()!!.stays) }
        prefs().registerOnSharedPreferenceChangeListener(look)
        CrewAlarms.answer(context, "a", CrewStore.NOT_COMING, heard = false, rev = 99)
        shadowOf(Looper.getMainLooper()).idle()
        prefs().unregisterOnSharedPreferenceChangeListener(look)
        assertEquals(true to true, kept.first())
    }

    @Test fun `an answer that the station refused holds back no repeat of the real alarm`() {
        reply = { CrewReply(0) }
        receive(push("test"))
        CrewAlarms.answer(context, "a", CrewStore.NOT_COMING, heard = false, rev = 99)
        CrewAlarms.settled(context, "a", CrewStore.NOT_COMING, true)
        receive(push(rev = 99, r = 11))
        assertNull(alarm()!!.answer)
    }

    @Test fun `an answer names the words it was given to`() {
        fun goesOut(count: Int): JSONObject { CrewSync.now(context); waitFor { answers("a").size == count }; return answers("a").last() }
        receive(push("test"))
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        val first = goesOut(1).also { assertEquals(100L to true, it.getLong("rev") to it.getBoolean("test")) }.getString("press")
        receive(push(rev = 201, r = 11))
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        goesOut(2).let { assertEquals(201L to false, it.getLong("rev") to it.getBoolean("test")); assertNotEquals(first, it.getString("press")) }
        // the page can be ahead of this phone
        CrewAlarms.answer(context, "a", CrewStore.NOT_COMING, rev = 305)
        assertEquals(305L, goesOut(3).getLong("rev"))
        // the newer words are there, and the notice still showed the older ones
        val old = CrewAlarms.ringNote(context, CrewStore.ringing(context) ?: CrewRinging("t", "a", 201, 11, now, now + 60_000, 0))
        val pressed = shadowOf(old.actions.single { it.title == "Komme" }.actionIntent).savedIntent
        CrewStore.keep(context, alarm()!!.copy(rev = 401))
        CrewReceiver().onReceive(context, pressed)
        assertEquals(201L, goesOut(4).getLong("rev"))
        // one that an earlier version of the app kept says nothing
        CrewStore.say(context, "answer:a", JSONObject().put("answer", "coming").put("at", CrewStore.iso(now)))
        goesOut(5).let { assertFalse(it.has("rev") || it.has("test") || it.has("press")) }
    }

    @Test fun `«Gehört» for a test with corrected words is still an answer to the test`() {
        reply = { CrewReply(0) }
        receive(push("test"))
        receive(push("update", rev = 300))
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        val kept = CrewStore.words(context).single { it.key == "answer:a" }.body
        assertEquals(300L to true, kept.getLong("rev") to kept.getBoolean("test"))
    }

    @Test fun `«Gehört» pressed when the test became real says nothing, and the ring goes on`() {
        reply = { CrewReply(0) }
        receive(push("test"))
        val old = CrewAlarms.ringNote(context, CrewStore.ringing(context)!!)
        receive(push(rev = 101, r = 11))
        press(old, "Gehört")
        assertNull(alarm()!!.answer)
        assertTrue(CrewStore.words(context).none { it.key == "answer:a" })
        assertEquals("a", ringing())
        press(CrewAlarms.ringNote(context, CrewStore.ringing(context)!!), "Komme")
        assertEquals("coming", alarm()!!.answer)
    }

    @Test fun `an answer does not wait for a Keystore that hangs`() {
        receive(push())
        val vault = CrewStore.vault
        val asked = CountDownLatch(1)
        val free = CountDownLatch(1)
        CrewStore.vault = object : Vault by vault { override fun unwrap(text: String): ByteArray { asked.countDown(); free.await(); return vault.unwrap(text) } }
        val others = listOf(thread { receive(push(id = "b")) }, thread { CrewStore.identity(context) })
        assertTrue(asked.await(5, TimeUnit.SECONDS))
        val answered = thread { CrewAlarms.answer(context, "a", CrewStore.COMING) }
        answered.join(5_000)
        val kept = CrewStore.words(context).any { it.key == "answer:a" }
        free.countDown()
        (others + answered).forEach { it.join() }
        CrewStore.vault = vault
        assertTrue(kept)
    }

    // --- an update of the app: records of the build before `r`

    private fun prefs() = context.getSharedPreferences("crew", Context.MODE_PRIVATE)
    private fun ringOfBefore(boot: Int, until: Long) = context.createDeviceProtectedStorageContext().getSharedPreferences("crew-open", Context.MODE_PRIVATE).edit()
        .putString("ring", """{"token":"t","id":"a","rev":10,"since":$now,"until":$until,"boot":$boot,"loud":false}""").commit()
    private fun alarmOfBefore() = prefs().edit().putString("alarms", """[{"id":"a","rev":10,"kind":"alarm","title":"Alt","address":"","text":"","group":"","receivedAt":$now,"rangAt":$now,"rung":10,"refused":false}]""").commit()

    @Test fun `after an update an old ring on the disk ends, and a real alarm rings as the first thing`() {
        for (updated in listOf(true, false)) for (id in listOf("a", "b")) {
            CrewPhone.clear(context)
            CrewSync.signIn(context)
            rang()
            alarmOfBefore()
            ringOfBefore(CrewStore.boot(context), android.os.SystemClock.elapsedRealtime() + 60_000)
            if (updated) {
                CrewReceiver().onReceive(context, Intent(Intent.ACTION_MY_PACKAGE_REPLACED))
                assertNull(CrewStore.ring(context))
            }
            receive(push(id = id, rev = 20, r = 2))
            assertTrue("$id, updated first: $updated", rang())
            assertEquals(id, ringing())
        }
        // a broken one is none
        context.createDeviceProtectedStorageContext().getSharedPreferences("crew-open", Context.MODE_PRIVATE).edit().putString("ring", "{}").commit()
        assertNull(CrewStore.ring(context))
    }

    @Test fun `old words go out, and one that nobody can read stops nothing`() {
        CrewStore.serverTime(context, now)
        prefs().edit().putString("words", """[{"key":"status:","body":{"available":false,"source":"location","at":"2026-12-29T10:00:00.000Z"},"since":$now},
            {"key":"answer:x","body":{},"since":$now}, {"key":"answer:y"}, 7,
            {"key":"answer:a","body":{"answer":"coming","at":"2026-12-29T10:00:00.000Z","up":1,"boot":0},"since":$now},
            {"key":"receipt:a:10","body":{"alarm_id":"a","rev":10,"device_id":"d","received_at":"2026-12-29T10:00:00.000Z","rang":true},"since":$now},
            {"key":"device:","body":{},"since":$now}]""").commit()
        assertTrue(CrewSync.round(context))
        assertEquals(setOf("alarms/a/answer", "status", "receipts", "devices/${CrewStore.device(context)}"), asked.map { it.second }.toSet() - "me")
        prefs().edit().putString("alarms", "no list").putString("words", "[").putString("pressed", "?").commit()
        receive(push())
        assertEquals("a", ringing())
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        assertTrue(CrewSync.round(context))
    }

    @Test fun `a wrong clock of the phone does not silence an alarm`() {
        // only what is set here, not a receipt that arrives meanwhile
        clock = { null }
        receive(push(), at = now + 5 * 3600_000)
        assertTrue("the station's time is not known", rang())
        CrewStore.serverTime(context, now)
        receive(push(id = "b"), at = now + 5 * 3600_000)
        assertTrue("the phone is five hours ahead", rang())
        receive(push(id = "d", at = now - 11 * 60_000))
        assertFalse(rang())
        assertNotNull("late, and it stands there", notice("d"))
        // a restart can correct the clock: what was measured before is worth nothing
        Settings.Global.putInt(context.contentResolver, Settings.Global.BOOT_COUNT, 7)
        assertNull(CrewStore.serverTime(context))
        receive(push(id = "e", at = now - 11 * 60_000))
        assertTrue("in doubt it rings", rang())
    }

    @Test fun `a push the phone cannot open rings with a general text, and changes nothing the phone knows`() {
        receive(push())
        CrewAlarms.quiet(context)
        rang()
        val before = CrewStore.alarms(context)
        val good = push("message", rev = 200)
        for (bad in listOf(push("message", rev = 200, key = ByteArray(32)), good + ("k" to "alarm"), good + ("rev" to "300"), good - "c", good - "id", good - "n", good - "k", mapOf("v" to "1", "k" to "alarm"))) {
            assertTrue(receive(bad))
            assertTrue("$bad", rang())
            assertEquals("", ringing())
            assertEquals(before, CrewStore.alarms(context))
            val note = CrewAlarms.ringNote(context, CrewStore.ringing(context)!!)
            assertEquals("Alarm – App öffnen", note.extras.getString(Notification.EXTRA_TITLE))
            assertEquals("nobody knows which alarm that is", listOf("Ton aus"), note.actions.map { it.title })
            CrewAlarms.quiet(context)
        }
        assertTrue("not the station's either", receipts().all { it.getString("alarm_id") == "a" && it.getLong("rev") == 100L })
        assertNotNull(notice(""))
        CrewAlarms.opened(context)
        assertNull("the app is open now", notice(""))
        // the same alarm, readable
        receive(push(rev = 200))
        assertTrue(rang())
        assertEquals("a", ringing())
    }

    @Test fun `before the first unlock it rings with the general text and touches nothing of the member`() {
        val alarm = push()
        shadowOf(context.getSystemService(UserManager::class.java)).setUserUnlocked(false)
        assertTrue(receive(alarm))
        assertTrue(rang())
        val service = play()
        pass(500)
        assertEquals("", ringing())
        assertEquals("Alarm – App öffnen", CrewAlarms.shown(context, CrewStore.ringing(context)!!).title)
        CrewReceiver().onReceive(context, Intent(CrewAlarms.QUIET).putExtra(CrewAlarms.TOKEN, CrewStore.ringing(context)!!.token))
        assertNull(ringing())
        service.destroy()
        CrewStore.muteUntil(context, Long.MAX_VALUE)
        receive(alarm)
        assertFalse("switched off", rang())
        shadowOf(context.getSystemService(UserManager::class.java)).setUserUnlocked(true)
        assertTrue(CrewStore.alarms(context).isEmpty())
        val open = context.createDeviceProtectedStorageContext().getSharedPreferences("crew-open", Context.MODE_PRIVATE).all
        assertEquals("no key, id or word of an alarm lies open", setOf("member", "mutedUntil", "volume"), open.filterValues { it != null }.keys - "ring")
    }

    @Test fun `without a member nothing rings, and Android shows no channel`() {
        assertFalse(receive(mapOf("url" to "/?kpn=1")))
        val push = push()
        CrewPhone.clear(context)
        assertTrue(receive(push))
        assertFalse(rang())
        assertTrue(CrewStore.alarms(context).isEmpty())
        assertTrue(manager.notificationChannels.none { it.id.startsWith("crew-") })
    }

    @Test fun `a second alarm rings while the first is open, and the first stays with its answers`() {
        receive(push())
        assertTrue(rang())
        receive(push(id = "b", title = "Verkehrsunfall"))
        assertTrue(rang())
        assertEquals("b", ringing())
        assertEquals(listOf("Ich komme", "Ich komme nicht"), notice("a")!!.actions.map { it.title })
    }

    private fun line(page: CrewScreen, id: Int) = page.findViewById<TextView>(id).let { if (it.visibility == View.VISIBLE) it.text.toString() else "" }

    @Test fun `an alarm that waits for an answer stays on the page while the next one rings`() {
        CrewStore.keep(context, CrewAlarm("old", 1, "alarm", "Vorbei", receivedAt = now - 7 * 3600_000))
        CrewStore.keep(context, CrewAlarm("test", 1, "test", "Probe", receivedAt = now - 11 * 60_000))
        receive(push(id = "a"))
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        assertEquals("the old ones are over", "", line(page, R.id.crew_more))
        receive(push(id = "b", title = "Ölspur"))
        shadowOf(context.mainLooper).idle()
        assertEquals("b", ringing())
        assertEquals("Brand mittel", line(page, R.id.crew_title))
        assertEquals("Weiterer Alarm: Ölspur, Lindenweg 14 ›", line(page, R.id.crew_more))
        page.findViewById<View>(R.id.crew_coming).performClick()
        shadowOf(context.mainLooper).idle()
        assertEquals("the press was for the one on the page", "coming", alarm("a")!!.answer)
        assertNull(alarm("b")!!.answer)
        assertEquals("the other one rings on", "b", ringing())
        assertTrue(line(page, R.id.crew_said).startsWith("Du kommst"))
        turn { line(page, R.id.crew_title) == "Ölspur" }
        assertEquals("", line(page, R.id.crew_said) + line(page, R.id.crew_more))
        page.findViewById<View>(R.id.crew_not_coming).performClick()
        assertNull(ringing())
        turn { page.isFinishing }
        assertEquals("not_coming", alarm("b")!!.answer)
    }

    @Test fun `the line opens the other alarm, and «Ton aus» is for the one that rings`() {
        receive(push(id = "a"))
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        receive(push(id = "b", title = "Ölspur"))
        shadowOf(context.mainLooper).idle()
        page.findViewById<View>(R.id.crew_more).performClick()
        assertEquals("Ölspur", line(page, R.id.crew_title))
        assertEquals("Weiterer Alarm: Brand mittel, Lindenweg 14 ›", line(page, R.id.crew_more))
        page.findViewById<View>(R.id.crew_more).performClick()
        page.findViewById<View>(R.id.crew_quiet).performClick()
        assertNull(ringing())
        shadowOf(context.mainLooper).idle()
        assertEquals("Brand mittel", line(page, R.id.crew_title))
        assertEquals(View.VISIBLE, page.findViewById<View>(R.id.crew_coming).visibility)
    }

    @Test fun `before the first unlock the page opens without the locked storage, and without answers`() {
        val alarm = push()
        shadowOf(context.getSystemService(UserManager::class.java)).setUserUnlocked(false)
        // Android throws for that storage now, Robolectric does not: so this looks which files somebody opened from here on
        val cache = Class.forName("android.app.ContextImpl")
        ReflectionHelpers.setStaticField(cache, "sSharedPrefsCache", null)
        fun opened() = ReflectionHelpers.getStaticField<Map<String, Map<File, Any>>?>(cache, "sSharedPrefsCache").orEmpty().values.flatMap { it.keys }.map { it.name }
        assertTrue(receive(alarm))
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        assertEquals("Alarm – App öffnen", line(page, R.id.crew_title))
        for (id in listOf(R.id.crew_coming, R.id.crew_not_coming, R.id.crew_more)) assertEquals(View.GONE, page.findViewById<View>(id).visibility)
        assertEquals("", ringing())
        page.findViewById<View>(R.id.crew_quiet).performClick()
        assertNull(ringing())
        assertTrue("${opened()}", "crew-open.xml" in opened() && "crew.xml" !in opened())
        shadowOf(context.getSystemService(UserManager::class.java)).setUserUnlocked(true)
    }

    @Test fun `a phone its member switched off stays silent, keeps what arrives, and tells the station`() {
        receive(push(id = "a"))
        assertTrue(rang())
        CrewAlarms.mute(context, Long.MAX_VALUE)
        assertNull("the ring ends", ringing())
        assertNull(notice("a"))
        receive(push(id = "b", title = "Ölspur"))
        receive(push("message", id = "m"))
        assertFalse(rang())
        assertEquals(0, shadowOf(manager).size())
        assertEquals("Ölspur", CrewStore.alarm(context, "b")!!.title)
        waitFor { receipts().any { it.getString("alarm_id") == "b" } }
        assertTrue("without a ring", receipts().filter { it.getString("alarm_id") == "b" }.none { it.getBoolean("rang") })
        CrewStore.say(context, "device:", JSONObject())
        assertTrue(CrewSync.round(context))
        assertTrue(asked.last { it.second.startsWith("devices/") }.body().getBoolean("muted"))
        assertFalse(CrewSync.outdated(context))
        CrewAlarms.mute(context, null)
        assertTrue("the station has to hear it", CrewSync.outdated(context))
        receive(push(id = "c"))
        assertTrue(rang())
        // whoever signs in next starts with a phone that rings
        CrewAlarms.mute(context, Long.MAX_VALUE)
        CrewPhone.clear(context)
        CrewSync.signIn(context)
        assertFalse(CrewStore.muted(context))
    }

    @Test fun `an alarm that made no sound rings with its update once it can`() {
        silent()
        receive(push())
        assertFalse(alarm()!!.rang)
        assertNull(ringing())
        waitFor { receipts().any { !it.getBoolean("rang") } }
        loud()
        receive(push("update", rev = 101))
        assertTrue(rang())
    }

    @Test fun `with the channel switched off a ring counts only when the service plays, whatever other apps play`() {
        shadowOf(context.getSystemService(AudioManager::class.java)).setActivePlaybackConfigurationsFor(listOf(CrewSounds.LOUD))
        CrewAlarms.channels(context)
        manager.getNotificationChannel(CrewAlarms.ringChannel(context)).importance = NotificationManager.IMPORTANCE_NONE
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        receive(push())
        assertFalse("no service, no channel", alarm()!!.rang)
        CrewAlarms.quiet(context)
        ShadowAlarmManager.setCanScheduleExactAlarms(true)
        receive(push("update", rev = 101))
        assertTrue(rang())
        assertFalse("not before the tone", alarm()!!.rang)
        val service = play()
        pass(300)
        assertTrue(alarm()!!.rang)
        service.destroy()
    }

    @Test fun `where the player does not work the notice makes the sound, and that counts as rung`() {
        ShadowMediaPlayer.setMediaInfoProvider { null }
        ShadowMediaPlayer.setCreateListener { player, _ -> player.release() }
        receive(push())
        val service = play()
        pass(1_500)
        assertEquals(true, CrewStore.ringing(context)?.loud)
        assertTrue("the notice rang", alarm()!!.rang)
        service.destroy()
        ShadowMediaPlayer.setCreateListener(null)
        val note = shadowOf(manager).getNotification(null, 81)
        assertTrue("it ends by itself", note.timeoutAfter in 1..CrewAlarms.RINGS_MS)
        CrewAlarms.quiet(context)
        waitFor { receipts().isNotEmpty() }
        assertTrue(receipts().all { it.getBoolean("rang") })
        rang()
        receive(push())
        receive(push("update", rev = 101))
        assertFalse("the same again, and new words for it", rang())
    }

    @Test fun `a ring that only the notice makes counts once, and a new call rings`() {
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        receive(push())
        CrewAlarms.quiet(context)
        waitFor { receipts().isNotEmpty() }
        assertTrue(receipts().all { it.getBoolean("rang") })
        receive(push())
        receive(push("update", rev = 101))
        assertNull("the same again, and new words for it", ringing())
        receive(push(r = 2))
        assertEquals("a", ringing())
    }

    @Test fun `a notice that «Bitte nicht stören» keeps silent does not count, and an update rings until somebody answers`() {
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        shadowOf(manager).setNotificationPolicyAccessGranted(true)
        manager.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_PRIORITY)
        shadowOf(manager).setNotificationPolicyAccessGranted(false)
        receive(push())
        assertFalse(alarm()!!.rang)
        CrewAlarms.quiet(context)
        receive(push("update", rev = 101))
        assertEquals("nobody answered yet", "a", ringing())
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        receive(push("update", rev = 102, title = "Brand gross"))
        assertNull(ringing())
        assertEquals("Brand gross", notice("a")!!.extras.getString(Notification.EXTRA_TITLE))
        receive(push(r = 2))
        assertNull("a repeat is for somebody who did not answer", ringing())
    }

    @Test fun `one receipt for each revision, the certain one`() {
        receive(push())
        receive(push())
        assertTrue("not before the tone", CrewStore.words(context).none { it.key.startsWith("receipt:") } && receipts().isEmpty())
        val service = play()
        pass(500)
        CrewAlarms.quiet(context)
        service.destroy()
        receive(push("update", rev = 101))
        waitFor { receipts().any { it.getLong("rev") == 101L } }
        assertEquals(listOf(100L to true, 101L to false), receipts().map { it.getLong("rev") to it.getBoolean("rang") }.distinct())
    }

    @Test fun `an update that overtakes the first tone takes no receipt away`() {
        receive(push())
        receive(push("update", rev = 101))
        val service = play()
        pass(500)
        CrewAlarms.quiet(context)
        service.destroy()
        waitFor { receipts().map { it.getLong("rev") to it.getBoolean("rang") }.toSet() == setOf(100L to true, 101L to false) }
    }

    @Test fun `a call rings although a silent update came before it, and the newer text stays`() {
        receive(push(rev = 10))
        val service = play()
        pass(500)
        CrewAlarms.quiet(context)
        service.destroy()
        rang()
        receive(push("update", rev = 30, title = "Brand gross"))
        assertFalse(rang())
        receive(push(rev = 20, r = 2))
        assertTrue(rang())
        assertEquals("Brand gross", CrewAlarms.shown(context, CrewStore.ringing(context)!!).title)
        receive(push(rev = 20, r = 2))
        assertFalse("it rings already", rang())
    }

    @Test fun `the first unlock leaves a ring alone, a restart ends it`() {
        shadowOf(context.getSystemService(UserManager::class.java)).setUserUnlocked(false)
        receive(push(key = ByteArray(32)))
        shadowOf(context.getSystemService(UserManager::class.java)).setUserUnlocked(true)
        CrewReceiver().onReceive(context, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertEquals("", ringing())
        CrewStore.ring(context, CrewStore.ring(context)!!.copy(boot = 99))
        CrewReceiver().onReceive(context, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertNull(CrewStore.ring(context))
    }

    @Test fun `to open one alarm does not silence the one that came meanwhile`() {
        receive(push(id = "a"))
        val lock = shadowOf(context.getSystemService(android.app.KeyguardManager::class.java))
        lock.setKeyguardLocked(true)
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        page.findViewById<View>(R.id.crew_app).performClick()
        receive(push(id = "b"))
        lock.setKeyguardLocked(false)
        pass(100)
        assertTrue("the app is open", page.isFinishing)
        assertEquals("b", ringing())
    }

    /** Whether the tone and the motor run. */
    private fun sounds(): Boolean {
        val buzzes = shadowOf(context.getSystemService(Context.VIBRATOR_SERVICE) as android.os.Vibrator).isVibrating
        val plays = players.any { shadowOf(it).state == ShadowMediaPlayer.State.STARTED }
        assertEquals("tone and motor go together", buzzes, plays)
        return buzzes
    }
    private val players = mutableListOf<MediaPlayer>()

    @Test fun `an alarm that nobody answers rings three times a minute, with a pause between`() {
        receive(push())
        val service = play()
        pass(500)
        for (round in 1..3) {
            assertTrue("round $round", sounds())
            pass(CrewAlarms.RING_MS - 1_000)
            assertTrue("the whole minute of round $round", sounds())
            assertEquals("a", ringing())
            pass(1_000)
            if (round == 3) break
            assertFalse("the pause after round $round", sounds())
            assertEquals("its answers stay on the screen", "a", ringing())
            pass(CrewAlarms.PAUSE_MS)
        }
        assertNull("then it is over", ringing())
        assertEquals("the notice stays, with both answers", listOf("Ich komme", "Ich komme nicht"), notice("a")!!.actions.map { it.title })
        waitFor { receipts().any { it.getBoolean("rang") } }
        assertEquals("one tone for the station", 1, receipts().count { it.getBoolean("rang") })
        service.destroy()
    }

    @Test fun `an answer, «Ton aus» or the end of the alarm in a pause means no further round`() {
        val ends = listOf<(String) -> Unit>({ CrewAlarms.answer(context, it, CrewStore.COMING) }, { CrewAlarms.quiet(context, CrewStore.ringing(context)!!.token) },
            { CrewAlarms.looked(context, it) }, { receive(push("ended", id = it, rev = 101)) })
        for ((n, end) in ends.withIndex()) {
            receive(push(id = "p$n"))
            val service = play()
            pass(CrewAlarms.RING_MS + 5_000)
            assertEquals("p$n", ringing())
            end("p$n")
            pass(CrewAlarms.RINGS_MS)
            assertNull("$n", ringing())
            assertFalse("$n", sounds())
            service.destroy()
        }
    }

    /** The timers Android holds for the ring, soonest first: two further rounds and the end. */
    private fun timers() = shadowOf(context.getSystemService(AlarmManager::class.java)).scheduledAlarms.filter { shadowOf(it.operation).savedIntent.action == CrewAlarms.TIMER }.sortedBy { it.triggerAtMs }

    @Test fun `Android ended the app in the first round, and the next round starts it again`() {
        receive(push())
        val round = CrewAlarms.RING_MS + CrewAlarms.PAUSE_MS
        val timers = timers()
        assertEquals(listOf(round, 2 * round, CrewAlarms.RINGS_MS + 2_000), timers.map { it.triggerAtMs - SystemClock.elapsedRealtime() })
        val (second, third, _) = timers.map { shadowOf(it.operation).savedIntent }
        rang()
        play().run { pass(30_000); CrewReceiver().onReceive(context, second); destroy() }
        assertFalse("the service runs already", rang())
        pass(round - 30_000)
        CrewReceiver().onReceive(context, second)
        assertTrue("the second round", rang())
        val service = play()
        pass(500)
        assertTrue(sounds())
        pass(CrewAlarms.RING_MS)
        assertFalse("its pause", sounds())
        pass(CrewAlarms.PAUSE_MS)
        assertTrue("the third", sounds())
        pass(CrewAlarms.RING_MS)
        assertNull("no round more", ringing())
        assertTrue(timers().isEmpty())
        CrewReceiver().onReceive(context, third)
        assertFalse("a late timer starts nothing", rang())
        service.destroy()
    }

    @Test fun `a ring that Android cut off goes on as soon as the app starts again`() {
        CrewAlarms.resume(context)
        assertFalse("nothing rang", rang())
        receive(push())
        rang()
        play().run { pass(30_000); destroy() }
        (context as App).onCreate()
        assertTrue(rang())
        val service = play()
        pass(500)
        assertTrue("still the first round", sounds())
        pass(CrewAlarms.RING_MS - 30_000)
        assertFalse("its pause, at the same time as before", sounds())
        service.destroy()
        rang()
        CrewAlarms.resume(context)
        assertFalse("silent in a pause", rang())
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        CrewAlarms.resume(context)
        assertFalse("answered", rang())
        receive(push(id = "b"))
        rang()
        // the app ended between the switch and the end of the ring
        CrewStore.muteUntil(context, Long.MAX_VALUE)
        CrewAlarms.resume(context)
        assertFalse("switched off", rang())
        assertNull(ringing())
    }

    @Test fun `timers that a phone fires early end no ring and lose no round`() {
        receive(push())
        val early = timers().map { shadowOf(it.operation).savedIntent }
        rang()
        val service = play()
        for (at in listOf(30_000L, CrewAlarms.RING_MS, CrewAlarms.RING_MS + 2_000)) {
            pass(at)
            early.forEach { CrewReceiver().onReceive(context, it) }
            assertEquals("a", ringing())
            assertFalse("the service runs already", rang())
        }
        assertEquals("the third round and the end are set again", 2, timers().count { it.triggerAtMs > SystemClock.elapsedRealtime() })
        assertFalse("152 s: the second pause", sounds())
        pass(10_000)
        assertTrue("the third round", sounds())
        service.destroy()
        early.forEach { CrewReceiver().onReceive(context, it) }
        assertTrue("Android ended the app in it", rang())
        // nobody is left but the timer of the end
        pass(CrewAlarms.RING_MS)
        CrewReceiver().onReceive(context, early.last())
        assertNull("late: over", ringing())
        assertNotNull(notice("a"))
        assertTrue(timers().isEmpty())
    }

    @Test fun `«Ton aus» ends the ring at once, and a restart leaves nothing for its timers`() {
        receive(push())
        val timer = shadowOf(timers().last().operation).savedIntent
        press(CrewAlarms.ringNote(context, CrewStore.ringing(context)!!), "Ton aus")
        assertNull(ringing())
        receive(push(id = "b"))
        CrewReceiver().onReceive(context, timer)
        assertEquals("the timer of the ring before", "b", ringing())
        CrewStore.ring(context, CrewStore.ring(context)!!.copy(boot = 99))
        CrewReceiver().onReceive(context, shadowOf(timers().last().operation).savedIntent)
        assertNull(CrewStore.ring(context))
    }

    @Test fun `Android ended the app between an answer and the end of the ring, and it stays quiet, but a new call rings on`() {
        receive(push())
        rang()
        val first = shadowOf(timers().first().operation).savedIntent
        CrewStore.say(context, "answer:a", CrewStore.press(context, CrewStore.COMING))
        CrewReceiver().onReceive(context, first)
        assertFalse(rang())
        assertNull(ringing())
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        pass(1_000)
        receive(push(rev = 200, r = 11, at = System.currentTimeMillis()), System.currentTimeMillis())
        assertTrue(rang())
        CrewReceiver().onReceive(context, shadowOf(timers().first().operation).savedIntent)
        assertTrue("the answer was for the call before", rang())
    }

    @Test fun `a ring that ends while its service starts makes no sound`() {
        receive(push())
        val service = play()
        // the end did not find the service yet
        CrewStore.ring(context, null)
        pass(500)
        assertTrue(shadowOf(service.get()).isStoppedBySelf)
        service.destroy()
        assertFalse(sounds())
    }

    @Test fun `a test takes no round of a real alarm, also one that the phone cannot open`() {
        receive(push())
        val service = play()
        pass(CrewAlarms.RING_MS + 5_000)
        receive(push("test", id = "t", key = ByteArray(32)))
        assertEquals("a", ringing())
        receive(push("test", id = "u"))
        assertEquals("a", ringing())
        assertFalse(alarm("u")!!.rang)
        assertNotNull("it stands beside it", notice("u"))
        pass(CrewAlarms.PAUSE_MS)
        assertTrue("the second round", sounds())
        service.destroy()
    }

    @Test fun `before the first unlock an alarm in the pause of another one sounds at once, and a test has one round`() {
        val unlocked = shadowOf(context.getSystemService(UserManager::class.java))
        val (first, second, test) = listOf(push(), push(id = "b"), push("test", id = "t"))
        unlocked.setUserUnlocked(false)
        receive(first)
        val service = play()
        pass(10_000)
        val token = CrewStore.ringing(context)!!.token
        receive(second)
        assertEquals("it sounds already", token, CrewStore.ringing(context)!!.token)
        pass(CrewAlarms.RING_MS)
        assertFalse(sounds())
        receive(second)
        assertTrue("a ring of its own", CrewStore.ringing(context)!!.token != token)
        service.destroy()
        CrewAlarms.quiet(context)
        receive(test)
        play().run { pass(CrewAlarms.RING_MS + 500); destroy() }
        assertNull(ringing())
        unlocked.setUserUnlocked(true)
    }

    @Test fun `the alarm ends while the member changes the answer, and no button stays`() {
        receive(push())
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        page.findViewById<View>(R.id.crew_coming).performClick()
        page.findViewById<View>(R.id.crew_change).performClick()
        receive(push("ended", rev = 101))
        assertEquals(View.GONE, page.findViewById<View>(R.id.crew_coming).visibility)
        assertEquals(View.GONE, page.findViewById<View>(R.id.crew_not_coming).visibility)
        turn { page.isFinishing }
    }

    @Test fun `on a dark phone the alarm that rings takes the page, under a finger the older one stays`() {
        val power = shadowOf(context.getSystemService(android.os.PowerManager::class.java))
        receive(push(id = "a", title = "Brand"))
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        CrewAlarms.quiet(context)
        power.turnScreenOn(true)
        receive(push(id = "b", title = "Wasser"))
        assertEquals("Brand", line(page, R.id.crew_title))
        CrewAlarms.quiet(context)
        power.turnScreenOn(false)
        receive(push(id = "c", title = "Rauch"))
        assertEquals("Rauch", line(page, R.id.crew_title))
        page.findViewById<View>(R.id.crew_coming).performClick()
        assertEquals("coming", alarm("c")!!.answer)
        power.turnScreenOn(true)
        receive(push(id = "d", title = "Öl"))
        assertEquals("an answered page gives way at once", "Öl", line(page, R.id.crew_title))
        page.findViewById<View>(R.id.crew_not_coming).performClick()
        assertNull("the answer ends the ring", ringing())
        assertNull(alarm("a")!!.answer)
    }

    @Test fun `somebody switched the screen off while it rang, and the next alarm takes the page`() {
        val power = shadowOf(context.getSystemService(android.os.PowerManager::class.java))
        power.turnScreenOn(true)
        receive(push(id = "a", title = "Brand"))
        val screen = Robolectric.buildActivity(CrewScreen::class.java).setup()
        screen.stop()
        // lit again before the page hears of the next one
        receive(push(id = "b", title = "Wasser"))
        assertEquals("Wasser", line(screen.get(), R.id.crew_title))
        screen.restart().start().resume()
        screen.get().onUserInteraction()
        receive(push(id = "c", title = "Rauch"))
        assertEquals("under a finger it stays", "Wasser", line(screen.get(), R.id.crew_title))
    }

    @Test fun `a test rings one round`() {
        receive(push("test"))
        val service = play()
        pass(CrewAlarms.RING_MS + 500)
        assertNull(ringing())
        service.destroy()
    }

    @Test fun `switched off ends by itself, after two weeks at the latest, and in doubt it rings`() {
        val hour = 3600_000L
        CrewStore.muteUntil(context, now + 2 * hour, now)
        assertEquals(now + 2 * hour, CrewStore.mutedUntil(context, now + hour))
        assertNull("over", CrewStore.mutedUntil(context, now + 2 * hour))
        assertNull("the clock went back by a month", CrewStore.mutedUntil(context, now - 30 * 24 * hour))
        CrewStore.muteUntil(context, Long.MAX_VALUE, now)
        assertEquals(now + CrewStore.MUTE_MS, CrewStore.mutedUntil(context, now))
        CrewStore.muteUntil(context, now - 1)
        receive(push())
        assertTrue("the time is over", rang())
        // an app that knew no end left only «off»
        CrewStore.muteUntil(context, null)
        val open = context.createDeviceProtectedStorageContext().getSharedPreferences("crew-open", Context.MODE_PRIVATE)
        open.edit().putBoolean("muted", true).commit()
        assertEquals(now + CrewStore.MUTE_MS, CrewStore.mutedUntil(context, now))
        assertNull(CrewStore.mutedUntil(context, now + CrewStore.MUTE_MS))
    }

    @Test fun `the station gets the end of a silence by its own clock`() {
        val hour = 3600_000L
        CrewStore.serverTime(context, now - hour)
        assertEquals("the phone is an hour ahead", now + hour, CrewStore.atStation(context, now + 2 * hour, now))
    }

    @Test fun `«Ändern» brings the answers back, and the page stays until the next one`() {
        receive(push())
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        page.findViewById<View>(R.id.crew_not_coming).performClick()
        assertEquals("Du musst nichts mehr tun.", line(page, R.id.crew_said_what))
        page.findViewById<View>(R.id.crew_change).performClick()
        assertEquals(View.VISIBLE, page.findViewById<View>(R.id.crew_coming).visibility)
        pass(30_000)
        assertFalse(page.isFinishing)
        page.findViewById<View>(R.id.crew_coming).performClick()
        assertEquals("coming", alarm()!!.answer)
        assertTrue(line(page, R.id.crew_said).startsWith("Du kommst"))
        turn { page.isFinishing }
    }

    @Test fun `the end of one ring leaves the next alone`() {
        receive(push())
        val first = CrewStore.ringing(context)!!
        val service = play()
        receive(push(r = 2))
        val second = CrewStore.ringing(context)!!
        assertEquals("the same alarm, called again", "a", second.id)
        service.withIntent(Intent().putExtra(CrewAlarms.TOKEN, second.token)).startCommand(0, 2)
        val end = Intent(CrewAlarms.QUIET).putExtra(CrewAlarms.TOKEN, first.token)
        CrewReceiver().onReceive(context, end)
        CrewRing.end(first.token)
        // the start of the first ring, given late
        service.withIntent(Intent().putExtra(CrewAlarms.TOKEN, first.token)).startCommand(0, 1)
        pass(500)
        assertEquals(second.token, CrewStore.ringing(context)?.token)
        assertTrue(alarm()!!.rang)
        service.destroy()
    }

    @Test fun `the locked screen gets what and where, and nothing else of the alarm`() {
        receive(push())
        CrewStore.keep(context, alarm()!!.copy(text = "Meldung von Muster", group = "Alarmgruppe 1"))
        for (note in listOf(CrewAlarms.ringNote(context, CrewStore.ringing(context)!!), CrewAlarms.quiet(context).let { notice("a")!! })) {
            assertEquals("Lindenweg 14", note.extras.getString(Notification.EXTRA_TEXT))
            assertFalse(note.extras.keySet().any { "Muster" in "${note.extras.get(it)}" || "gruppe" in "${note.extras.get(it)}" })
        }
        val lock = shadowOf(context.getSystemService(android.app.KeyguardManager::class.java))
        receive(push(rev = 101))
        CrewStore.keep(context, alarm()!!.copy(text = "Meldung von Muster", group = "Alarmgruppe 1"))
        fun page() = Robolectric.buildActivity(CrewScreen::class.java).setup().get().findViewById<android.view.ViewGroup>(android.R.id.content).let(::words)
        lock.setIsDeviceLocked(true)
        page().let { assertTrue(it, "Lindenweg 14" in it && "Muster" !in it && "gruppe" !in it) }
        lock.setIsDeviceLocked(false)
        page().let { assertTrue("unlocked: $it", "Meldung von Muster" in it && "Alarmgruppe 1" in it) }
    }

    @Test fun `an update changes the words of the notice that rings`() {
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        receive(push())
        assertEquals("the notice alone is loud", true, CrewStore.ringing(context)?.loud)
        receive(push("update", rev = 101, title = "Brand gross"))
        val note = shadowOf(manager).getNotification(null, 81)
        assertEquals("Brand gross", note.extras.getString(Notification.EXTRA_TITLE))
        assertTrue("without a second start of the sound", note.flags and Notification.FLAG_ONLY_ALERT_ONCE != 0)
    }

    @Test fun `the volume goes back although Android ended the app during the ring`() {
        val audio = context.getSystemService(AudioManager::class.java)
        audio.setStreamVolume(AudioManager.STREAM_ALARM, 5, 0)
        CrewStore.volume(context, 1)
        CrewStore.ring(context, CrewRinging("t", "a", 1, 1, now, Long.MAX_VALUE, 0))
        CrewReceiver().onReceive(context, Intent(CrewAlarms.QUIET).putExtra(CrewAlarms.TOKEN, "t"))
        assertEquals(1, audio.getStreamVolume(AudioManager.STREAM_ALARM))
        assertNull(CrewStore.volume(context))
    }

    private fun raised(audio: AudioManager) = audio.getStreamMaxVolume(AudioManager.STREAM_ALARM) * 7 / 10
    /** Android 17: a volume changes only for a page on the screen or a running ring service. Any other try ends without an error. */
    @Test @Config(shadows = [StrictAudio::class]) fun `the service raises the volume itself, and puts it back before it ends`() {
        val audio = context.getSystemService(AudioManager::class.java)
        StrictAudio.may = { true }
        audio.setStreamVolume(AudioManager.STREAM_ALARM, 1, 0)
        StrictAudio.may = { false }
        receive(push())
        assertEquals(1, audio.getStreamVolume(AudioManager.STREAM_ALARM))
        val service = Robolectric.buildService(CrewRing::class.java, Intent().putExtra(CrewAlarms.TOKEN, CrewStore.ringing(context)!!.token)).create()
        // Android sees the service a moment after its start
        var seen = false
        StrictAudio.may = { seen && shadowOf(service.get()).run { lastForegroundNotification != null && !isStoppedBySelf } }
        service.startCommand(0, 1)
        seen = true
        pass(500)
        assertEquals(raised(audio), audio.getStreamVolume(AudioManager.STREAM_ALARM))
        assertEquals(1, CrewStore.volume(context))
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        assertEquals(1, audio.getStreamVolume(AudioManager.STREAM_ALARM))
        assertNull(CrewStore.volume(context))
        service.destroy()
    }

    @Test @Config(shadows = [StrictAudio::class]) fun `a ring that ends while its volume goes up leaves the phone as it was`() {
        val audio = context.getSystemService(AudioManager::class.java)
        StrictAudio.may = { true }
        audio.setStreamVolume(AudioManager.STREAM_ALARM, 1, 0)
        receive(push())
        val answer = Thread { CrewAlarms.answer(context, "a", CrewStore.COMING) }
        StrictAudio.may = { if (answer.state == Thread.State.NEW) { answer.start(); answer.join(500) }; true }
        val service = Robolectric.buildService(CrewRing::class.java, Intent().putExtra(CrewAlarms.TOKEN, CrewStore.ringing(context)!!.token)).create().startCommand(0, 1)
        answer.join()
        pass(500)
        assertEquals(1, audio.getStreamVolume(AudioManager.STREAM_ALARM))
        assertNull(CrewStore.volume(context))
        service.destroy()
    }

    @Test @Config(shadows = [StrictAudio::class]) fun `after Android ended the app, the service comes once more for the volume alone`() {
        val audio = context.getSystemService(AudioManager::class.java)
        StrictAudio.may = { true }
        audio.setStreamVolume(AudioManager.STREAM_ALARM, raised(audio), 0)
        StrictAudio.may = { false }
        CrewStore.volume(context, 1)
        CrewStore.ring(context, CrewRinging("t", "a", 1, 1, now, SystemClock.elapsedRealtime() - 1, CrewStore.boot(context)))
        CrewAlarms.tick(context, "t")
        assertEquals("it is not forgotten", 1, CrewStore.volume(context))
        val start = shadowOf(context).nextStartedService
        val service = Robolectric.buildService(CrewRing::class.java, start).create()
        // Android sees the service a moment after its start
        var seen = false
        StrictAudio.may = { seen && shadowOf(service.get()).run { lastForegroundNotification != null && !isStoppedBySelf } }
        service.startCommand(0, 1)
        seen = true
        pass(500)
        val note = shadowOf(service.get()).lastForegroundNotification
        assertNull("the screen stays dark", note.fullScreenIntent)
        assertEquals(CrewAlarms.NOTICES, note.channelId)
        assertEquals(1, audio.getStreamVolume(AudioManager.STREAM_ALARM))
        assertNull(CrewStore.volume(context))
        assertTrue(shadowOf(service.get()).isStoppedBySelf)
        service.destroy()
    }

    @Test @Config(shadows = [StrictAudio::class]) fun `a volume that the member raised before the service came stays`() {
        val audio = context.getSystemService(AudioManager::class.java)
        StrictAudio.may = { false }
        CrewStore.volume(context, 1)
        CrewRing.volumeBack(context)
        StrictAudio.may = { true }
        audio.setStreamVolume(AudioManager.STREAM_ALARM, raised(audio) + 2, 0)
        val service = Robolectric.buildService(CrewRing::class.java, shadowOf(context).nextStartedService).create().startCommand(0, 1)
        assertEquals(raised(audio) + 2, audio.getStreamVolume(AudioManager.STREAM_ALARM))
        assertNull(CrewStore.volume(context))
        assertTrue(shadowOf(service.get()).isStoppedBySelf)
        service.destroy()
    }

    @Test @Config(shadows = [StrictAudio::class]) fun `the page puts back what no service could, unless the member chose another volume since`() {
        val audio = context.getSystemService(AudioManager::class.java)
        StrictAudio.may = { true }
        for ((found, after) in listOf(raised(audio) to 1, 3 to 3)) {
            audio.setStreamVolume(AudioManager.STREAM_ALARM, found, 0)
            CrewStore.volume(context, 1)
            // its time is over, and the timer that ends it is late
            CrewStore.ring(context, CrewRinging("t", "a", 1, 1, now, SystemClock.elapsedRealtime() - 1, CrewStore.boot(context)))
            CrewRing.volumeLater(context)
            assertEquals(after, audio.getStreamVolume(AudioManager.STREAM_ALARM))
            assertNull(CrewStore.volume(context))
        }
    }

    @Test fun `the words and buttons of one member never go out in the name of the next`() {
        receive(push())
        val old = CrewAlarms.ringNote(context, CrewStore.ringing(context)!!)
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        val before = CrewStore.device(context)
        CrewSync.now(context)
        waitFor { CrewStore.words(context).isEmpty() }
        CrewSync.session = { "another" }
        asked.clear()
        CrewStore.say(context, "answer:a", CrewStore.press(context, CrewStore.COMING))
        assertTrue(CrewSync.round(context))
        assertEquals("another session takes none of it", emptyList<Any>(), asked)
        CrewSync.signIn(context)
        assertTrue(CrewStore.device(context) != before && CrewStore.words(context).isEmpty() && CrewStore.alarms(context).isEmpty())
        receive(push())
        val now = CrewAlarms.ringNote(context, CrewStore.ringing(context)!!)
        press(old, "Komme nicht")
        assertNull("a button of the sign-in before, also with the same alarm on the phone again", alarm()!!.answer)
        press(now, "Komme nicht")
        assertEquals("not_coming", alarm()!!.answer)
        waitFor { CrewStore.words(context).isEmpty() }
        asked.clear()
        // and while a round goes on
        for (id in listOf("a", "b")) CrewStore.say(context, "answer:$id", CrewStore.press(context, CrewStore.COMING))
        reply = { if (it.startsWith("alarms/")) { CrewSync.session = { "a third" }; CrewSync.signIn(context) }; fine() }
        CrewSync.round(context)
        assertEquals(1, asked.count { it.second.startsWith("alarms/") })
        assertNull(CrewStore.confirmed(context))
    }

    @Test fun `an ended session takes the alarms and buttons of its sign-in along`() {
        receive(push())
        val note = CrewAlarms.ringNote(context, CrewStore.ringing(context)!!)
        CrewStore.say(context, "device:", JSONObject())
        CrewStore.say(context, "answer:b", CrewStore.press(context, CrewStore.COMING))
        CrewStore.areas(context, "[]")
        val key = key
        // a proxy before the station, a station that does not know the session (a restored database), and one of before the codes
        for (me in listOf(CrewReply(401, "<html>"), refusal(401), CrewReply(401, """{"detail":{}}"""), CrewReply(200, "{}"), CrewReply(502), code("session_unknown"), CrewReply(401, """{"detail":"Nicht angemeldet"}"""))) {
            reply = { if (it == "me") me else code("session_unknown") }
            assertFalse("it goes again", CrewSync.round(context))
            assertEquals("a", ringing())
            assertTrue(key.contentEquals(this.key) && CrewStore.areas(context) != null && CrewStore.words(context).map { it.key }.containsAll(listOf("device:", "answer:b")))
        }
        reply = { code("signed_out") }
        CrewSync.round(context)
        assertNull(ringing())
        assertFalse(CrewStore.active(context))
        val said = shadowOf(manager).allNotifications.single()
        assertEquals("${context.getString(R.string.app_name)} klingelt hier nicht mehr", said.extras.getString(Notification.EXTRA_TITLE))
        assertEquals("only its own channel, and no ring", listOf(CrewAlarms.NOTICES), manager.notificationChannels.map { it.id })
        CrewAlarms.opened(context)
        assertEquals("the page says it now", 0, shadowOf(manager).size())
        press(note, "Komme")
        assertTrue(CrewStore.words(context).isEmpty())
        // only a 401 is the end of a sign-in
        CrewSync.signIn(context)
        reply = { refusal(403) }
        CrewStore.say(context, "device:", JSONObject())
        CrewSync.round(context)
        assertTrue(CrewStore.active(context))
    }

    @Test fun `a test rings like an alarm and asks for one «Gehört»`() {
        for (locked in listOf(true, false)) {
            shadowOf(context.getSystemService(android.app.KeyguardManager::class.java)).setIsDeviceLocked(locked)
            receive(push("test", r = if (locked) 1 else 2, title = "Testalarm"))
            assertTrue(rang())
            val note = CrewAlarms.ringNote(context, CrewStore.ringing(context)!!)
            assertNotNull(note.fullScreenIntent)
            assertEquals(listOf("Gehört"), note.actions.map { it.title })
            assertEquals("Test – niemand muss kommen", note.extras.getString(Notification.EXTRA_SUB_TEXT))
            val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
            val said = words(page.findViewById(android.R.id.content))
            assertTrue(said, "niemand muss kommen" in said && "Gehört" in said && "Ich komme" !in said && "Ton aus" !in said)
            page.finish()
        }
        // nobody pressed for a minute: the silent notice asks for the same
        CrewAlarms.quiet(context)
        assertEquals(listOf("Gehört"), notice("a")!!.actions.map { it.title })
        press(notice("a")!!, "Gehört")
        waitFor { asked.any { it.second == "alarms/a/answer" } }
        assertEquals("coming", answers("a").last().getString("answer"))
        assertNull("heard, so it is gone", notice("a"))
        // a late one that the station refuses changes nothing
        CrewAlarms.settled(context, "a", "coming", true)
        assertNull(notice("a"))
        assertTrue(CrewStore.open(context, now).isEmpty())
    }

    @Test fun `the ring wants the whole screen, answers without unlocking, and ends after its minute`() {
        receive(push())
        val ring = CrewStore.ringing(context)!!
        val note = CrewAlarms.ringNote(context, ring)
        assertNotNull(note.fullScreenIntent)
        assertEquals(listOf("Komme", "Komme nicht", "Ton aus"), note.actions.map { it.title })
        assertTrue(note.actions.none { it.isAuthenticationRequired })
        assertEquals("the service makes the sound", CrewAlarms.SCREEN, note.channelId)
        val loud = CrewAlarms.ringNote(context, ring.copy(loud = true))
        assertEquals("crew-alarm-pager", loud.channelId)
        assertTrue(loud.flags and Notification.FLAG_INSISTENT != 0)
        press(note, "Ton aus")
        assertNull(ringing())
        assertNotNull(notice("a"))
    }

    @Test fun `the service plays the chosen sound loud, and the volume goes back`() {
        val audio = context.getSystemService(AudioManager::class.java)
        audio.setStreamVolume(AudioManager.STREAM_ALARM, 1, 0)
        val made = mutableListOf<MediaPlayer>()
        val files = mutableListOf<Any>()
        ShadowMediaPlayer.setMediaInfoProvider { files += it; ShadowMediaPlayer.MediaInfo(28_000, 0) }
        ShadowMediaPlayer.setCreateListener { player, _ -> made += player }
        CrewStore.sound(context, "horn")
        receive(push())
        val service = play()
        assertTrue(made.single().isPlaying && made.single().isLooping)
        val horn = files.last()
        assertTrue(audio.getStreamVolume(AudioManager.STREAM_ALARM) >= audio.getStreamMaxVolume(AudioManager.STREAM_ALARM) * 7 / 10)
        waitFor { receipts().any { it.getBoolean("rang") } }
        audio.mode = AudioManager.MODE_IN_CALL
        pass(500)
        assertEquals("not into an ear", ShadowMediaPlayer.State.END, shadowOf(made.single()).state)
        audio.mode = AudioManager.MODE_NORMAL
        pass(500)
        assertTrue("after the call", made.last().isPlaying && made.size == 2)
        pass(CrewAlarms.RINGS_MS)
        assertNull("after the third round", ringing())
        assertTrue(shadowOf(service.get()).isStoppedBySelf)
        service.destroy()
        assertEquals(1, audio.getStreamVolume(AudioManager.STREAM_ALARM))
        for (id in CrewSounds.files.keys) { CrewSounds.player(context, id); assertEquals(id, id == "horn", files.last() == horn) }
    }

    /** A test alarm must not pass on a phone that stays silent. */
    @Test fun `while the alarm volume is off nothing says that it rang`() {
        val audio = context.getSystemService(AudioManager::class.java)
        audio.adjustStreamVolume(AudioManager.STREAM_ALARM, AudioManager.ADJUST_MUTE, 0)
        for ((id, exact) in listOf("a" to true, "b" to false)) {
            ShadowAlarmManager.setCanScheduleExactAlarms(exact)
            receive(push(id = id))
            val service = if (exact) play() else null
            pass(3_000)
            assertFalse("with the service: $exact", CrewStore.alarm(context, id)!!.rang)
            CrewAlarms.quiet(context)
            waitFor { receipts().any { it.getString("alarm_id") == id } }
            assertTrue(receipts().none { it.getBoolean("rang") })
            service?.destroy()
        }
    }

    @Test fun `without exact alarms the service may not run from Android 14 on, and the notice rings alone`() {
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        receive(push())
        assertFalse(rang())
        assertNotNull(shadowOf(manager).getNotification(81))
    }

    @Test fun `another sound is another channel, and the old one goes`() {
        fun rings() = manager.notificationChannels.filter { it.id.startsWith("crew-alarm-") }
        CrewAlarms.channels(context)
        assertEquals(listOf("crew-alarm-pager"), rings().map { it.id })
        CrewStore.sound(context, "siren")
        CrewAlarms.channels(context)
        assertEquals(listOf("crew-alarm-siren"), rings().map { it.id })
        assertTrue(rings().single().sound.toString().endsWith("/raw/crew_siren"))
        CrewStore.sound(context, "no-such-sound")
        assertEquals("pager", CrewStore.sound(context))
    }

    // --- the queue

    /** One round behind those that already run in the background. Whether nothing is left. */
    private fun rounds(): Boolean {
        var done = false
        val over = CountDownLatch(1)
        CrewSync.run(context) { done = it; over.countDown() }
        assertTrue(over.await(10, TimeUnit.SECONDS))
        return done
    }
    private fun waitFor(what: () -> Boolean) { repeat(500) { shadowOf(context.mainLooper).idle(); if (synchronized(asked) { what() }) return; Thread.sleep(20) }; throw AssertionError("did not come") }

    @Test fun `an answer the station does not know yet stays, also over a restart, until it takes it`() {
        reply = { refusal(404) }
        receive(push())
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        assertNull("it ends the ring", ringing())
        assertFalse(CrewSync.round(context))
        assertEquals(1, CrewStore.words(context).count { it.key == "answer:a" })
        // the app sends one round after the other: the one that the push started is over
        CountDownLatch(1).let { over -> CrewSync.run(context) { over.countDown() }; assertTrue(over.await(10, TimeUnit.SECONDS)) }
        // changed their mind meanwhile: only the last word counts
        CrewAlarms.answer(context, "a", CrewStore.NOT_COMING)
        reply = { fine() }
        asked.clear()
        assertTrue(CrewSync.round(context))
        assertEquals("not_coming", asked.last { it.second == "alarms/a/answer" }.body().getString("answer"))
        assertEquals("not_coming", CrewStore.alarm(context, "a")!!.answer)
    }

    @Test fun `an answer the station refuses for good is refused, never sent, and not tried again`() {
        receive(push())
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        fun said() = line(page, R.id.crew_said) + line(page, R.id.crew_refused)
        fun word() = CrewStore.words(context).none { it.key == "answer:a" }
        for (status in listOf(400, 403, 404, 409, 422)) {
            reply = { never(status) }
            val at = CrewAlarms.answer(context, "a", CrewStore.COMING)!!
            CrewSync.now(context)
            waitFor { said() == "Die Feuerwehr hat deine Antwort nicht angenommen" && CrewSync.outcome("a", at) != null }
            assertTrue(alarm()!!.refused)
            assertEquals("$status", CrewSync.Said.REFUSED, CrewSync.outcome("a", at))
            assertTrue(word())
            assertEquals("not under the next alarm either", listOf("a"), CrewStore.open(context, now).map { it.id })
        }
        pass(10_000)
        assertFalse("nobody has to look for it", page.isFinishing)
        reply = { fine() }
        assertEquals(View.VISIBLE, page.findViewById<View>(R.id.crew_not_coming).visibility)
        page.findViewById<View>(R.id.crew_not_coming).performClick()
        waitFor { said() == "Du kommst nicht" && word() }
        assertEquals("not_coming", alarm()!!.given)
    }

    @Test fun `what is not final, or not the station's own word, goes again until the station takes it`() {
        receive(push())
        CrewStore.keep(context, alarm()!!.copy(answer = CrewStore.COMING))
        CrewStore.say(context, "answer:a", CrewStore.press(context, CrewStore.COMING))
        val at = CrewStore.words(context).single { it.key == "answer:a" }.body.getString("at")
        val proxy = listOf(CrewReply(200, "<html>"), CrewReply(200, "{}"), CrewReply(200, """{"my_answer":null}"""), CrewReply(403), CrewReply(403, "<html>"), CrewReply(302),
            CrewReply(403, """{"detail":{"message":"Forbidden"}}"""), CrewReply(403, """{"detail":{"code":1020}}"""), CrewReply(422, """{"detail":[{"code":"x"}]}"""), CrewReply(403, """{"code":"blocked"}"""))
        for (no in listOf(0, 400, 403, 404, 408, 409, 422, 425, 429, 500, 503).map(::refusal) + never(503) + proxy) {
            reply = { if (it == "me") fine() else no }
            assertFalse("$no", CrewSync.round(context))
            assertNull(CrewSync.outcome("a", at))
            assertEquals("coming", alarm()!!.given)
        }
        reply = { fine() }
        assertTrue(CrewSync.round(context))
        assertEquals(CrewSync.Said.SENT, CrewSync.outcome("a", at))
    }

    @Test fun `an answer looks sent only once the station has it`() {
        fun notice() = notice("a")!!.extras.getString(Notification.EXTRA_SUB_TEXT)
        reply = { CrewReply(0) }
        receive(push())
        val page = Robolectric.buildActivity(CrewScreen::class.java).setup().get()
        fun page() = line(page, R.id.crew_said) to (page.findViewById<View>(R.id.crew_page).background as android.graphics.drawable.ColorDrawable).color
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        assertFalse(CrewSync.round(context))
        shadowOf(context.mainLooper).idle()
        assertEquals("Du kommst – noch nicht gesendet", notice())
        assertEquals("no fright right after the tap", "Du kommst" to context.getColor(R.color.crew_go), page())
        pass(3_100)
        assertEquals("Du kommst – noch nicht gesendet" to context.getColor(R.color.crew_waits), page())
        reply = { fine() }
        assertTrue(CrewSync.round(context))
        shadowOf(context.mainLooper).idle()
        assertEquals("Du kommst", notice())
        assertEquals("Du kommst" to context.getColor(R.color.crew_go), page())
    }

    @Test fun `an answer that nobody sends any more still looks unsent, until the next one`() {
        fun notice() = notice("a")!!.extras.getString(Notification.EXTRA_SUB_TEXT)
        reply = { CrewReply(0) }
        receive(push())
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        val word = CrewStore.words(context).single { it.key == "answer:a" }
        CrewStore.done(context, word)
        CrewStore.say(context, word.key, word.body, now - CrewStore.WORD_MS - 1)
        rounds()
        assertTrue(CrewStore.words(context).none { it.key == "answer:a" })
        receive(push("update", rev = 101, title = "Neu"))
        assertEquals("Du kommst – noch nicht gesendet", notice())
        rounds()
        reply = { fine() }
        CrewAlarms.answer(context, "a", CrewStore.NOT_COMING)
        assertTrue(rounds())
        assertEquals("Du kommst nicht", notice())
    }

    @Test fun `the phone shows the answer the station holds, not the one it sent`() {
        receive(push())
        reply = { CrewReply(200, """{"my_answer":"not_coming"}""") }
        val at = CrewAlarms.answer(context, "a", CrewStore.COMING)!!
        CrewSync.now(context)
        waitFor { CrewStore.words(context).isEmpty() }
        assertEquals(CrewSync.Said.OTHER, CrewSync.outcome("a", at))
        assertEquals("not_coming", alarm()!!.given)
    }

    @Test fun `of two quick presses the last one holds, also when the station's time goes back in between`() {
        receive(push())
        // the second press comes while the first is on its way
        reply = { path ->
            fine().also { if (path == "alarms/a/answer" && "not_" !in it.body) { CrewStore.serverTime(context, now - 60_000); clock = { now - 60_000 }; CrewAlarms.answer(context, "a", CrewStore.NOT_COMING) } }
        }
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        CrewSync.now(context)
        waitFor { asked.any { it.second == "alarms/a/answer" } }
        CrewSync.now(context)
        waitFor { CrewStore.words(context).isEmpty() }
        val sent = answers("a")
        assertEquals("one after the other", listOf("coming", "not_coming"), sent.map { it.getString("answer") })
        assertTrue(sent[0].getString("at") < sent[1].getString("at"))
        assertEquals("the reply to the first changes nothing", "not_coming", alarm()!!.given)
    }

    @Test fun `a press before the first word of the station takes its time once that is known, and each alarm has its own order`() {
        // the phone is an hour ahead
        clock = { System.currentTimeMillis() - 3600_000 }
        assertNull(CrewStore.serverTime(context))
        CrewStore.say(context, "answer:a", CrewStore.press(context, CrewStore.COMING))
        reply = { CrewReply(0) }
        assertFalse(CrewSync.round(context))
        assertTrue("not with the phone's own time", answers("a").isEmpty())
        // the station's first word comes back, the answer's own reply is lost
        reply = { if (it == "me") fine() else CrewReply(0) }
        assertFalse(CrewSync.round(context))
        reply = { fine() }
        assertTrue(CrewSync.round(context))
        assertEquals("sent again it is the same press", 1, answers("a").map { it.getString("at") to it.getString("press") }.distinct().size)
        assertTrue(answers("a").last().getString("at") < CrewStore.iso(now - 3500_000))
        assertEquals(setOf("answer", "at", "press"), answers("a").last().keys().asSequence().toSet())
        // the time goes back by a minute: only the same alarm has to be later than its press before
        CrewStore.serverTime(context, now - 3660_000)
        clock = { now - 3660_000 }
        for (id in listOf("a", "b")) CrewStore.say(context, "answer:$id", CrewStore.press(context, CrewStore.NOT_COMING))
        assertTrue(CrewSync.round(context))
        assertTrue(answers("a").last().getString("at") > answers("a").first().getString("at"))
        assertTrue(answers("b").single().getString("at") < answers("a").first().getString("at"))
    }

    @Test fun `an unconfirmed write leaves the phone unregistered until the station has its state of now`() {
        CrewStore.say(context, "device:", JSONObject())
        CrewSync.round(context)
        assertTrue(CrewSync.registered(context))
        // the mute may have arrived, its reply did not
        CrewAlarms.mute(context, Long.MAX_VALUE)
        CrewStore.say(context, "device:", JSONObject())
        reply = { assertFalse(CrewSync.registered(context)); CrewReply(0) }
        assertFalse(CrewSync.round(context))
        CrewAlarms.mute(context, null)
        assertFalse(CrewSync.registered(context))
        assertFalse(CrewSync.round(context))
        // a page of something before the station is no confirmation
        reply = { CrewReply(200, "<html>") }
        assertFalse(CrewSync.round(context))
        assertFalse(CrewSync.registered(context))
        reply = { fine() }
        assertTrue(CrewSync.round(context))
        assertFalse(asked.last { it.second.startsWith("devices/") }.body().getBoolean("muted"))
        assertTrue(CrewSync.registered(context))
    }

    @Test fun `a late reply to an older sign-in brings nothing of it back`() {
        val phone = CrewStore.device(context)
        CrewStore.say(context, "device:", JSONObject())
        reply = { CrewSync.session = { "another" }; CrewSync.signIn(context); fine().copy(date = now - 3600_000) }
        CrewSync.round(context)
        assertTrue(CrewStore.device(context) != phone)
        assertNull("its clock", CrewStore.serverTime(context))
        assertNull("its registration", CrewStore.confirmed(context))
        assertTrue("its key", asked.last().body().getString("payload_key") != b64(key))
    }

    @Test fun `a receipt the station cannot place is sent again, one it refuses is not`() {
        CrewStore.say(context, "receipt:a:1", JSONObject().put("alarm_id", "a"))
        CrewStore.say(context, "receipt:b:1", JSONObject().put("alarm_id", "b"))
        reply = { CrewReply(200, """{"stored":1,"unknown":["b"]}""") }
        assertFalse(CrewSync.round(context))
        assertEquals(listOf("receipt:b:1"), CrewStore.words(context).map { it.key })
        reply = { refusal(422) }
        assertFalse("not the station's own code", CrewSync.round(context))
        reply = { never(422) }
        assertTrue(CrewSync.round(context))
    }

    // --- the sign-out

    private fun request(method: String, url: String) = object : android.webkit.WebResourceRequest {
        override fun getUrl() = android.net.Uri.parse(url)
        override fun isForMainFrame() = false
        override fun isRedirect() = false
        override fun hasGesture() = false
        override fun getMethod() = method
        override fun getRequestHeaders() = emptyMap<String, String>()
    }

    @Test fun `a sign-out without a network leaves one sealed note, and nothing else of the sign-in goes out later`() {
        val station = "https://station.example"
        val sent = mutableListOf<List<String>>()
        var web: String? = "old-session"
        var status = 0
        CrewStore.vault = object : Vault {
            override fun wrap(key: ByteArray) = Base64.encodeToString(key.reversedArray(), Base64.NO_WRAP)
            override fun unwrap(text: String) = Base64.decode(text, Base64.NO_WRAP).reversedArray()
        }
        CrewSync.session = { web }
        Goodbye.forget = { web = null }
        CrewSync.signIn(context)
        receive(push())
        CrewSync.ask = { at, session, method, path, body -> synchronized(sent) { sent += listOf(at, session, method, path, body) }; CrewReply(status) }
        CrewAlarms.answer(context, "a", CrewStore.COMING)
        // as the page does it
        CrewPhone.clear(context)
        val files = StationFiles(context.assets, station, { Goodbye.say(context, station) }) { null }
        assertNull("only the sign-out", files.answer(request("GET", "$station/api/crew/session")))
        assertNull(files.answer(request("DELETE", "$station/api/crew/calendar-token")))
        assertEquals(204, files.answer(request("DELETE", "$station/api/crew/session"))!!.statusCode)
        assertNull("out of the web view at once", web)
        assertFalse(CrewStore.active(context))
        val kept = context.getSharedPreferences("goodbye", android.content.Context.MODE_PRIVATE).all.values.joinToString()
        assertTrue(kept, "old-session" !in kept && "station.example" !in kept)
        val jobs = context.getSystemService(android.app.job.JobScheduler::class.java).allPendingJobs.map { it.id }
        assertEquals("the note waits for a network, the words of the member do not", listOf(3), jobs)
        // another member, and another station, take nothing of it along
        web = "new-session"
        StationAddress.save(context, "https://other.example", "Anderswo")
        CrewSync.signIn(context)
        assertFalse(Goodbye.round(context))
        // something before the station answers
        for (no in listOf(200, 403, 502)) { status = no; assertFalse("$no", Goodbye.round(context)) }
        synchronized(sent) { sent.clear() }
        status = 204
        assertTrue(Goodbye.round(context))
        assertTrue(Goodbye.round(context))
        assertEquals("once", listOf(listOf(station, "old-session", "DELETE", "session", "")), sent.filter { it[3] == "session" })
        assertEquals("the new one stays", "new-session", web)
    }

    @Test fun `a sign-out that the station already knows is done, and one without a session stays the page's`() {
        for (known in listOf("signed_out", "session_unknown")) {
            // before: it asks the station at once, in the background
            reply = { refusal(401) }
            assertTrue(Goodbye.say(context, "https://station.example"))
            assertFalse("something before the station", Goodbye.round(context))
            reply = { code(known) }
            assertTrue(Goodbye.round(context))
        }
        CrewSync.session = { null }
        assertFalse(Goodbye.say(context, "https://station.example"))
    }

    @Test fun `answers and receipts do not wait for Google's push address`() {
        PushToken.ask = { it(null); assertEquals(listOf("me", "alarms/a/answer", "receipts"), asked.map { sent -> sent.second }) }
        CrewStore.say(context, "device:", JSONObject())
        CrewStore.say(context, "receipt:a:1", JSONObject().put("alarm_id", "a"))
        CrewStore.say(context, "answer:a", CrewStore.press(context, CrewStore.COMING))
        assertFalse(CrewSync.round(context))
        assertEquals(listOf("device:"), CrewStore.words(context).map { it.key })
    }

    @Test fun `the phone registers with its token, key and checks`() {
        CrewStore.say(context, "device:", JSONObject())
        assertFalse(CrewSync.registered(context))
        assertTrue(CrewSync.round(context))
        val body = asked.last().body()
        assertEquals("token", body.getString("push_token"))
        assertEquals(2 to BuildConfig.VERSION_CODE, body.getInt("proto") to body.getInt("build"))
        assertEquals(CrewSync.model(), body.getString("model"))
        assertEquals(32, Base64.decode(body.getString("payload_key"), Base64.DEFAULT).size)
        assertEquals(setOf("notifications", "loud", "battery", "location", "unused"), body.getJSONObject("checks").keys().asSequence().toSet())
        assertTrue(CrewSync.registered(context))
        assertFalse(CrewSync.outdated(context))
        assertTrue(CrewChecks.loud(context))
        ShadowAlarmManager.setCanScheduleExactAlarms(false)
        assertTrue("a permission taken away", CrewSync.outdated(context))
        assertFalse(CrewChecks.loud(context))
    }

    @Test fun `a server that does not know a check gets the others`() {
        CrewStore.say(context, "device:", JSONObject())
        reply = { if (synchronized(asked) { asked.last() }.body().getJSONObject("checks").has("unused")) CrewReply(422, """{"detail":[{"type":"extra_forbidden"}]}""") else fine() }
        assertTrue(CrewSync.round(context))
        assertTrue(CrewSync.registered(context))
        assertFalse("and it is not told again and again", CrewSync.outdated(context))
    }

    @Test fun `once a day, after a restart and after an update the phone tells its checks by itself`() {
        for (why in listOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED)) {
            synchronized(asked) { asked.clear() }
            CrewReceiver().onReceive(context, Intent(why))
            waitFor { asked.any { it.second.startsWith("devices/") } }
        }
        val jobs = context.getSystemService(android.app.job.JobScheduler::class.java)
        val daily = jobs.allPendingJobs.single { it.isPeriodic }
        assertTrue(daily.isPersisted && daily.intervalMillis == 24 * 3600_000L)
        CrewPhone.clear(context)
        assertTrue("without a member nothing asks", jobs.allPendingJobs.none { it.isPeriodic })
    }

    @Test fun `an updated app that only a push starts rings, and then tells its build once`() {
        CrewStore.say(context, "device:", JSONObject())
        assertTrue(CrewSync.round(context))
        CrewStore.confirmed(context, CrewStore.confirmed(context)!!.substringBeforeLast(' '))
        val jobs = context.getSystemService(android.app.job.JobScheduler::class.java)
        CrewSync.clear(context)
        synchronized(asked) { asked.clear() }
        fun devices() = synchronized(asked) { asked.filter { it.second.startsWith("devices/") } }
        reply = { if (it.startsWith("devices/")) assertEquals("the ring first", "a", ringing()); fine() }
        receive(push())
        assertTrue(rang())
        waitFor { CrewSync.registered(context) && devices().isNotEmpty() }
        assertEquals(BuildConfig.VERSION_CODE, devices().single().body().getInt("build"))
        assertTrue(jobs.allPendingJobs.any { it.isPeriodic })
        receive(push(rev = 101, r = 2))
        assertTrue(rounds())
        assertEquals(1, devices().size)
    }

    @Test fun `the phone's name is maker and model, once each`() {
        for ((maker, model, name) in listOf(Triple("samsung", "SM-S911B", "Samsung SM-S911B"), Triple("Nokia", "Nokia G22", "Nokia G22"), Triple("x", "y".repeat(80), "X " + "y".repeat(58)))) {
            ShadowBuild.setManufacturer(maker)
            ShadowBuild.setModel(model)
            assertEquals(name, CrewSync.model())
        }
    }

    @Test fun `a Xiaomi phone says when its own switch keeps the alarm off the lock screen`() {
        val ops = shadowOf(context.getSystemService(AppOpsManager::class.java))
        assertTrue(Xiaomi.overLock(context))
        ShadowBuild.setManufacturer("Xiaomi")
        ops.setMode(10020, Process.myUid(), context.packageName, AppOpsManager.MODE_IGNORED)
        assertFalse(Xiaomi.overLock(context))
        ops.setMode(10020, Process.myUid(), context.packageName, AppOpsManager.MODE_ALLOWED)
        assertTrue(Xiaomi.overLock(context))
    }

    @Test fun `the way to the maker's own list of apps that may run`() {
        for ((maker, to) in listOf("samsung" to "com.samsung.android.lool", "Xiaomi" to "com.miui.securitycenter", "Google" to null)) {
            ShadowBuild.setManufacturer(maker)
            assertEquals(maker, to, Maker.lists().firstOrNull()?.let { it.component?.packageName ?: it.`package` })
        }
    }

    // --- «Im Dorf»: a square of about 1.1 km with a hole, and a small one far away

    private val square = "[[[[7.0,47.0],[7.015,47.0],[7.015,47.01],[7.0,47.01],[7.0,47.0]],[[7.006,47.004],[7.009,47.004],[7.009,47.006],[7.006,47.006]]],[[[8.0,47.0],[8.004,47.0],[8.004,47.003],[8.0,47.003]]]]"

    @Test fun `a place is in any of the areas, and not in a hole`() {
        val area = CrewArea.read(square)!!
        assertNull("not on the earth", CrewArea.read("[[[[7.0,91.0],[7.1,47.0],[7.1,47.1]]]]"))
        assertTrue(area.depth(47.002, 7.002) > 100)
        assertTrue(area.depth(47.005, 7.0075) < 0)
        assertTrue(area.depth(47.0015, 8.002) > 100)
        assertEquals(-1105.7, area.depth(47.02, 7.0075), 5.0)
        assertTrue("each corner lies in its circle", area.circles().size == 2 && area.circles()[0].radius in 900.0..1100.0)
        for (bad in listOf("", "[]", "[[]]", "[[[[7,47],[7,48]]]]", "[[[[7]]]]")) assertNull(CrewArea.read(bad))
    }

    @Test fun `a border does not flicker, and a vague place decides nothing`() {
        assertEquals(true, CrewArea.inside(true, -120.0, 20.0))
        assertEquals(false, CrewArea.inside(true, -160.0, 20.0))
        assertEquals(false, CrewArea.inside(false, -10.0, 20.0))
        assertEquals(true, CrewArea.inside(false, 10.0, 20.0))
        assertEquals(true, CrewArea.inside(true, -500.0, 900.0))
        assertEquals("vague, but far away", false, CrewArea.inside(true, -5000.0, 900.0))
        assertNull(CrewArea.inside(null, 300.0, 900.0))
        // nobody can reach the point where the answer changes inside the circle
        assertEquals(450.0, CrewArea.room(true, 300.0), 0.1)
        assertEquals(300.0, CrewArea.room(false, -300.0), 0.1)
    }

    @Test fun `the station hears in or out once per change, and never a place`() {
        val fences = mutableListOf<Fence>()
        CrewAreas.fence = { _, all -> fences += all }
        CrewAreas.set(context, square)
        CrewAreas.seen(context, 47.002, 7.002, 20.0)
        CrewAreas.seen(context, 47.003, 7.002, 20.0)
        CrewAreas.seen(context, 47.05, 7.002, 20.0)
        assertEquals("here", fences.last().id)
        waitFor { asked.any { it.second == "status" && !it.body().getBoolean("available") } }
        CrewAreas.set(context, null)
        waitFor { asked.last { it.second == "status" }.body().getBoolean("available") }
        val said = asked.filter { it.second == "status" }.map { it.body() }
        assertTrue(said.all { it.keys().asSequence().toSet() == setOf("available", "source", "at") })
        // not the second 47 of a time
        assertFalse("nothing of it is left on the disk", Regex("(?<![:\\d])47\\.0").containsMatchIn(context.getSharedPreferences("crew", Context.MODE_PRIVATE).all.toString()))
    }

    @Test fun `in or out goes with the station's time, whatever the phone's clock says`() {
        clock = { System.currentTimeMillis() - 3600_000 }
        CrewStore.say(context, "status:", CrewStore.stamped(context, JSONObject().put("available", false).put("source", "location")))
        assertTrue(CrewSync.round(context))
        assertTrue(asked.last { it.second == "status" }.body().getString("at") < CrewStore.iso(now - 1800_000))
    }

    @Test fun `the same areas again keep the answer`() {
        CrewAreas.set(context, square)
        CrewAreas.seen(context, 47.002, 7.002, 20.0)
        CrewAreas.set(context, square, "v2")
        assertEquals("a new version of the same shape", true to "v2", CrewStore.inside(context) to CrewStore.areaVersion(context))
        CrewAreas.set(context, JSONArray(square).apply { remove(1) }.toString())
        assertNull(CrewStore.inside(context))
        assertNull("drawn by the member", CrewStore.areaVersion(context))
    }

    @Test fun `a border of an area that is no longer watched says nothing`() {
        CrewAreas.set(context, square)
        val old = CrewStore.watch(context)
        assertEquals(old, CrewStore.watch(context))
        CrewAreas.set(context, JSONArray(square).apply { remove(1) }.toString())
        assertTrue("another area", CrewStore.watch(context) != old)
        val other = CrewStore.watch(context)
        val fence = shadowOf(CrewAreas.intent(context))
        CrewPhone.clear(context)
        CrewSync.signIn(context)
        CrewAreas.set(context, JSONArray(square).apply { remove(1) }.toString())
        assertTrue("another sign-in", CrewStore.watch(context) != other)
        CrewAreas.intent(context)
        assertEquals("the old fence stays the old one", other, fence.savedIntent.data!!.schemeSpecificPart)
        asked.clear()
        CrewFenceReceiver().onReceive(context, Intent().setData(Uri.fromParts("watch", other, null)))
        CrewAreas.seen(context, 47.002, 7.002, 20.0, other)
        CrewAreas.taken(context, false, other)
        assertTrue("fences refused for somebody else", CrewStore.fenced(context))
        assertNull(CrewStore.inside(context))
        assertTrue(CrewStore.words(context).none { it.key == "status:" } && asked.isEmpty())
    }

    @Test fun `leaving the station takes the member's part along`() {
        receive(push())
        CrewStore.sound(context, "bell")
        val shared = File(context.cacheDir, "Plan.pdf").apply { writeText("x") }
        val web = File(context.cacheDir, "WebView").apply { mkdirs() }
        assertTrue(StationWipe.ownData(context))
        assertTrue("an attachment goes, the web view's own folder stays", !shared.exists() && web.exists())
        assertTrue(context.getSharedPreferences("crew", Context.MODE_PRIVATE).all.isEmpty())
        assertTrue(context.createDeviceProtectedStorageContext().getSharedPreferences("crew-open", Context.MODE_PRIVATE).all.isEmpty())
        assertFalse(CrewStore.active(context))
    }

    // --- the way to the Einsatz

    @Test fun `«Einsatz öffnen» takes the app where it is there, else the page, and nothing goes along`() {
        fun open(url: String): Pair<Boolean, Intent?> {
            var done = false
            val page = Robolectric.buildActivity(Activity::class.java).get()
            CrewPhone.toEinsatz(page, url).also { done = it }
            return done to shadowOf(page).nextStartedActivity
        }
        open("https://front.example").let { (done, to) ->
            assertTrue(done)
            assertEquals("https://front.example", to!!.dataString)
        }
        assertEquals("no other kind of address", false to null, open("file:///data/x"))
        val app = ComponentName(CrewPhone.EINSATZ, "x.Main")
        shadowOf(context.packageManager).run {
            addActivityIfNotPresent(app)
            addIntentFilterForActivity(app, IntentFilter(Intent.ACTION_MAIN).apply { addCategory(Intent.CATEGORY_LAUNCHER) })
        }
        open("https://front.example").let { (done, to) ->
            assertTrue(done)
            assertEquals(CrewPhone.EINSATZ, to!!.component!!.packageName)
            assertNull(to.data)
            assertNull(to.extras)
        }
    }
}
