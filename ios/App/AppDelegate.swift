import Capacitor
import UIKit

@main
class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        CrewPhone.launched()
        return true
    }

    // The alarm's address and transfers. Firebase takes nothing by itself (Config/App-Info.plist).
    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken token: Data) { CrewPhone.apple(token) }
    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) { CrewPhone.apple(nil) }
    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String, completionHandler: @escaping () -> Void) {
        CrewSender.shared.woken(identifier, completionHandler)
    }
}

class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        if let tap = options.notificationResponse { CrewNotices.shared.tapped(tap) }
    }

    /// The page only comes once somebody looks at the app. ⚠️ iOS also starts it unseen, for a button on the lock screen or
    /// the area, and loading a page there would hold up the answer.
    func sceneWillEnterForeground(_ scene: UIScene) {
        guard window == nil, let scene = scene as? UIWindowScene else { return }
        window = UIWindow(windowScene: scene)
        window?.rootViewController = AppController()
        window?.makeKeyAndVisible()
    }
}
