package crew.phone

import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.webkit.WebView
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadows.ShadowNetworkCapabilities

@RunWith(RobolectricTestRunner::class)
class StationTest {
    @Test fun `a left station is gone at once and the next one waits for the clean-up`() {
        val app = RuntimeEnvironment.getApplication()
        StationAddress.save(app, "https://alarm.example.ch", "Musterdorf")
        StationAddress.leave(app)
        // also if the app is killed here
        assertNull(StationAddress.chosen(app))
        assertNull(StationAddress.name(app))
        assertFalse(StationWipe.finished(app))
        StationAddress.left(app)
        assertTrue(StationWipe.finished(app))
    }

    @Test fun `killed while it leaves, the member is still gone at the next start, and nothing rings before it`() {
        val app = RuntimeEnvironment.getApplication()
        app.getSharedPreferences("crew", 0).edit().putString("device", "d").commit()
        StationAddress.save(app, "https://alarm.example.ch", "Musterdorf")
        assertTrue(CrewStore.active(app))
        StationAddress.leave(app)
        assertFalse(CrewStore.active(app))
        StationWipe.start(app, WebView(app))
        assertEquals("", CrewStore.device(app))
    }

    @Test fun `a new station gets a push address only once the old one is gone, also after a start without a network`() {
        val app = RuntimeEnvironment.getApplication()
        val before = PushToken.delete to PushToken.ask
        var end: ((Boolean) -> Unit)? = null
        val given = mutableListOf<String?>()
        PushToken.delete = { end = it }
        PushToken.ask = { it("new") }
        val net = shadowOf(app.getSystemService(ConnectivityManager::class.java))
        net.setDefaultNetworkActive(false)
        net.setNetworkCapabilities(app.getSystemService(ConnectivityManager::class.java).activeNetwork, null)
        PushToken.forget(app)
        PushToken.current(app) { given += it }
        assertEquals("no network: not the old one", listOf<String?>(null), given)
        val online = ShadowNetworkCapabilities.newInstance().also { shadowOf(it).run { addCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED); addTransportType(NetworkCapabilities.TRANSPORT_WIFI) } }
        net.setNetworkCapabilities(app.getSystemService(ConnectivityManager::class.java).activeNetwork, online)
        PushToken.current(app) { given += it }
        assertEquals(1, given.size)
        end!!(true)
        assertEquals(listOf(null, "new"), given)
        // a build without Firebase has none, and nothing to end
        PushToken.delete = { throw IllegalStateException() }
        PushToken.ask = { throw IllegalStateException() }
        PushToken.forget(app)
        PushToken.current(app) { given += it }
        assertEquals("", given.last())
        PushToken.delete = before.first
        PushToken.ask = before.second
    }

    @Test fun `another server on the station's host opens outside the app`() {
        val o = "https://alarm.example.ch:8443"
        listOf("https://alarm.example.ch/", "https://alarm.example.ch:9000/x", "http://alarm.example.ch:8443/", "https://ALARM.example.ch:9000/")
            .forEach { assertTrue(it, StationRoutes.neighbour(o, it)) }
        // the app's own page, and what Capacitor decides
        listOf("$o/", "$o/api/media/1", "https://www.example.ch/", "blob:$o/1", "tel:118").forEach { assertFalse(it, StationRoutes.neighbour(o, it)) }
    }

    @Test fun `a server that starts gets 45 seconds to wake`() {
        var now = 0L
        var asked = 0
        val answer = whileItWakes({ now }, { now += it }) { if (++asked < 4) throw Asleep() else "Musterdorf" }
        assertEquals("Musterdorf", answer)
        assertEquals(9_000L, now)
        now = 0
        assertThrows(Asleep::class.java) { whileItWakes({ now }, { now += it }) { throw Asleep() } }
        assertEquals(45_000L, now)
        // any other answer counts at once
        assertThrows(IllegalStateException::class.java) { whileItWakes({ now }, { fail() }) { error("another server") } }
    }

    @Test fun `a station is an https origin and nothing else`() {
        assertEquals("https://alarm.example.ch", StationAddress.origin(" https://Alarm.Example.ch/ "))
        assertEquals("https://alarm.example.ch", StationAddress.origin("https://alarm.example.ch:443"))
        assertEquals("https://alarm.example.ch:8473", StationAddress.origin("https://alarm.example.ch:8473"))
        listOf("", "alarm.example.ch", "http://alarm.example.ch", "https://alarm.example.ch/x", "https://alarm.example.ch?a", "https://alarm.example.ch#a",
            "https://user@alarm.example.ch", "https://localhost", "https://a.localhost", "file:///data/x", "javascript:alert(1)", "https://")
            .forEach { assertNull(it, StationAddress.origin(it, false)); assertNull(it, StationAddress.origin(it, true)) }
        assertNull(StationAddress.origin("http://localhost:8100", false))
        assertEquals("a debug build on an emulator", "http://localhost:8100", StationAddress.origin("http://localhost:8100", true))
    }

    @Test fun `a personal link given with the station opens once, and only a page of the app`() {
        StationStart.at("/crew#abcdefghijklmnopqrstuvwxyz")
        assertEquals("/crew#abcdefghijklmnopqrstuvwxyz", StationStart.take())
        assertNull(StationStart.take())
        listOf(null, "", "crew", "/", "/karte", "/crew/../api/crew/me", "/crew?x=1#a", "/crewx", "/%2e%2e/api", "/crew#a/../b", ".evil.example/", "@evil.example/")
            .forEach { StationStart.at(it); assertNull(it, StationStart.take()) }
    }

    @Test fun `the link of the browser reaches the page once, and leaves the intent`() {
        val app = RuntimeEnvironment.getApplication()
        val link = "https://alarm.example.ch/crew#${"Ab3-_".repeat(8)}"
        fun intent(scheme: String = app.packageName, host: String = "join") = Intent(Intent.ACTION_VIEW, Uri.parse("$scheme://$host?link=${Uri.encode(link)}"))
        val given = intent()
        assertTrue(OpenLink.keep(app, given))
        assertNull(given.data)
        assertEquals(link, OpenLink.take())
        assertNull(OpenLink.take())
        for (other in listOf(intent("https"), intent(host = "other"), Intent(Intent.ACTION_MAIN), CrewAlarms.openIntent(app, ""),
            intent().addFlags(Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY))) assertFalse("$other", OpenLink.keep(app, other))
        assertNull(OpenLink.take())
    }

    @Test fun `the network answers the api of the station and nothing else of it`() {
        fun source(url: String, document: Boolean = false, origin: String = "https://alarm.example.ch") = StationRoutes.source(origin, url, document)
        val o = "https://alarm.example.ch"
        assertEquals(Source.NETWORK, source("$o/api/config"))
        assertEquals(Source.NETWORK, source("$o/api/crew/me?x=1"))
        assertEquals(Source.SHELL, source(o, document = true))
        assertEquals(Source.SHELL, source("$o/?x=1", document = true))
        assertEquals(Source.SHELL, source("$o/crew", document = true))
        assertEquals(Source.FILE, source("$o/assets/index-abc.js"))
        assertEquals(Source.FILE, source("$o/licenses.txt?a=/api/b"))
        assertEquals(Source.SHELL, source("$o/apiary"))
        // a document of the API would run at the page's origin
        assertEquals(Source.REFUSED, source("$o/api/media/1", document = true))
        assertEquals(Source.CAPACITOR, source("$o/_capacitor_file_/data/x.pdf"))
        // other servers are the network's, also those that only look alike
        listOf("https://alarm.example.ch.evil.ch/api/x", "https://alarm.example.ch:444/x", "http://alarm.example.ch/x", "https://wmts.geo.admin.ch/1.png")
            .forEach { assertEquals(it, Source.NETWORK, source(it)) }
        // no station chosen: nothing leaves the device
        assertEquals(Source.REFUSED, source("https://localhost/api/config", origin = StationAddress.NONE))
    }
}
