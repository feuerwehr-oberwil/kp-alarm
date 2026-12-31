package crew.phone

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import android.webkit.CookieManager
import androidx.appcompat.app.AlertDialog
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.lifecycle.Lifecycle
import androidx.webkit.WebViewCompat
import com.getcapacitor.BridgeActivity
import com.getcapacitor.CapConfig
import com.getcapacitor.ServerPath
import java.net.CookieHandler
import org.json.JSONObject

class MainActivity : BridgeActivity() {
    private val origin by lazy { StationAddress.chosen(this) ?: StationAddress.NONE }
    private var painted = false
    /** the page lost its process while nobody looked */
    private var gone = false
    companion object {
        private const val AGAIN_MS = 30_000L
        /** uptime when the page last lost its process */
        private var goneAt = 0L
    }

    override fun onCreate(state: Bundle?) {
        // Android's start picture stays until the page is painted. Without this the window is empty for
        // 2–3 s on a slow phone, black in dark mode. At most 5 s: the page has its own word for a stuck start.
        val until = SystemClock.uptimeMillis() + 5_000
        installSplashScreen().setKeepOnScreenCondition { !painted && SystemClock.uptimeMillis() < until }
        OpenLink.keep(this, intent)
        // Capacitor's own three are in assets/capacitor.plugins.json
        registerPlugin(Station::class.java)
        registerPlugin(CrewPhone::class.java)
        config = pageConfig()
        // ⚠️ Without a path Capacitor loads the page inside its constructor, before load() below has set
        // who answers: its own server then hands out the page with the placeholder address in its
        // policy, and no script runs. With a path it loads in a later turn of this thread.
        bridgeBuilder.setServerPath(ServerPath(ServerPath.PathType.ASSET_PATH, "public"))
        super.onCreate(state)
    }

    /** The page stands at the station's own address (Station.kt). «none»: Capacitor would log what the page and the phone say
     *  to each other. */
    private fun pageConfig(): CapConfig {
        val (scheme, host) = origin.split("://")
        val config = JSONObject()
            .put("server", JSONObject().put("hostname", host).put("androidScheme", scheme).put("appStartPath", StationStart.take()))
            .put("android", JSONObject().put("loggingBehavior", "none").put("minWebViewVersion", 111).put("webContentsDebuggingEnabled", BuildConfig.DEBUG))
        @Suppress("DEPRECATION") return CapConfig(assets, config)
    }

    /** Between the bridge and its first request (see onCreate). */
    override fun load() {
        super.load()
        // Capacitor puts every answer's cookies into the web view, for whatever host the answer names.
        // The probe of an unknown station must leave none behind.
        CookieHandler.setDefault(null)
        StationWipe.start(this, bridge.webView)
        // The place is asked for in one way only, CrewPhone.ask: before that the page says what it is for.
        bridge.webView.settings.setGeolocationEnabled(false)
        val files = StationFiles(assets, origin, { Goodbye.say(this, origin) }) { bridge.localServer.shouldInterceptRequest(it) }
        bridge.webViewClient = StationWebViewClient(bridge, origin, files, ::freshPage) { painted = true }
        if (!bridge.isMinimumWebViewInstalled) sayOld()
    }

    /** The page looks right from WebView 111 on (color-mix); an older one hides buttons. It says so at each start
     *  and never blocks: the alarm itself needs no page. */
    private fun sayOld() {
        val view = WebViewCompat.getCurrentWebViewPackage(this)?.packageName ?: "com.google.android.webview"
        AlertDialog.Builder(this).setTitle(R.string.old_view).setMessage(R.string.old_view_text)
            .setPositiveButton(R.string.old_view_update) { _, _ ->
                runCatching { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=$view"))) }
            }
            .setNegativeButton(R.string.old_view_later, null).show()
    }

    /** The page lost its process: start it again in a new web view. What it wrote is on the disk, as after
     *  a reload. False when that happens twice at once: a page that always crashes must not run in a circle.
     *  Behind the lock screen it waits for the person. */
    private fun freshPage(): Boolean {
        val now = SystemClock.uptimeMillis()
        val again = goneAt != 0L && now - goneAt < AGAIN_MS
        goneAt = now
        if (again) return false
        if (lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) recreate() else gone = true
        return true
    }

    override fun onStart() {
        super.onStart()
        if (gone) recreate()
    }

    /** The web view writes its cookies to the disk only every 30 s. Closed before that, the app would come
     *  back with the session it had before the login or its renewal, and the station refuses that one. */
    override fun onPause() {
        super.onPause()
        CookieManager.getInstance().flush()
    }

    override fun onNewIntent(intent: Intent) {
        val linked = OpenLink.keep(this, intent)
        super.onNewIntent(intent)
        setIntent(intent)
        if (linked) (bridge.getPlugin("Station")?.instance as? Station)?.linked()
    }
}
