import BackgroundTasks
import Capacitor
import UIKit

@main
class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        CrewPhone.launched()
        CrewDaily.start()
        return true
    }

    // The alarm's address and transfers. Firebase takes nothing by itself (Config/App-Info.plist).
    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken token: Data) { CrewPhone.apple(token) }
    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) { CrewPhone.apple(nil) }
    /// The station asks how this phone is; nobody sees or hears it.
    func application(_ application: UIApplication, didReceiveRemoteNotification data: [AnyHashable: Any], fetchCompletionHandler done: @escaping (UIBackgroundFetchResult) -> Void) {
        guard CrewPush(data)?.kind == .check, CrewBox.shared.active else { return done(.noData) }
        Task { @MainActor in done(await CrewPhone.report() ? .newData : .failed) }
    }
    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String, completionHandler: @escaping () -> Void) {
        CrewSender.shared.woken(identifier, completionHandler)
    }
}

/// About once a day iOS starts the app for some seconds: the station then hears how this phone is, also when nobody opens the app.
/// ⚠️ iOS decides when, and never does it for an app that somebody closed by hand; then the station's own question is left.
@MainActor
enum CrewDaily {
    private static let id = "\(Bundle.main.bundleIdentifier ?? "").daily"

    /// Before the app has finished to start: iOS takes it only there.
    static func start() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: id, using: .main) { task in
            MainActor.assumeIsolated {
                running = task
                task.expirationHandler = { DispatchQueue.main.async { MainActor.assumeIsolated { end(false) } } }
                Task {
                    await plan()
                    end(await CrewPhone.report())
                }
            }
        }
        Task { await plan() }
    }
    private static var running: BGTask?
    /// Once for each.
    private static func end(_ good: Bool) {
        running?.setTaskCompleted(success: good)
        running = nil
    }
    /// The one that is planned stays: every start of the app would put it off.
    static func plan() async {
        guard CrewBox.shared.active, await !BGTaskScheduler.shared.pendingTaskRequests().contains(where: { $0.identifier == id }) else { return }
        let next = BGAppRefreshTaskRequest(identifier: id)
        next.earliestBeginDate = Date().addingTimeInterval(24 * 3600)
        try? BGTaskScheduler.shared.submit(next)
    }
}

class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        if let tap = options.notificationResponse { CrewNotices.shared.tapped(tap) }
        options.urlContexts.forEach { OpenLink.keep($0.url) }
    }
    func scene(_ scene: UIScene, openURLContexts links: Set<UIOpenURLContext>) { links.forEach { OpenLink.keep($0.url) } }

    /// The page only comes once somebody looks at the app. ⚠️ iOS also starts it unseen, for a button on the lock screen or
    /// the area, and loading a page there would hold up the answer.
    func sceneWillEnterForeground(_ scene: UIScene) {
        guard window == nil, let scene = scene as? UIWindowScene else { return }
        window = UIWindow(windowScene: scene)
        window?.rootViewController = AppController()
        window?.makeKeyAndVisible()
    }
}
