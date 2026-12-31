// The station the app belongs to, and how its page runs.
//
// The page's address IS the station's (https://<station>/), but every file of the page comes out
// of this app: StationFiles answers the web view's requests itself, and only «/api/…» goes over the
// network. So the login is the browser's, unchanged: the station's own cookies in the web view, its
// real origin on every request, one origin for page and API. The station's server never supplies
// code or a document to this page, which is what keeps the native plugins out of its reach: a
// document is refused here, a script by the page's policy (web/scripts/phone-app.ts).
//
// Without a station the page runs at https://localhost and shows the choice (web/src/native/StationDoor.tsx).
package crew.phone

import android.content.Context
import android.content.Intent
import android.content.res.AssetManager
import android.net.Uri
import android.os.SystemClock
import android.webkit.CookieManager
import android.webkit.MimeTypeMap
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebStorage
import android.webkit.WebView
import androidx.core.app.NotificationManagerCompat
import androidx.webkit.WebStorageCompat
import androidx.webkit.WebViewFeature
import com.getcapacitor.Bridge
import com.getcapacitor.BridgeWebViewClient
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import java.io.ByteArrayInputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.json.JSONException
import org.json.JSONObject

object StationAddress {
    const val NONE = "https://localhost"
    private fun prefs(context: Context) = context.getSharedPreferences("station", Context.MODE_PRIVATE)

    /** Null also while the app still clears away the station it left (StationWipe). */
    fun chosen(context: Context): String? = prefs(context).getString("url", null)
    fun name(context: Context): String? = prefs(context).getString("name", null)
    fun save(context: Context, url: String?, name: String?) =
        prefs(context).edit().putString("url", url).putString("name", name).commit()
    /** From here on no station is chosen, whatever happens to the app before the data is gone. */
    fun leave(context: Context) = prefs(context).edit().clear().putBoolean("leaving", true).commit()
    fun leaving(context: Context) = prefs(context).getBoolean("leaving", false)
    fun left(context: Context) = prefs(context).edit().remove("leaving").commit()

    /** An HTTPS origin and nothing else: no path, user, query or fragment. Null for anything else. [local]: also a server on this
     *  machine without HTTPS, for a debug build on an emulator. */
    fun origin(text: String, local: Boolean = BuildConfig.DEBUG): String? {
        val uri = runCatching { URI(text.trim()) }.getOrNull() ?: return null
        val host = uri.host?.lowercase(Locale.ROOT) ?: return null
        val plain = uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null && uri.rawPath.orEmpty() in listOf("", "/")
        if (local && plain && uri.scheme == "http" && host == "localhost") return "http://localhost:${uri.port}"
        if (!uri.scheme.equals("https", true) || !plain || !host.contains('.') || host.endsWith(".localhost")) return null
        return "https://$host" + if (uri.port in listOf(-1, 443)) "" else ":${uri.port}"
    }
}

/**
 * Where the next page starts, once: a member's personal link given at the choice of the station (`/crew#…`).
 * ⚠️ The link is a sign-in, so it stays in memory: an app that dies in between starts at «/».
 */
object StationStart {
    private var next: String? = null
    @Synchronized fun at(path: String?) { next = path?.takeIf(LINK::matches) }
    private val LINK = Regex("/crew(#[\\w-]*)?")
    @Synchronized fun take(): String? = next.also { next = null }
}

/**
 * The personal link that «In der App anmelden» in the browser opened this app with, for the page to take once
 * (web/src/native/openLink.ts). ⚠️ The link is a sign-in, so it stays in memory and leaves the intent, which Android keeps. Every page and
 * app can send one: the page asks before it signs anybody in.
 */
object OpenLink {
    private var next: String? = null
    /** Whether [intent] brought one. */
    @Synchronized fun keep(context: Context, intent: Intent): Boolean {
        val uri = intent.data?.takeIf { it.isHierarchical && it.scheme == context.packageName && it.host == "join" } ?: return false
        intent.data = null
        // opened again from the list of apps: Android sends the old one once more
        if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return false
        next = uri.getQueryParameter("link")?.takeIf { it.length <= 2_000 } ?: return false
        return true
    }
    @Synchronized fun take(): String? = next.also { next = null }
}

/** Who answers a request of the page. */
enum class Source { NETWORK, CAPACITOR, SHELL, FILE, REFUSED }

object StationRoutes {
    /** Another server on the station's host. Capacitor does not compare the port and would open it in the app. */
    fun neighbour(origin: String, url: String) = source(origin, url, true) == Source.NETWORK && Uri.parse(url).let {
        it.scheme in listOf("http", "https") && it.host.equals(Uri.parse(origin).host, true)
    }

    /**
     * [document]: the page itself or a frame would show the answer. The station's API never does
     * that here: a document from the network would run at the page's own origin.
     */
    fun source(origin: String, url: String, document: Boolean): Source {
        if (url != origin && !url.startsWith("$origin/")) return Source.NETWORK
        val path = url.removePrefix(origin).substringBefore('#').substringBefore('?')
        return when {
            path.startsWith("/_capacitor_") -> Source.CAPACITOR
            path == "/api" || path.startsWith("/api/") ->
                if (document || origin == StationAddress.NONE) Source.REFUSED else Source.NETWORK
            path.substringAfterLast('/').contains('.') -> Source.FILE
            else -> Source.SHELL
        }
    }
}

/** Answers for one page: the files in assets/public, at the station's address. [goodbye]: the phone takes over a sign-out (Goodbye.kt). */
class StationFiles(private val assets: AssetManager, private val origin: String, private val goodbye: () -> Boolean = { false },
                   private val capacitor: (WebResourceRequest) -> WebResourceResponse?) {
    fun answer(request: WebResourceRequest): WebResourceResponse? {
        if (request.method == "DELETE" && request.url.toString() == "$origin/api/crew/session" && goodbye()) return nothing(204, "No Content")
        val document = request.isForMainFrame || request.requestHeaders.orEmpty().keys.any { it.equals("Upgrade-Insecure-Requests", true) }
        return when (StationRoutes.source(origin, request.url.toString(), document)) {
            Source.NETWORK -> null
            // what Capacitor does not know must not reach the station either
            Source.CAPACITOR -> capacitor(request) ?: nothing(404, "Not Found")
            Source.SHELL -> file("index.html")
            Source.FILE -> file(request.url.path.orEmpty().trimStart('/'))
            Source.REFUSED -> nothing(403, "Forbidden")
        }
    }

    private fun file(path: String): WebResourceResponse {
        var stream = try { assets.open("public/$path") } catch (_: IOException) { return nothing(404, "Not Found") }
        // the policy in the page names the address it runs at
        if (path == "index.html") stream = stream.use { it.readBytes().toString(Charsets.UTF_8) }.replace(ORIGIN, origin).byteInputStream()
        val type = mime(path)
        val text = type.startsWith("text/") || type == "application/json" || type == "application/manifest+json" || type == "image/svg+xml"
        val headers = mapOf("Cache-Control" to "no-cache", "X-Content-Type-Options" to "nosniff", "Referrer-Policy" to "strict-origin-when-cross-origin")
        return WebResourceResponse(type, if (text) "UTF-8" else null, 200, "OK", headers, stream)
    }

    private companion object { const val ORIGIN = "https://station.invalid" }

    private fun nothing(status: Int, reason: String) = WebResourceResponse(
        "text/plain", "UTF-8", status, reason,
        mapOf("Cache-Control" to "no-store", "Content-Security-Policy" to "sandbox; frame-ancestors 'none'"), ByteArrayInputStream(ByteArray(0)),
    )

    /** The platform's table has gaps on old versions, and a script with a wrong type does not run. */
    private fun mime(path: String) = when (val ending = path.substringAfterLast('.').lowercase(Locale.ROOT)) {
        "html" -> "text/html"
        "js", "mjs" -> "text/javascript"
        "css" -> "text/css"
        "json" -> "application/json"
        "webmanifest" -> "application/manifest+json"
        "wasm" -> "application/wasm"
        "svg" -> "image/svg+xml"
        "woff2" -> "font/woff2"
        else -> MimeTypeMap.getSingleton().getMimeTypeFromExtension(ending) ?: "application/octet-stream"
    }
}

class StationWebViewClient(
    private val bridge: Bridge, private val origin: String, private val files: StationFiles,
    private val onGone: () -> Boolean, private val onPainted: () -> Unit,
) : BridgeWebViewClient(bridge) {
    override fun onPageCommitVisible(view: WebView, url: String) {
        super.onPageCommitVisible(view, url)
        onPainted()
    }

    override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest) = files.answer(request)

    /** The page's own process is gone: Android took its memory, or it crashed. Unanswered, Android ends the whole app. */
    override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail) =
        super.onRenderProcessGone(view, detail) || onGone()

    /** A link to an API answer would replace the app by an empty page. */
    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
        val url = request.url
        if (StationRoutes.source(origin, url.toString(), true) == Source.REFUSED) return true
        if (!StationRoutes.neighbour(origin, url.toString())) return bridge.launchIntent(url)
        runCatching { bridge.activity.startActivity(Intent(Intent.ACTION_VIEW, url)) }
        return true
    }
}

/** The way in and out for the page (web/src/native/station.ts). */
@CapacitorPlugin(name = "Station")
class Station : Plugin() {
    @PluginMethod fun current(call: PluginCall) = call.resolve(
        JSObject().put("url", StationAddress.chosen(context) ?: JSONObject.NULL).put("name", StationAddress.name(context) ?: JSONObject.NULL))

    /** Whether a server of this app answers at `url`. `take`: the app belongs to it from now on and starts there, at `path`. */
    @PluginMethod fun choose(call: PluginCall) {
        val url = StationAddress.origin(call.getString("url").orEmpty())
            ?: return call.resolve(JSObject().put("ok", false).put("reason", "address"))
        // not on the thread all plugins share: an answer can take a minute
        background.execute {
            val name = try { whileItWakes { stationName(url) } } catch (e: Exception) {
                val reason = if (e is JSONException || e is NotOurs) "other" else "unreachable"
                return@execute call.resolve(JSObject().put("ok", false).put("reason", reason))
            }
            if (call.getBoolean("take") == true) {
                // the way to another station leads through leave(), which clears the first one's data
                if (StationAddress.chosen(context).let { it != null && it != url } || !StationWipe.finished(context)) {
                    return@execute call.reject("Leave the station first")
                }
                StationAddress.save(context, url, name)
                StationStart.at(call.getString("path"))
                restart()
            }
            call.resolve(JSObject().put("ok", true).put("url", url).put("name", name ?: JSONObject.NULL))
        }
    }

    /** Drop everything of the station on this device: what the page does not use now, the rest at the
     *  restart (StationWipe). The app is at the choice again. */
    @PluginMethod fun leave(call: PluginCall) {
        StationAddress.leave(context)
        StationWipe.ownData(context)
        // the server left behind may still know this phone's push address
        PushToken.forget(context)
        call.resolve()
        restart()
    }

    @PluginMethod fun takeLink(call: PluginCall) = call.resolve(JSObject().put("link", OpenLink.take() ?: JSONObject.NULL))
    fun linked() = notifyListeners("link", JSObject())

    private class NotOurs : IOException()

    /** The station's public settings; a redirect is no answer. */
    private fun stationName(url: String): String? {
        val connection = URL("$url/api/config").openConnection() as HttpURLConnection
        try {
            connection.connectTimeout = 15_000
            connection.readTimeout = 45_000
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.setRequestProperty("Accept", "application/json")
            when (connection.responseCode) {
                200 -> Unit
                in 500..599 -> throw Asleep()
                else -> throw NotOurs()
            }
            val body = connection.inputStream.use { it.readUpTo(4_000_000) }
            return JSONObject(String(body, Charsets.UTF_8)).also { if (it.optString("app") != BuildConfig.SERVER) throw NotOurs() }.optString("name").ifBlank { null }
        } finally { connection.disconnect() }
    }

    private fun restart() = activity.runOnUiThread { activity.window.decorView.post { activity.recreate() } }
}

/** A server error: the station does not run yet, or its database does not. */
internal class Asleep : IOException()

/** Asks again every 3 s for 45 s: a server that just starts answers with an error of its own first. */
internal fun <T> whileItWakes(clock: () -> Long = SystemClock::elapsedRealtime, pause: (Long) -> Unit = Thread::sleep, ask: () -> T): T {
    val until = clock() + 45_000
    while (true) {
        try { return ask() } catch (e: Asleep) { if (clock() >= until) throw e }
        pause(3_000)
    }
}

/**
 * The second half of leaving a station, at the next start of the activity: the old page is gone, so
 * nothing holds its databases open or writes to them. A start that gets killed here does it again.
 */
object StationWipe {
    private var done = CountDownLatch(0)

    /** The member, the alarms, shared files and every notice. Whether all of it is gone; one that fails does not stop the others. */
    fun ownData(context: Context) = listOf(
        CrewPhone::clear, { NotificationManagerCompat.from(it).cancelAll(); true },
    ).map { runCatching { it(context) }.getOrDefault(false) }.all { it }

    /** On the main thread, once the web view exists. */
    fun start(context: Context, web: WebView) {
        if (!StationAddress.leaving(context)) return
        val latch = CountDownLatch(1).also { done = it }
        // `leave` did this, unless the app was killed in between; the web view's own cache goes with its data below
        val clean = ownData(context)
        // not clean: the next start does it again, and until then no station can be taken
        val gone = { if (clean) StationAddress.left(context); latch.countDown() }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DELETE_BROWSING_DATA)) {
            WebStorageCompat.deleteBrowsingData(WebStorage.getInstance(), context.mainExecutorCompat(), gone)
        } else {
            WebStorage.getInstance().deleteAllData()
            web.clearCache(true)
            CookieManager.getInstance().removeAllCookies { CookieManager.getInstance().flush(); gone() }
        }
    }

    /** Waits for it, on a background thread. */
    fun finished(context: Context) = done.await(20, TimeUnit.SECONDS) && !StationAddress.leaving(context)
}
