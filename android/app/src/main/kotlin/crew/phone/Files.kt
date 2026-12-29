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

fun Context.mainExecutorCompat() = ContextCompat.getMainExecutor(this)
