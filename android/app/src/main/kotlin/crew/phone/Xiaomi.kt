// Xiaomi phones have a switch of their own for a page over the lock screen. It is off for a new app and Android's
// own questions do not know it: the alarm rings, but the screen stays dark.
package crew.phone

import android.app.AppOpsManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Process

object Xiaomi {
    /** «Anzeige auf dem Sperrbildschirm» in Xiaomi's list of app operations */
    private const val OVER_LOCK = 10020
    val here get() = Build.MANUFACTURER.equals("Xiaomi", ignoreCase = true)

    /** True on every other phone, and where the phone does not tell: nobody can then put it right. */
    fun overLock(context: Context) = !here || runCatching {
        AppOpsManager::class.java.getMethod("checkOpNoThrow", Int::class.java, Int::class.java, String::class.java)
            .invoke(context.getSystemService(AppOpsManager::class.java), OVER_LOCK, Process.myUid(), context.packageName) == AppOpsManager.MODE_ALLOWED
    }.getOrDefault(true)

    /** The app's page «Andere Berechtigungen», which holds that switch. */
    fun permissions(context: Context): Intent = Intent("miui.intent.action.APP_PERM_EDITOR").putExtra("extra_pkgname", context.packageName)
}
