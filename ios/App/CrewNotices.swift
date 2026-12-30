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
        guard let rest = answer(response) else {
            tapped(response)
            return done()
        }
        Task {
            await rest.value
            done()
        }
    }

    /// The tap or the button that started the app, as soon as iOS hands it over (SceneDelegate).
    func started(_ response: UNNotificationResponse) { if answer(response) == nil { tapped(response) } }

    private var said: (press: String, rest: Task<Void, Never>)?
    /// Keeps the answer of a button; what follows until the station has it, nil = no such button. ⚠️ On the disk at once, before anything
    /// that can wait: iOS lets a start of the app that nobody sees run slowly, and may end it at any moment.
    private func answer(_ response: UNNotificationResponse) -> Task<Void, Never>? {
        let notice = response.notification.request, answer = response.actionIdentifier
        guard CrewBox.answers.contains(answer), let push = CrewPush(notice.content.userInfo) else { return nil }
        let press = "\(notice.identifier) \(response.notification.date) \(answer)"
        if let said, said.press == press { return said.rest }
        let good = CrewPhone.keep(push.id, answer, at: Date(), member: notice.content.userInfo[CrewAlarm.member] as? String ?? "")
        let rest = Task { if good { await CrewPhone.kept(push.id, answer) } }
        said = (press, rest)
        return rest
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
