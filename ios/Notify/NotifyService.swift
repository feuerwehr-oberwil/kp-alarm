// Every push of the crew alarm passes here before iOS shows it, also with the app closed: the text is
// opened with the phone's key, and the alarm gets its tone, its buttons and its words.
//
// ⚠️ Nothing here may make an alarm quiet by mistake. The tone comes first, before anything that can wait or
// fail; only then the phone looks for a reason to be quiet. If this extension crashes, iOS shows the push itself,
// a visible alarm with a tone.
import UserNotifications

final class NotifyService: UNNotificationServiceExtension {
    /// The build has Apple's permission for critical alerts (Config/base.xcconfig · CRITICAL_ALERTS).
    private static let critical = Bundle.main.object(forInfoDictionaryKey: "CriticalAlerts") as? String == "-critical"
    private let lock = NSLock()
    private var done: ((UNNotificationContent) -> Void)?
    private var best = UNMutableNotificationContent()
    /// the sign-in this push is shown for
    private var box: CrewBox?
    /// what the phone notes once iOS has the notice
    private var note: (() -> Void)?
    /// CrewBox · lock
    private var held: Int32?

    override func didReceive(_ request: UNNotificationRequest, withContentHandler handler: @escaping (UNNotificationContent) -> Void) {
        done = handler
        best = request.content.mutableCopy() as? UNMutableNotificationContent ?? best
        guard let push = CrewPush(request.content.userInfo) else { return finish() }
        // buttons and the member's mark come from here only, and only for a push that the key opened
        change { $0.categoryIdentifier = ""; $0.userInfo[CrewAlarm.member] = nil; $0.userInfo[CrewAlarm.page] = nil; $0.threadIdentifier = push.id }
        // it comes without a notice, so this is never seen
        if push.kind == .check { quiet(); return finish() }
        if push.kind == .ended { quiet() } else if push.kind != .message { tone(CrewAlarm.sound) }

        let shared = CrewBox.shared, setup = shared.setup, muted = setup.off()
        guard !setup.signedOut else { signedOut(); return finish() }
        // iOS cannot drop a push: it goes to the list without a tone
        if muted { quiet() }
        // ⚠️ box, key and mark are of this one sign-in, also when the app changes it now
        let box = CrewBox(shared.folder, member: setup.deviceId ?? ""), secret = CrewSecrets.of(setup.deviceId)
        if setup.deviceId != nil { self.box = box }
        guard let secret, let text = push.open(secret.key) else {
            // nobody can vouch for a word of it: it changes nothing that is kept, and rings unless it is an end
            if push.kind == .ended { return finish() }
            if !muted { tone(setup.sound) }
            change { $0.body = "App öffnen für die Angaben." }
            return finish()
        }

        // held until the notice is with iOS and «it rang» is noted
        guard push.kind != .message else {
            let words = push.words(text, .message)
            change { $0.title = words.title; $0.body = words.body; $0.userInfo[CrewAlarm.member] = box.member; $0.userInfo[CrewAlarm.page] = text.page }
            return finish()
        }
        // ⚠️ before the wait for another push: that wait must not make this one too old to ring
        let now = shared.clock?.now(), held = box.lock()
        lock.lock()
        self.held = held
        lock.unlock()
        // behind a faster update the newer words stay
        let known = box.alarm(push.id), alarm = CrewAlarm.after(push, text, known: known)
        let words = push.words(alarm.text, alarm.kind)
        change { $0.title = words.title; $0.body = words.body; $0.userInfo[CrewAlarm.member] = box.member }
        // kept first: from then on «Gehört» on the notice of the test says nothing (CrewPhone · keep)
        if push.turnsReal(known) { box.save(alarm); box.forgetOpened(push.id, answer: true) }
        let rings = push.rings(known, answered: box.answer(push.id) != nil, opened: box.opened(push.id), muted: muted, now: now)
        if rings { tone(setup.sound) } else { quiet() }
        if rings, push.calls { box.forgetOpened(push.id, answer: false) }
        box.save(alarm)
        lock.lock()
        // iOS showed it before this was through: no ring is noted, so the next push rings
        guard done != nil else {
            lock.unlock()
            return free()
        }
        note = {
            guard box.active, var alarm = box.alarm(push.id) else { return }
            if CrewAlarm.tells(push, rang: rings, known: alarm) { self.report(push, rings, box, secret.pass) }
            alarm.shown(push, rang: rings)
            box.save(alarm)
        }
        lock.unlock()
        if alarm.kind != .ended { change { $0.categoryIdentifier = alarm.kind == .test ? CrewAlarm.testCategory : CrewAlarm.category } }
        clear(push, alarm, rings) {
            guard Self.critical, rings else { return self.finish() }
            UNUserNotificationCenter.current().getNotificationSettings { now in
                if now.criticalAlertSetting != .enabled { self.tone(setup.sound, critical: false) }
                self.finish()
            }
        }
    }

    override func serviceExtensionTimeWillExpire() { finish() }

    /// The first call shows it; a second one finds nobody waiting and touches nothing. ⚠️ «It rang» is noted only after iOS has the
    /// notice: if this ends before, the next push for the alarm rings. The lock is free after the note; without one `didReceive`
    /// still needs it and frees it.
    private func finish() {
        // signed out or in anew while this ran: the text belongs to nobody here any more
        if let box, !box.active, CrewBox.shared.setup.signedOut || CrewBox.shared.active { signedOut() }
        lock.lock()
        let (show, content, note) = (done, best, self.note)
        done = nil
        lock.unlock()
        guard let show else { return }
        guard let note else { return show(content) }
        // iOS may stop an extension as soon as it has the notice: this asks for the moment the note takes
        let noted = DispatchSemaphore(value: 0)
        ProcessInfo.processInfo.performExpiringActivity(withReason: "crew.note") { if !$0 { noted.wait() } }
        show(content)
        note()
        free()
        noted.signal()
    }

    private func free() {
        lock.lock()
        if let held { CrewBox.unlock(held) }
        held = nil
        lock.unlock()
    }

    private func change(_ how: (UNMutableNotificationContent) -> Void) {
        lock.lock()
        how(best)
        lock.unlock()
    }
    private func tone(_ sound: String?, critical: Bool = NotifyService.critical) {
        let name = UNNotificationSoundName("\(sound ?? CrewAlarm.sound).wav")
        change {
            $0.sound = critical ? .criticalSoundNamed(name, withAudioVolume: 1) : UNNotificationSound(named: name)
            $0.interruptionLevel = critical ? .critical : .timeSensitive
        }
    }
    private func quiet() {
        change { $0.sound = nil; $0.interruptionLevel = .passive }
    }
    private func signedOut() {
        quiet()
        change {
            $0.title = "Dieses iPhone ist abgemeldet"
            $0.body = "Es klingelt nicht mehr. Melde dich neu an, wenn du Alarme willst."
            $0.categoryIdentifier = ""
        }
    }

    private func clear(_ push: CrewPush, _ alarm: CrewAlarm, _ rings: Bool, then: @escaping () -> Void) {
        guard rings || push.kind == .ended || push.kind == .update else { return then() }
        let center = UNUserNotificationCenter.current()
        center.getDeliveredNotifications { shown in
            let gone = shown.filter { CrewPush($0.request.content.userInfo).map { alarm.replaces($0, by: push, rings: rings) } ?? false }
            center.removeDeliveredNotifications(withIdentifiers: gone.map(\.request.identifier))
            then()
        }
    }

    /// Handed to iOS and not waited for. The app looks after what the station did not take (CrewSender).
    private func report(_ push: CrewPush, _ rings: Bool, _ box: CrewBox, _ pass: CrewPass) {
        let now = Date()
        guard let file = box.receipt(push, rang: rings, now: now) else { return }
        // ⚠️ the app must find it after a sign-out: noted first, and after the start one more look, because the app may have
        // searched just before
        let name = UUID().uuidString
        guard box.sends(name), box.active else { return }
        let session = URLSession(configuration: CrewCall.transfers(CrewCall.receiptTransfers + name))
        let item = CrewBox.Waiting(name: "receipts/\(file.lastPathComponent)", member: box.member, method: "POST", path: "/api/crew/receipts", body: Data(), at: now)
        CrewCall.transfer(item, file, in: session, pass)?.resume()
        if box.active { session.finishTasksAndInvalidate() } else { session.invalidateAndCancel() }
    }
}
