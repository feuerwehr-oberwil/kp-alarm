// Small helpers for streams and threads.
package crew.phone

import android.content.Context
import androidx.core.content.ContextCompat
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/** For answers of a server. Capacitor runs all plugins on one thread, and an alarm must not wait there. */
val background: ExecutorService = Executors.newCachedThreadPool()

/** A longer stream fails, so nothing foreign fills the phone. */
fun InputStream.readUpTo(limit: Int): ByteArray {
    val all = ByteArrayOutputStream()
    val part = ByteArray(16 * 1024)
    while (true) {
        val count = read(part)
        if (count < 0) return all.toByteArray()
        if (all.size() + count > limit) throw IOException("More than $limit bytes")
        all.write(part, 0, count)
    }
}

/** The files the page shared or opened. The web view's own cache is not the app's to touch. Whether all is gone. */
fun Context.clearCache() = cacheDir.listFiles().orEmpty().filterNot { it.name.contains("webview", ignoreCase = true) }.map { it.deleteRecursively() }.all { it }

fun Context.mainExecutorCompat() = ContextCompat.getMainExecutor(this)
