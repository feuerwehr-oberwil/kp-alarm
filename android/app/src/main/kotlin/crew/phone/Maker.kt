// What Xiaomi and Samsung have beside Android's own switches.
package crew.phone

import android.app.AppOpsManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Process

/** The maker's own list of the apps that may start and run while nobody uses them. ⚠️ No app can read whether it is on that list. */
object Maker {
    val samsung get() = Build.MANUFACTURER.equals("samsung", ignoreCase = true)
    /** The ways to that list, the best one first. */
    fun lists(): List<Intent> = when {
        // «Apps nie automatisch in Stand-by», Samsung's documented way (developer.samsung.com/mobile/app-management.html)
        samsung -> listOf(Intent("com.samsung.android.sm.ACTION_OPEN_CHECKABLE_LISTACTIVITY").setPackage("com.samsung.android.lool").putExtra("activity_type", 2))
        // «Autostart»
        Xiaomi.here -> listOf(Intent().setComponent(ComponentName("com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity")), Intent("miui.intent.action.OP_AUTO_START"))
        else -> emptyList()
    }
}

/** Its switch for a page over the lock screen is off for a new app, and Android's own questions do not know it: the alarm rings, but the
 *  screen stays dark. */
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
