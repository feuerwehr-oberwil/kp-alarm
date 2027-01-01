// The phone's part for a member (web: lib/native/crewPhone): this phone rings, takes the answer on the lock
// screen and watches the member's area, also with the page closed. Everything here waits for `register` after a
// sign-in: before it nothing asks for a permission, starts Google's part or watches a place.
//
// Who does what: Notify (extension) shows and rings, CrewNotices takes the buttons, CrewSender talks to
// the station, CrewFence watches the area, CrewBox and CrewSecrets keep.
import AVFoundation
import Capacitor
import EventKitUI
import Push
import UserNotifications

@objc(CrewPhone)
class CrewPhone: CAPPlugin, CAPBridgedPlugin {
    let identifier = "CrewPhone"
    let jsName = "CrewPhone"
    let pluginMethods: [CAPPluginMethod] = ["state", "register", "ask", "alarms", "opened", "answer", "sounds", "playSound", "stopSound", "chooseSound", "setMuted", "setAreas", "openEinsatz", "addEvent", "alarmAsks", "stop"]
        .map { CAPPluginMethod(name: $0, returnType: CAPPluginReturnPromise) }
    private static weak var current: CrewPhone?
    /// a tap that opened the app, before its page is there
    private static var early: [(String, [String: Any])] = []
    private static let box = CrewBox.shared
    /// The build has Apple's permission for critical alerts (Config/base.xcconfig · CRITICAL_ALERTS).
    private static let critical = Bundle.main.object(forInfoDictionaryKey: "CriticalAlerts") as? String == "-critical"

    override func load() {
        Self.current = self
        for (event, data) in Self.early { notifyListeners(event, data: data, retainUntilConsumed: true) }
        Self.early = []
        NotificationCenter.default.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { Self.inFront() }
        }
    }

    // MARK: The app's life

    /// Before the page exists: a button, an edge or a transfer may have started the app (AppDelegate).
    @MainActor static func launched() {
        StationProxy.shared.onCrew = { DispatchQueue.main.async { MainActor.assumeIsolated { signInChanged() } } }
        StationProxy.shared.onOwed = { answered in Task { @MainActor in await CrewSender.shared.handEndings(answered: answered) } }
        CrewNotices.shared.start()
        // in a later turn: files, place and keychain would hold up the answer that may have started the app (CrewNotices · didReceive)
        Task {
            box.tidy()
            // switched off by an app that knew no end: it gets one
            if box.setup.muted == true, box.setup.mutedUntil == nil { box.setup.mute(.distantFuture) }
            if box.active { CrewFence.shared.start() }
            await CrewSender.shared.handEndings()
            await CrewSender.shared.cancelStrays()
        }
        #if DEBUG
        Lab.launched()
        #endif
    }

    /// The member's session began or ended (StationProxy). Goes by the one there is now: the page's `register` can be faster.
    @MainActor private static func signInChanged() {
        guard let pass = StationProxy.shared.crew else { return stop() }
        if box.active { begin(pass) }
    }

    /// Every sign-in, also of the same person, has its own device id and its own key: what still runs for the one before
    /// finds nothing. False when the system gives no key.
    /// The same session whose key got lost gets a new key and keeps the rest.
    @MainActor @discardableResult
    static func begin(_ pass: CrewPass) -> Bool {
        let known = CrewSecrets.of(box.member), session = CrewBox.name("\(pass.station) \(pass.cookie)")
        if box.active, known?.pass == pass { return true }
        guard let key = CrewSecrets.newKey() else { return false }
        if box.active, known == nil, box.setup.session == session {
            CrewSecrets.set(CrewSecret(member: box.member, key: key, pass: pass))
            return true
        }
        CrewFence.shared.off(tell: false)
        CrewSender.shared.clear()
        CrewNotices.clear()
        PageFiles.clear()
        let device = "ios-\(UUID().uuidString.lowercased())"
        box.begin(device, sound: box.setup.sound, session: session)
        CrewSecrets.set(CrewSecret(member: device, key: key, pass: pass))
        Task { await CrewSender.shared.cancelStrays() }
        return true
    }

    @MainActor private static func inFront() {
        CrewNotices.signedOutSeen()
        guard box.active else { return }
        if let newest = box.alarms().first, seen != "\(newest.id) \(newest.rev)" { arrived(newest.id, newest.rev) }
        CrewFence.shared.look()
        checksMayHaveChanged()
        Task { await CrewSender.shared.flush() }
    }

    /// Somebody may have been in the settings: the station hears it, and the page too.
    @MainActor static func checksMayHaveChanged() {
        Task {
            guard box.active else { return }
            await tellAgain()
            tell("state")
        }
    }

    /// A last word for the page; without one it is kept only where that is asked.
    static func tell(_ event: String, _ data: [String: Any] = [:], keep: Bool = false) {
        DispatchQueue.main.async {
            if let current { current.notifyListeners(event, data: data, retainUntilConsumed: keep) } else if keep { early.append((event, data)) }
        }
    }

    // MARK: Alarms

    /// the alarm the page heard of last
    private static var seen: String?
    static func arrived(_ id: String, _ rev: Int, keep: Bool = false) {
        seen = "\(id) \(rev)"
        if box.alarm(id)?.kind != .ended { DispatchQueue.main.async { MainActor.assumeIsolated { Cover.alarm() } } }
        tell("alarm", ["id": id], keep: keep)
    }
    static func tapped(_ push: CrewPush, page: String?) {
        // the id of a message is the sender's own
        if push.kind == .message { return tell("message", ["page": page == "events" ? "events" : "messages"], keep: true) }
        box.mine.markOpened(push.id)
        arrived(push.id, push.rev, keep: true)
    }

    /// The member's word, from the page and from the lock screen; `r` = the ring it is about, `member` = the sign-in a notice was shown for,
    /// `heard` = the button said «Gehört», which is no word about an alarm that is no test any more, `rev` = the words that the
    /// page or the notice showed; nil for both = what this phone has. It waits for nothing.
    /// False when it is not kept; else `kept` follows.
    static func keep(_ alarm: String, _ answer: String, r: Int, at: Date, member: String, heard: Bool? = nil, rev: Int? = nil) -> Bool {
        let box = CrewBox(Self.box.folder, member: member)
        guard box.active, heard != true || box.alarm(alarm).map({ $0.kind == .test }) ?? true,
              box.answer(alarm, answer, at: at, rev: rev, test: heard, clock: box.clock) else { return false }
        CrewNotices.say(alarm, r, box)
        return true
    }
    /// The rest of it, up to the station.
    @MainActor static func kept(_ alarm: String, _ answer: String, r: Int) async {
        CrewNotices.remove(alarm, r)
        tell("answer", ["alarmId": alarm, "answer": answer, "sent": false])
        await CrewSender.shared.flush()
    }

    // MARK: This phone at the station

    @MainActor private static var registering: Task<Void, Never>?

    /// How this phone is, for a start of the app that nobody sees: iOS gives it 30 seconds, so this ends after 20 at the latest. Whether
    /// the station has it.
    @MainActor static func report() async -> Bool {
        let done = Flag()
        Task {
            // first: an answer that iOS cut off on its way would wait here until somebody opens the app
            await CrewSender.shared.handOver()
            done.good = await register(asking: false)
            done.up = true
        }
        for _ in 0..<100 where !done.up { try? await Task.sleep(nanoseconds: 200_000_000) }
        return done.good
    }

    /// Makes the key once and tells the station about this phone. One after the other. `asking`: for the push token of now, else the
    /// last one goes. Whether the station has it.
    @MainActor @discardableResult
    static func register(asking: Bool = true) async -> Bool {
        let before = registering
        let task = Task {
            await before?.value
            return await tellStation(asking)
        }
        registering = Task { _ = await task.value }
        return await task.value
    }

    @MainActor private static func tellStation(_ asking: Bool) async -> Bool {
        guard box.active, let device = box.setup.deviceId, let secret = CrewSecrets.of(device) else { return false }
        let token = asking ? await pushToken() : nil
        // somebody may have signed out or in meanwhile
        guard box.active, box.setup.deviceId == device else { return false }
        // Apple or Google give none for the moment: the last one still rings
        if let token { box.setup.token = token }
        let now = await present()
        // the end of a silence goes there by the station's clock, and any reply tells it
        if now.mutedUntil != nil, box.clock?.now() == nil { _ = await CrewSender.shared.call(secret.pass, "GET", CrewCall.me, nil) }
        let plist = Bundle.main.infoDictionary ?? [:]
        var body: [String: Any] = [
            "platform": "ios", "push_token": now.token ?? NSNull(), "payload_key": secret.key.base64EncodedString(), "checks": now.checks, "muted": now.muted, "muted_until": now.mutedUntil.map { CrewTime.text(box.atStation($0)) as Any } ?? NSNull(),
            "app_version": "\(plist["CFBundleShortVersionString"] ?? "")+\(plist["CFBundleVersion"] ?? "")", "build": build, "proto": proto, "model": CrewModel.name,
        ]
        box.tells()
        func say() async -> (status: Int, body: Data)? {
            await CrewSender.shared.call(secret.pass, "PUT", "/api/crew/devices/\(device)", (try? JSONSerialization.data(withJSONObject: body)) ?? Data())
        }
        var answer = await say()
        if answer?.status == 422 {
            // a server from before a check refuses all of it because of that one
            body["checks"] = now.checks.filter { ["notifications", "loud", "battery", "location"].contains($0.key) }
            answer = await say()
        }
        guard box.active, box.setup.deviceId == device else { return false }
        let done = CrewCall.outcome(answer?.status, answer?.body ?? Data()) == .done
        if done { box.told(now) }
        // also after a refusal: two phones or two calls can stand in each other's way for a moment (409)
        if !done || (now.token == nil && PushToken.configured) {
            let tries = box.setup.tries ?? 0
            box.setup.tries = tries + 1
            await CrewSender.shared.wakeWhenBack(secret.pass, after: min(15 * pow(2, Double(tries)), 3600))
        } else { box.setup.tries = nil }
        tell("state")
        return done
    }

    private static let build = (Bundle.main.infoDictionary?["CFBundleVersion"] as? String).flatMap { Int($0) } ?? 0
    /// the form of the push that this app reads (push/)
    private static let proto = 2

    /// What the station should know of this phone now.
    private static func present() async -> CrewBox.Told {
        let checks = await Self.checks(), setup = box.setup, off = setup.off()
        return .init(build: build, token: setup.token, muted: off, mutedUntil: off ? setup.mutedUntil : nil, checks: checks)
    }

    /// Only where the station does not know the present state yet. After what is under way.
    @MainActor static func tellAgain() async {
        await registering?.value
        let now = await present()
        guard box.active, now.token == nil || box.setup.told != now else { return }
        await register()
    }

    // MARK: The push token. Apple's half first; without it Firebase has none.

    @MainActor private static var apple: Bool?
    @MainActor private static func pushToken() async -> String? {
        guard PushToken.configured else { return nil }
        PushToken.shared.start()
        PushToken.shared.onToken = { Task { @MainActor in await register() } }
        apple = nil
        UIApplication.shared.registerForRemoteNotifications()
        for _ in 0..<50 where apple == nil { try? await Task.sleep(nanoseconds: 200_000_000) }
        return apple == true ? await PushToken.shared.token() : nil
    }
    @MainActor static func apple(_ token: Data?) {
        if let token { PushToken.shared.apple(token) }
        apple = token != nil
    }

    // MARK: Checks

    static func checks() async -> [String: Bool] {
        let now = await UNUserNotificationCenter.current().notificationSettings()
        return [
            // delivered quietly («provisional») or without a banner is not an alarm
            "notifications": now.authorizationStatus == .authorized && now.alertSetting == .enabled && now.soundSetting == .enabled && now.lockScreenSetting == .enabled,
            // only a critical alert sounds with the ring switch on silent. The station sends the critical sound by this word, so
            // it needs both: Apple's permission in this build and the member's
            "loud": critical && now.criticalAlertSetting == .enabled,
            "battery": true,
            // the switch «Zeitkritische Mitteilungen»: without it a focus or the night holds the alarm back
            "time_sensitive": now.timeSensitiveSetting != .disabled,
            "location": await CrewFence.shared.allowed,
        ]
    }

    @MainActor static func openSettings() async {
        if let page = URL(string: UIApplication.openSettingsURLString) { await UIApplication.shared.open(page) }
    }

    @MainActor private static func askNotices() async {
        let center = UNUserNotificationCenter.current(), before = await center.notificationSettings()
        let refused = before.authorizationStatus == .denied || (critical && before.criticalAlertSetting == .disabled)
        // asks only for what was never asked
        _ = try? await center.requestAuthorization(options: critical ? [.alert, .sound, .criticalAlert] : [.alert, .sound])
        let now = await checks()
        if refused || now["notifications"] != true { await openSettings() }
    }

    // MARK: The end

    /// Signed out, or the app leaves its station. What still comes makes no tone (Notify).
    @MainActor static func stop() {
        guard box.active || CrewSecrets.of(box.setup.deviceId) != nil else { return }
        CrewFence.shared.off(tell: false)
        CrewSender.shared.clear()
        CrewNotices.clear()
        CrewSound.stop()
        PageFiles.clear()
        CrewSecrets.set(nil)
        box.clear()
        // ⚠️ after `clear`: from then on the extension starts none
        Task { await CrewSender.shared.cancelStrays() }
        UIApplication.shared.unregisterForRemoteNotifications()
        let before = registering
        registering = Task {
            await before?.value
            // a new sign-in waits for this: a late deletion would end its token
            await PushToken.shared.forget()
        }
        tell("state")
    }

    /// The station ended the sign-in (CrewSender).
    @MainActor static func ended() {
        stop()
        if UIApplication.shared.applicationState != .active { CrewNotices.signedOut() }
    }

    // MARK: What the page calls

    private func answerState(_ call: CAPPluginCall) {
        Task {
            let now = await Self.present(), setup = Self.box.setup, area = Self.box.area
            call.resolve([
                "deviceId": setup.deviceId ?? "", "registered": Self.box.registered(now), "muted": now.muted, "mutedUntil": now.mutedUntil.map { $0.timeIntervalSince1970 * 1000 as Any } ?? NSNull(), "build": Self.build, "checks": now.checks, "sound": setup.sound ?? CrewAlarm.sound,
                "area": ["on": area != nil, "inside": area?.inside.map { $0 as Any } ?? NSNull(), "version": area?.version.map { $0 as Any } ?? NSNull()], "waiting": Self.box.unsent().count,
            ])
        }
    }
    @objc func state(_ call: CAPPluginCall) { answerState(call) }

    @MainActor private final class Flag { var up = false, good = false }

    /// Also sends what waits: the page calls this before a new sign-in, which drops it. Comes back when both are done,
    /// after 10 seconds at the latest; the rest goes on.
    @objc func register(_ call: CAPPluginCall) {
        Task { @MainActor in
            guard let pass = StationProxy.shared.crew else { return call.reject("Not signed in", "denied") }
            guard Self.begin(pass) else { return call.reject("No key", "failed") }
            CrewSound.share()
            await CrewDaily.plan()
            let done = Flag()
            Task {
                async let told = Self.register()
                await CrewSender.shared.flush()
                _ = await told
                done.up = true
            }
            for _ in 0..<50 where !done.up { try? await Task.sleep(nanoseconds: 200_000_000) }
            call.resolve()
        }
    }

    @objc func ask(_ call: CAPPluginCall) {
        let what = call.getString("what")
        Task { @MainActor in
            switch what {
            case "notifications": await Self.askNotices()
            // without Apple's permission there is nothing to ask for, and the settings have no switch
            case "loud": if Self.critical { await Self.askNotices() }
            case "time_sensitive": await Self.openSettings()
            case "location": await CrewFence.shared.ask()
            default: break
            }
            Self.checksMayHaveChanged()
            self.answerState(call)
        }
    }

    @objc func alarms(_ call: CAPPluginCall) {
        call.resolve(["alarms": Self.box.alarms().map { alarm in
            var out: [String: Any] = [
                "id": alarm.id, "rev": alarm.rev, "kind": alarm.kind.rawValue, "title": alarm.text.title, "address": alarm.text.address, "text": alarm.text.text,
                "group": alarm.text.group, "received_at": CrewTime.text(alarm.receivedAt), "rang": alarm.rang,
            ]
            out["lat"] = alarm.text.lat.map { $0 as Any } ?? NSNull()
            out["lng"] = alarm.text.lng.map { $0 as Any } ?? NSNull()
            if let answer = Self.box.answer(alarm.id) { out["answer"] = answer.answer; out["refused"] = answer.refused; out["answer_test"] = answer.test }
            return out
        }])
    }

    /// The page shows this alarm: a repeat of it makes no tone.
    @objc func opened(_ call: CAPPluginCall) {
        guard let alarm = call.getString("alarmId") else { return call.reject("No alarm", "failed") }
        if Self.box.active { Self.box.mine.markOpened(alarm) }
        call.resolve()
    }

    @objc func answer(_ call: CAPPluginCall) {
        guard let alarm = call.getString("alarmId"), let answer = call.getString("answer"), CrewBox.answers.contains(answer) else { return call.reject("No answer", "failed") }
        // a page that never heard of a ring means all of them
        let box = Self.box.mine, r = box.alarm(alarm)?.newest ?? .max
        // the phone's own moment: only that is by the station's time and after the press before
        guard Self.keep(alarm, answer, r: r, at: Date(), member: box.member, heard: call.getBool("test"), rev: call.getInt("rev")) else { return call.reject("Not kept", "failed") }
        Task { @MainActor in
            await Self.kept(alarm, answer, r: r)
            guard let now = box.answer(alarm) else { return call.reject("Not kept", "failed") }
            call.resolve(["answer": now.answer, "sent": now.sent, "refused": now.refused])
        }
    }

    @objc func sounds(_ call: CAPPluginCall) { call.resolve(["sounds": CrewSound.all.map { ["id": $0.id, "name": $0.name] }]) }
    @objc func playSound(_ call: CAPPluginCall) {
        let id = call.getString("id") ?? ""
        DispatchQueue.main.async { CrewSound.play(id) ? call.resolve() : call.reject("No such sound", "failed") }
    }
    @objc func stopSound(_ call: CAPPluginCall) {
        DispatchQueue.main.async { CrewSound.stop(); call.resolve() }
    }
    @objc func chooseSound(_ call: CAPPluginCall) {
        guard let id = call.getString("id"), CrewSound.all.contains(where: { $0.id == id }) else { return call.reject("No such sound", "failed") }
        DispatchQueue.main.async {
            Self.box.setup.sound = id
            Self.tell("state")
            call.resolve()
        }
    }

    /// Counts on this phone at once. ⚠️ Switched on again, the phone gets no alarm until the station knows it: so long
    /// `registered` is false, and the app tells it as soon as there is a network.
    @objc func setMuted(_ call: CAPPluginCall) {
        let until = call.getDouble("until").map { Date(timeIntervalSince1970: $0 / 1000) } ?? .distantFuture
        guard let muted = call.getBool("muted") else { return call.reject("No answer", "failed") }
        Task { @MainActor in
            guard Self.box.active else { return call.reject("Not signed in", "denied") }
            Self.box.setup.mute(muted ? until : nil)
            // the app may be left right after the tap
            let time = UIApplication.shared.beginBackgroundTask(withName: "crew.mute")
            await Self.register()
            UIApplication.shared.endBackgroundTask(time)
            self.answerState(call)
        }
    }

    @objc func setAreas(_ call: CAPPluginCall) {
        let areas = (call.getObject("areas")?["coordinates"] as? [[[[NSNumber]]]])?.map { $0.map { $0.map { $0.map(\.doubleValue) } } }
        DispatchQueue.main.async {
            guard Self.box.active, call.getObject("areas") == nil || areas.flatMap(CrewArea.init) != nil else { return call.reject("No area", "failed") }
            MainActor.assumeIsolated { CrewFence.shared.set(areas, version: call.getString("version")) }
            Self.tell("state")
            call.resolve()
        }
    }

    /// The station's program for the Einsatz, by its own scheme; without it the page `url`. ⚠️ No data goes along: another
    /// app may claim the scheme.
    @objc func openEinsatz(_ call: CAPPluginCall) {
        let page = call.getString("url").flatMap(URL.init).flatMap { $0.scheme == "https" ? $0 : nil }
        Task { @MainActor in
            if await UIApplication.shared.open(URL(string: "kpfront://")!) { return call.resolve() }
            if let page, await UIApplication.shared.open(page) { return call.resolve() }
            call.reject("Nothing opens it", "failed")
        }
    }

    /// The calendar's own form, filled in. It runs outside the app, so it needs no permission and shows the app nothing.
    @objc func addEvent(_ call: CAPPluginCall) {
        guard let title = call.getString("title"), let start = call.getDouble("start"), let end = call.getDouble("end") else { return call.reject("No event") }
        let allDay = call.getBool("allDay") ?? false
        /// Whole days come as midnight UTC, and the calendar wants the same day of this phone.
        func at(_ ms: Double) -> Date {
            let given = Date(timeIntervalSince1970: ms / 1000)
            guard allDay else { return given }
            var utc = Calendar(identifier: .gregorian)
            utc.timeZone = TimeZone(identifier: "UTC")!
            return Calendar(identifier: .gregorian).date(from: utc.dateComponents([.year, .month, .day], from: given)) ?? given
        }
        DispatchQueue.main.async {
            let store = EKEventStore(), event = EKEvent(eventStore: store), form = EKEventEditViewController()
            event.title = title
            event.location = call.getString("place")
            event.notes = call.getString("notes")
            event.isAllDay = allDay
            event.startDate = at(start)
            event.endDate = at(end)
            form.eventStore = store
            form.event = event
            form.editViewDelegate = self
            if !Cover.show(form, over: self.bridge?.viewController, done: { call.resolve() }) { call.reject("Busy") }
        }
    }

    /// An alarm waits for an answer on the page (Cover).
    @objc func alarmAsks(_ call: CAPPluginCall) {
        let asks = call.getBool("asks") ?? false
        DispatchQueue.main.async {
            MainActor.assumeIsolated { Cover.alarmAsks = asks }
            call.resolve()
        }
    }

    @objc func stop(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            MainActor.assumeIsolated { Self.stop() }
            call.resolve()
        }
    }
}

/// The alarm sounds: every `*.wav` of /sounds (scripts/prepare.mjs brings them). On the main thread.
enum CrewSound {
    private static let names = ["pager": "Pager", "siren": "Sirene", "horn": "Horn", "bell": "Glocke", "buzzer": "Summer"]
    private static var player: AVAudioPlayer?
    private static var files: [URL] { Bundle.main.urls(forResourcesWithExtension: "wav", subdirectory: nil) ?? [] }

    /// The default first.
    static var all: [(id: String, name: String)] {
        let ids = files.map { $0.deletingPathExtension().lastPathComponent }.sorted { $0 == CrewAlarm.sound || $1 == CrewAlarm.sound ? $0 == CrewAlarm.sound && $1 != CrewAlarm.sound : $0 < $1 }
        return ids.map { ($0, names[$0] ?? $0.capitalized) }
    }

    /// Also into the folder of the app group: iOS looks there for the tone of a notice that an extension wrote.
    static func share() {
        guard let folder = AppGroup.folder?.appendingPathComponent("Library/Sounds", isDirectory: true) else { return }
        let old = FileManager.default
        try? old.createDirectory(at: folder, withIntermediateDirectories: true)
        for file in files {
            let copy = folder.appendingPathComponent(file.lastPathComponent)
            guard !old.contentsEqual(atPath: file.path, andPath: copy.path) else { continue }
            try? (try Data(contentsOf: file)).write(to: copy, options: [.atomic, .noFileProtection])
        }
    }

    /// As loud as the media volume is, also with the ring switch on silent.
    static func play(_ id: String) -> Bool {
        stop()
        guard let file = files.first(where: { $0.deletingPathExtension().lastPathComponent == id }), let new = try? AVAudioPlayer(contentsOf: file) else { return false }
        try? AVAudioSession.sharedInstance().setCategory(.playback)
        try? AVAudioSession.sharedInstance().setActive(true)
        player = new
        return new.play()
    }
    static func stop() {
        guard let playing = player else { return }
        player = nil
        playing.stop()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }
}

extension CrewPhone: EKEventEditViewDelegate {
    /// Saved or not, the member decides.
    func eventEditViewController(_ controller: EKEventEditViewController, didCompleteWith action: EKEventEditViewAction) {
        DispatchQueue.main.async { controller.dismiss(animated: true) }
    }
}
