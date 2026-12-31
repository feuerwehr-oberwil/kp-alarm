// Every start of the app, whoever caused it: a tap, a push, a timer, or Android after it ended the app.
package crew.phone

import android.app.Application

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        // ⚠️ no fault of it may keep the app from starting
        runCatching { CrewAlarms.resume(this) }
    }
}
