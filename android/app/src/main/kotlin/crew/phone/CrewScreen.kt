// The alarm over the lock screen (the full-screen intent of CrewAlarms): what, where, and two big answers that need
// no unlocking. It shows only what this phone holds, so it is there at once. Everybody can read a locked phone: the further
// text and the group come after the unlocking. «App öffnen» leads to the page.
package crew.phone

import android.app.Activity
import android.app.KeyguardManager
import android.content.Context
import android.content.res.Configuration
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.format.DateFormat
import android.view.View
import android.view.WindowManager
import android.widget.ImageView
import android.widget.TextView
import java.util.Date

class CrewScreen : Activity() {
    private val main = Handler(Looper.getMainLooper())
    private var alarm: CrewAlarm? = null
    /** the ring and the sign-in of what stands here: a press is for nothing else */
    private var ring: CrewRinging? = null
    private var member = ""
    private var other: CrewAlarm? = null
    /** the alarm whose answer the member wants to change: its buttons are back */
    private var changes: String? = null
    /** the screen went off or another page came, and nobody touched this one since */
    private var left = false

    /** The big words have their place on every phone: larger than this they push each other off the screen. */
    override fun attachBaseContext(base: Context) {
        val now = base.resources.configuration
        super.attachBaseContext(if (now.fontScale <= MOST_SCALE) base else base.createConfigurationContext(Configuration(now).apply { fontScale = MOST_SCALE }))
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(true); setTurnScreenOn(true) }
        else @Suppress("DEPRECATION") window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        setContentView(R.layout.crew_alarm)
        findViewById<View>(R.id.crew_coming).setOnClickListener { answer(CrewStore.COMING) }
        findViewById<View>(R.id.crew_not_coming).setOnClickListener { answer(CrewStore.NOT_COMING) }
        findViewById<View>(R.id.crew_quiet).setOnClickListener { ring?.let { CrewAlarms.quiet(this, it.token) } }
        findViewById<View>(R.id.crew_more).setOnClickListener { other?.let { alarm = it; draw() } }
        findViewById<View>(R.id.crew_app).setOnClickListener { app() }
        findViewById<View>(R.id.crew_change).setOnClickListener { changes = alarm?.id; draw() }
        shown = this
        draw()
    }

    /**
     * ⚠️ An alarm that waits for an answer stays with its buttons where it is, so that no press is for the wrong one. The other one, also
     * when it rings, is a line above that opens it, and has its turn after this one. On a dark phone nobody presses: see [rings].
     */
    private fun draw() {
        val ring = CrewStore.ringing(this)
        val before = alarm?.let { if (it.id.isEmpty()) it else CrewStore.alarm(this, it.id) }
        val stays = before?.takeIf { it.id.isNotEmpty() && (it.given != null || open().any { one -> one.id == it.id }) }
        val now = stays ?: ring?.let { CrewAlarms.shown(this, it) } ?: before ?: return finish()
        val rings = ring?.id == now.id
        val locked = getSystemService(KeyguardManager::class.java).isDeviceLocked
        alarm = now
        this.ring = ring
        member = CrewStore.device(this)
        val other = other(ring)
        this.other = other
        say(R.id.crew_more, other?.let { getString(R.string.crew_more, listOf(it.title, it.address).filter(String::isNotBlank).joinToString(", ")) }.orEmpty())
        say(R.id.crew_kind, getString(if (now.test) R.string.crew_test else R.string.crew_alarm))
        say(R.id.crew_group, if (locked) "" else now.group)
        clock.run()
        say(R.id.crew_title, now.title)
        say(R.id.crew_address, now.address)
        say(R.id.crew_text, if (now.test) getString(R.string.crew_test_text) else if (locked) "" else now.text)
        val done = (now.ended || now.given != null && changes != now.id) && !rings
        val waits = done && !now.test && !now.ended && CrewStore.waits(this, now.id)
        // on its way: amber right after the tap would look like a mistake
        val sends = if (waits) CrewStore.waitsSince(this, now.id)?.takeIf { it in 0 until SEND_MS } else null
        main.removeCallbacks(late)
        if (sends != null) main.postDelayed(late, SEND_MS - sends)
        say(R.id.crew_refused, if (now.refused && !done && !now.test) getString(R.string.crew_refused) else "")
        said(now, done, waits && sends == null)
        val open = !done && now.id.isNotEmpty()
        findViewById<TextView>(R.id.crew_coming).run {
            text = if (now.test) getString(R.string.crew_heard) else getText(R.string.crew_coming_long)
            visibility = if (open) View.VISIBLE else View.GONE
        }
        findViewById<View>(R.id.crew_not_coming).visibility = if (open && !now.test) View.VISIBLE else View.GONE
        // the word is said: time to read it, then the next one, or the phone goes dark again
        main.removeCallbacks(next)
        if (done) main.postDelayed(next, if (ring != null) SHORT_MS else READ_MS)
        // «Gehört» ends the ring of a test as well
        findViewById<View>(R.id.crew_quiet).visibility = if (ring != null && !(rings && now.test)) View.VISIBLE else View.GONE
        // after the ring the phone goes dark as usual
        if (ring != null) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }
    /** The answer fills the screen in its own colour, to be read from the bedside without glasses. */
    private fun said(now: CrewAlarm, done: Boolean, waits: Boolean) {
        val comes = now.given == CrewStore.COMING && !now.ended && !now.test
        for (id in listOf(R.id.crew_top, R.id.crew_words)) findViewById<View>(id).visibility = if (done) View.GONE else View.VISIBLE
        findViewById<View>(R.id.crew_done).visibility = if (done) View.VISIBLE else View.GONE
        findViewById<View>(R.id.crew_change).visibility = if (done && !now.test && !now.ended) View.VISIBLE else View.GONE
        val back = getColor(if (!done) R.color.crew_back else if (waits) R.color.crew_waits else if (comes) R.color.crew_go else R.color.crew_button)
        val ink = getColor(if (waits) R.color.crew_back else R.color.crew_text)
        findViewById<View>(R.id.crew_page).setBackgroundColor(back)
        // from Android 15 on the page itself lies behind the bars
        @Suppress("DEPRECATION") window.run { statusBarColor = back; navigationBarColor = back }
        say(R.id.crew_said, if (!done) "" else if (now.test) getString(R.string.crew_heard) else if (now.ended) getString(R.string.crew_ended) else getString(CrewAlarms.said(now, waits)))
        say(R.id.crew_said_what, if (now.test) getString(R.string.crew_test_text) else if (now.ended || comes) listOf(now.title, now.address).filter(String::isNotBlank).joinToString("\n") else if (waits) "" else getString(R.string.crew_nothing_to_do))
        findViewById<ImageView>(R.id.crew_sign).run {
            setImageResource(if (now.given == CrewStore.NOT_COMING && !now.ended) R.drawable.crew_no else R.drawable.crew_yes)
            setColorFilter(ink)
        }
        for (id in listOf(R.id.crew_said, R.id.crew_said_what, R.id.crew_more)) findViewById<TextView>(id).setTextColor(ink)
        for (id in listOf(R.id.crew_quiet, R.id.crew_change, R.id.crew_app)) findViewById<TextView>(id).run { setTextColor(ink); setBackgroundResource(if (done) R.drawable.crew_shade else R.drawable.crew_plain) }
    }
    /** How long ago it was: the clock of the locked phone says what time it is. */
    private val clock = object : Runnable {
        override fun run() {
            main.removeCallbacks(this)
            val at = alarm?.receivedAt ?: return
            val minutes = ((System.currentTimeMillis() - at) / 60_000).toInt()
            say(R.id.crew_time, when (minutes) {
                0 -> getString(R.string.crew_since_now)
                in 1..59 -> resources.getQuantityString(R.plurals.crew_since, minutes, minutes)
                else -> DateFormat.getTimeFormat(this@CrewScreen).format(Date(at))
            })
            main.postDelayed(this, 10_000)
        }
    }
    private fun answered() = changes == null && alarm?.takeIf { it.id.isNotEmpty() }?.let { CrewStore.alarm(this, it.id) }?.given != null
    private fun open() = CrewStore.open(this, System.currentTimeMillis())
    /** The one that rings before one that only waits. */
    private fun other(ring: CrewRinging?) = (listOfNotNull(ring?.let { CrewAlarms.shown(this, it) }) + open()).firstOrNull { it.id != alarm?.id }
    private val late = Runnable { draw() }
    private val next = Runnable {
        alarm = other(CrewStore.ringing(this))
        if (alarm == null) finish() else draw()
    }
    /** Back on top, for example after the unlocking. */
    override fun onWindowFocusChanged(there: Boolean) { super.onWindowFocusChanged(there); if (there && !isFinishing) draw() }
    private fun say(id: Int, text: String) = findViewById<TextView>(id).run { this.text = text; visibility = if (text.isBlank()) View.GONE else View.VISIBLE }

    private fun answer(answer: String) {
        val alarm = alarm ?: return
        changes = null
        if (CrewAlarms.answer(this, alarm.id, answer, member, heard = alarm.test, rev = alarm.rev) != null) CrewSync.now(this)
    }

    private fun app() {
        val id = alarm?.id ?: return
        // the general alarm has no id: only its own ring ends, another alarm can ring until the phone is unlocked
        val own = ring?.takeIf { it.id == id }
        val go = { if (id.isEmpty()) own?.let { CrewAlarms.quiet(this, it.token) } else CrewAlarms.looked(this, id); startActivity(CrewAlarms.openIntent(this, id)); finish() }
        val lock = getSystemService(KeyguardManager::class.java)
        if (Build.VERSION.SDK_INT < 26 || !lock.isKeyguardLocked) go()
        else lock.requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() { override fun onDismissSucceeded() { go() } })
    }

    override fun onStop() { super.onStop(); left = true }
    override fun onUserInteraction() { left = false }

    override fun onDestroy() {
        super.onDestroy()
        main.removeCallbacksAndMessages(null)
        if (shown === this) shown = null
    }

    companion object {
        private const val MOST_SCALE = 1.3f
        /** time to read the answer, or to change it */
        private const val READ_MS = 10_000L
        /** the same while another alarm rings */
        private const val SHORT_MS = 2_000L
        /** an answer usually needs less to reach the station */
        private const val SEND_MS = 3_000L
        private var shown: CrewScreen? = null
        /** A ring begins. Whoever it wakes sees the alarm that rings, not an older one on the [dark] phone, or one that has its answer. */
        fun rings(dark: Boolean) {
            shown?.let { it.runOnUiThread { if (!it.isFinishing) { if (dark || it.left || it.answered()) { it.alarm = null; it.changes = null }; it.draw() } } }
        }
        /** Something about the alarms changed. */
        fun renew() { shown?.let { it.runOnUiThread { if (!it.isFinishing) it.draw() } } }
    }
}
