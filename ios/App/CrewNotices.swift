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
            UNNotificationCategory(identifier: $0, actions: $1, intentIdentifiers: [], hiddenPreviewsBodyPlaceholder: "Tippen zum Antworten", options: [.hiddenPreviewsShowTitle])
        }))
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        guard let push = CrewPush(notification.request.content.userInfo) else { return done([]) }
        // the page says it itself
        if notification.request.identifier == Self.said(push.id) { return done([.list]) }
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
        let answer = response.actionIdentifier, r = push.r ?? 0, notice = response.notification.request.content
        let heard = notice.categoryIdentifier == CrewAlarm.testCategory
        guard CrewPhone.keep(push.id, answer, r: r, at: Date(), member: notice.userInfo[CrewAlarm.member] as? String ?? "", heard: heard, rev: push.rev) else {
            return heard ? done() : Self.sayLost(push.id, notice.userInfo, done)
        }
        // ⚠️ `done` only on the main thread: UIKit ends the app elsewhere
        Task { @MainActor in
            await CrewPhone.kept(push.id, answer, r: r)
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

    private static func said(_ alarm: String) -> String { "crew.said.\(alarm)" }
    /// The phone could not keep the answer (it is full, or somebody else is signed in): the member believes that they answered.
    private static func sayLost(_ alarm: String, _ of: [AnyHashable: Any], _ done: @escaping () -> Void) {
        let notice = UNMutableNotificationContent()
        (notice.title, notice.body, notice.threadIdentifier) = ("Antwort nicht gespeichert", "Öffne die App und antworte dort.", alarm)
        // the marks of the ring that it is about: a sign-out takes it away, and a tap opens the alarm
        notice.userInfo = of
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: said(alarm), content: notice, trigger: nil)) { _ in DispatchQueue.main.async(execute: done) }
    }
    /// The member's answer as a silent notice with the same buttons, in place of the alarm's own. The end of the alarm and a new ring take it
    /// away like those (Notify). Only files and one word to iOS, so it can follow the answer at once.
    static func say(_ alarm: String, _ r: Int, _ box: CrewBox) {
        guard let kept = box.alarm(alarm), let title = kept.said(box.answer(alarm)) else { return }
        let notice = UNMutableNotificationContent()
        (notice.title, notice.body) = (title, [kept.text.title, kept.text.address].filter { !$0.isEmpty }.joined(separator: "\n"))
        (notice.categoryIdentifier, notice.threadIdentifier, notice.interruptionLevel) = (CrewAlarm.category, alarm, .passive)
        notice.userInfo = ["v": "1", "id": alarm, "rev": "\(kept.rev)", "r": "\(min(r, kept.newest))", "k": CrewPush.Kind.alarm.rawValue, CrewAlarm.member: box.member]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: said(alarm), content: notice, trigger: nil))
    }
    /// The station has decided on the answer. One that somebody swiped away stays away.
    static func sayAgain(_ alarm: String, _ box: CrewBox) {
        UNUserNotificationCenter.current().getDeliveredNotifications { shown in
            guard let old = shown.first(where: { $0.request.identifier == said(alarm) }) else { return }
            say(alarm, CrewPush(old.request.content.userInfo)?.r ?? 0, box)
        }
    }

    /// Takes the notices of an alarm up to its ring `r` away, and the tone with them. What the member said stays.
    static func remove(_ alarm: String, _ r: Int) {
        let center = UNUserNotificationCenter.current()
        center.getDeliveredNotifications { shown in
            center.removeDeliveredNotifications(withIdentifiers: shown.filter { CrewPush($0.request.content.userInfo).map { $0.id == alarm && $0.answered(r) } ?? false && $0.request.identifier != said(alarm) }.map(\.request.identifier))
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
