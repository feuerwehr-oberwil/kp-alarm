// Taps and buttons of the alarm's notices. iOS wants the delegate before the app has finished to start, because a button on
// the lock screen starts it without a page.
import UserNotifications

final class CrewNotices: NSObject, UNUserNotificationCenterDelegate {
    static let shared = CrewNotices()
    /// iOS can report the tap that started the app twice (SceneDelegate, and here)
    private var told: Date?

    func start() {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        // no option: neither unlocks the phone nor opens the app
        let actions = [UNNotificationAction(identifier: "coming", title: "Ich komme"), UNNotificationAction(identifier: "not_coming", title: "Ich komme nicht")]
        // «Gehört» goes to the station as «coming», like the page's
        let heard = [UNNotificationAction(identifier: "coming", title: "Gehört")]
        center.setNotificationCategories(Set([(CrewAlarm.category, actions), (CrewAlarm.testCategory, heard)].map {
            UNNotificationCategory(identifier: $0, actions: $1, intentIdentifiers: [], hiddenPreviewsBodyPlaceholder: "Adresse nach dem Entsperren", options: [.hiddenPreviewsShowTitle])
        }))
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        guard let push = CrewPush(notification.request.content.userInfo) else { return done([]) }
        if Self.ours(notification), push.kind != .message { CrewPhone.arrived(push.id, push.rev) }
        // in the open app too: it can lie on the table with another page in front
        done([.banner, .list, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse, withCompletionHandler done: @escaping () -> Void) {
        guard CrewBox.answers.contains(response.actionIdentifier), let push = CrewPush(response.notification.request.content.userInfo) else {
            tapped(response)
            return done()
        }
        // ⚠️ on the disk at once, before anything that can wait: iOS slows an app that nobody sees down to almost nothing some
        // tenths of a second after it hands this over, and may end it at any moment
        let answer = response.actionIdentifier, member = response.notification.request.content.userInfo[CrewAlarm.member] as? String ?? ""
        guard CrewPhone.keep(push.id, answer, at: Date(), member: member) else { return done() }
        Task {
            await CrewPhone.kept(push.id, answer)
            done()
        }
    }

    /// The key of the sign-in that runs now opened it (Notify).
    private static func ours(_ notice: UNNotification) -> Bool {
        let box = CrewBox.shared
        return box.active && notice.request.content.userInfo[CrewAlarm.member] as? String == box.member
    }

    func tapped(_ response: UNNotificationResponse) {
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier, let push = CrewPush(response.notification.request.content.userInfo) else { return }
        DispatchQueue.main.async {
            guard self.told != response.notification.date else { return }
            self.told = response.notification.date
            // without the member's mark the tap opens the app and nothing else
            if Self.ours(response.notification) { CrewPhone.tapped(push, page: response.notification.request.content.userInfo[CrewAlarm.page] as? String) }
        }
    }

    /// Takes the notices of an alarm away, and the tone with them.
    static func remove(_ alarm: String) {
        let center = UNUserNotificationCenter.current()
        center.getDeliveredNotifications { shown in
            center.removeDeliveredNotifications(withIdentifiers: shown.filter { CrewPush($0.request.content.userInfo)?.id == alarm }.map(\.request.identifier))
        }
    }
    /// The station ended the sign-in while nobody looked at the app: one silent notice, until the app is open.
    static func signedOut() {
        let notice = UNMutableNotificationContent()
        notice.title = "\(Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "") klingelt hier nicht mehr"
        notice.body = "Bitte neu anmelden"
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: out, content: notice, trigger: nil))
    }
    static func signedOutSeen() { UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [out]) }
    private static let out = "crew.out"

    static func clear() {
        let center = UNUserNotificationCenter.current()
        center.getDeliveredNotifications { shown in
            center.removeDeliveredNotifications(withIdentifiers: shown.filter { CrewPush($0.request.content.userInfo) != nil }.map(\.request.identifier))
        }
    }
}
