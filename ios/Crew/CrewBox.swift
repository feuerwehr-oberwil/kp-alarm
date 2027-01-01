// What the phone keeps of the crew alarm: one folder in the app group, one small file per thing. The
// notification extension and the app run at the same time, so each file has one writer: the extension
// writes alarms and receipts, the app everything else. Only an answer changes in both, for the extension throws the one to a
// test away: there both take the `lock`. Every write is one atomic replacement, and a stopped process leaves no lock behind.
//
// What belongs to a member lies in a folder of its sign-in (`of/…`, one device id each). Work of an older sign-in
// that is still under way writes there, where nobody looks any more.
//
// The files open after the first unlock and stay out of the backup. The key of the texts and the
// member's session are not here, they are in the keychain (CrewSecrets).
import Foundation
#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto
#endif

struct CrewBox {
    /// Something for the station that is not there yet.
    struct Waiting: Equatable {
        /// file name, unique; also the name of its background transfer
        var name: String
        /// the sign-in it belongs to
        var member: String
        /// which press it is: the station's word about an older one settles nothing. «-» for what is never pressed again
        var press = "-"
        var method: String
        var path: String
        var body: Data
        /// when it was made
        var at: Date

        /// names its transfer, so that the end of it finds the way back
        var mark: String { "\(member)|\(press)|\(name)" }
        /// `mark` is a transfer of an earlier press, which must not reach the station behind the newer one.
        static func stale(_ mark: String?, _ items: [Waiting]) -> Bool {
            guard let mark, let press = mark.lastIndex(of: "|") else { return false }
            return items.contains { mark[mark.index(after: press)...] == $0.name && $0.mark != mark }
        }
    }
    /// `refused`: the station will never take it. `exact`: `at` is the station's time, not only the phone's.
    /// `after`: the last exact time of an earlier press. `press`: its own for ever, also after the answer to a test was thrown away
    /// `rev`: the words that the member had before them, `test`: and whether as a test. Nil = not known here.
    struct Answer: Codable { var alarmId: String, answer: String, at: Date, rev: Int? = nil, test: Bool? = nil, exact = false, after: Date?, press: String? = nil, sent = false, refused = false }
    struct Status: Codable { var available: Bool, at: Date, press: String? = nil, sent = false }
    /// `areas`: polygons as in GeoJSON; `inside`: the last sure answer; `version`: of the station's
    /// boundary, nil = the member drew them
    struct Area: Codable { var areas: [[[[Double]]]], inside: Bool?, version: String? = nil }
    /// `signedOut`: a push that still comes makes no tone (Notify). `muted`: the same, by the member's own switch, until `mutedUntil` (nil = an app that knew no end; the next start gives it one)
    /// `token`: the last good push token, also while Apple or Google give none. `told`: what the station has taken.
    /// `tries`: how often it did not get through since.
    /// `session`: fingerprint of the session this sign-in belongs to (CrewPhone · begin).
    /// ⚠️ `told` is written only by `tells` and `told`.
    struct Setup: Codable { var deviceId: String?, sound: String?, token: String?, told: Told?, tries: Int?, signedOut = false, muted: Bool?, mutedUntil: Date?, session: String?
        /// Switched off now. ⚠️ An end further away than anybody can choose comes from a clock that changed: it rings.
        func off(_ now: Date = Date()) -> Bool {
            guard muted == true else { return false }
            return mutedUntil.map { $0 > now && $0.timeIntervalSince(now) <= CrewBox.mutedAtMost } ?? true
        }
        /// Off until then, at most `mutedAtMost` from now; nil = on. In whole seconds: the station's word is compared with it.
        mutating func mute(_ until: Date?, now: Date = Date()) {
            muted = until == nil ? nil : true
            mutedUntil = until.map { Date(timeIntervalSince1970: min($0.timeIntervalSince1970, now.timeIntervalSince1970 + CrewBox.mutedAtMost).rounded(.down)) }
        }
    }
    /// What the station knows of this phone.
    struct Told: Codable, Equatable {
        /// of the app: after an update the station has to hear it, or it goes on in the form of the old one
        var build: Int? = nil
        var token: String?
        var muted: Bool
        var mutedUntil: Date? = nil
        var checks: [String: Bool]
    }
    private struct Receipt: Codable { var alarm_id: String, rev: Int, r: Int?, device_id: String, received_at: String, rang: Bool }

    /// Older than this, nobody waits for it any more.
    static let keepsWaiting: TimeInterval = 24 * 3600
    static let keepsAlarms = 50
    /// The longest that the alarms can be off. The station has the same limit (server/app/crew/devices.py).
    static let mutedAtMost: TimeInterval = 14 * 24 * 3600
    static let answers = ["coming", "not_coming"]

    let folder: URL
    /// The sign-in whose things this box holds; nil = the one that runs, whichever it is.
    private let owner: String?
    init(_ folder: URL, member: String? = nil) { (self.folder, owner) = (folder, member) }

    var member: String { owner ?? setup.deviceId ?? "" }
    /// For work that can outlast the sign-in: it stays with the one that runs now.
    var mine: CrewBox { CrewBox(folder, member: member) }
    /// A member signed in on this phone, and it is still the one of this box. Without one nothing of the crew's part runs.
    var active: Bool { let now = setup; return now.deviceId != nil && !now.signedOut && (owner ?? now.deviceId) == now.deviceId }
    var home: URL { folder.appendingPathComponent(place(""), isDirectory: true) }
    private func place(_ name: String) -> String { "of/\(Self.name(member))/\(name)" }

    // MARK: Alarms

    func alarm(_ id: String) -> CrewAlarm? { read(place("alarms/\(Self.name(id)).json")) }
    /// Newest first.
    func alarms() -> [CrewAlarm] { names("alarms").compactMap { read(place("alarms/\($0)")) as CrewAlarm? }.sorted { $0.receivedAt > $1.receivedAt } }
    func save(_ alarm: CrewAlarm) {
        write(alarm, place("alarms/\(Self.name(alarm.id)).json"))
        guard names("alarms").count > Self.keepsAlarms else { return }
        let waits = Set(unsent().map(\.alarmId))
        for old in alarms().dropFirst(Self.keepsAlarms) where !waits.contains(old.id) { remove(place("alarms/\(Self.name(old.id)).json")); remove(place("answers/\(Self.name(old.id)).json")); remove(place("opened/\(Self.name(old.id)).json")) }
    }

    /// One push at a time: two that come together must not both ring, or put older words over newer ones. Gives what `unlock` takes,
    /// nil = not free in time, and then the push goes on without it. The system frees it when a process ends.
    func lock(wait: TimeInterval = 5) -> Int32? {
        try? FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        let file = open(home.appendingPathComponent("lock").path, O_CREAT | O_RDWR, 0o600), until = Date().addingTimeInterval(wait)
        guard file >= 0 else { return nil }
        while flock(file, LOCK_EX | LOCK_NB) != 0 {
            guard Date() < until else { close(file); return nil }
            usleep(20_000)
        }
        return file
    }
    static func unlock(_ file: Int32) { close(file) }
    /// For what the app reads and then writes: the extension can be at the same answer, and throw it away. It is there for a moment only,
    /// and an answer never gets lost for the lock.
    private func alone<T>(_ work: () -> T) -> T {
        let held = lock(wait: 2)
        defer { held.map(Self.unlock) }
        return work()
    }

    /// The member looked at this alarm: a repeat of it makes no tone.
    func opened(_ id: String) -> Bool { FileManager.default.fileExists(atPath: folder.appendingPathComponent(place("opened/\(Self.name(id)).json")).path) }
    func markOpened(_ id: String) { write(true, place("opened/\(Self.name(id)).json")) }

    /// A new call wants its own look; `answer`: the answer to the test goes too. ⚠️ One to the real alarm stays, unless the
    /// station refused it: the page can know that it is real before the push comes.
    func forgetOpened(_ id: String, answer: Bool) {
        remove(place("opened/\(Self.name(id)).json"))
        if answer, self.answer(id).map({ $0.test != false || $0.refused }) ?? true { remove(place("answers/\(Self.name(id)).json")) }
    }

    /// The body is one receipt in a list, as the station takes it. Its file, for the transfer.
    @discardableResult
    func receipt(_ push: CrewPush, rang: Bool, now: Date = Date()) -> URL? {
        let name = place("receipts/\(UUID().uuidString).json")
        write([Receipt(alarm_id: push.id, rev: push.rev, r: push.r ?? 1, device_id: member, received_at: CrewTime.text(now), rang: rang)], name)
        let file = folder.appendingPathComponent(name)
        return FileManager.default.fileExists(atPath: file.path) ? file : nil
    }

    // MARK: Answers and status

    func answer(_ id: String) -> Answer? { read(place("answers/\(Self.name(id)).json")) }
    /// The last press wins. ⚠️ The station goes by the time, so a press gets the station's, and never looks older than the
    /// one before it. `rev`, `test`: what the page or the notice showed, nil = what this phone has. False when the phone could not keep it.
    @discardableResult
    func answer(_ alarm: String, _ answer: String, at: Date, rev: Int? = nil, test: Bool? = nil, clock: CrewClock?) -> Bool {
        let known = self.alarm(alarm), before = self.answer(alarm), exact = clock?.time(at), floor = before.flatMap { $0.exact ? $0.at : $0.after }
        return write(Answer(alarmId: alarm, answer: answer, at: Self.after(exact == nil ? before?.at : floor, exact ?? at), rev: rev ?? known?.rev, test: test ?? known.map { $0.kind == .test },
                            exact: exact != nil, after: floor, press: UUID().uuidString), place("answers/\(Self.name(alarm)).json"))
    }
    /// The member's word from the app. `heard`: the button said «Gehört», which is no word about an alarm that is no test any more.
    /// False when nothing was kept.
    func press(_ alarm: String, _ answer: String, at: Date, rev: Int?, heard: Bool?) -> Bool {
        alone {
            guard heard != true || self.alarm(alarm).map({ $0.kind == .test }) ?? true else { return false }
            return self.answer(alarm, answer, at: at, rev: rev, test: heard, clock: clock)
        }
    }
    /// Presses from before the station's time was known get it now.
    func correct(_ clock: CrewClock?) {
        guard unsent().contains(where: { !$0.exact }) else { return }
        alone {
            for var answer in unsent() where !answer.exact {
                guard let at = clock?.time(answer.at) else { return }
                // as a press of its own: what iOS still holds of this one has the wrong time
                (answer.at, answer.exact, answer.press) = (Self.after(answer.after, at), true, UUID().uuidString)
                write(answer, place("answers/\(Self.name(answer.alarmId)).json"))
            }
        }
    }
    var status: Status? { read(place("status.json")) }
    func say(_ available: Bool, at: Date) {
        write(Status(available: available, at: Self.after(status?.at, at), press: UUID().uuidString), place("status.json"))
    }
    private static func after(_ before: Date?, _ at: Date) -> Date { before.map { max(at, $0.addingTimeInterval(0.001)) } ?? at }

    var area: Area? {
        get { read(place("area.json")) }
        nonmutating set { write(newValue, place("area.json")) }
    }
    var setup: Setup {
        get { read("setup.json") ?? Setup() }
        nonmutating set { write(newValue, "setup.json") }
    }
    var clock: CrewClock? {
        get { read("clock.json") }
        nonmutating set { write(newValue, "clock.json") }
    }

    /// Answers that somebody gave and the station does not have, as long as it still wants them.
    func unsent(now: Date = Date()) -> [Answer] {
        names("answers").compactMap { read(place("answers/\($0)")) as Answer? }.filter { !$0.sent && !$0.refused && now.timeIntervalSince($0.at) < Self.keepsWaiting }
    }

    func waiting(now: Date = Date()) -> [Waiting] {
        var out: [Waiting] = []
        for answer in unsent(now: now) {
            guard let path = CrewCall.answer(answer.alarmId) else { continue }
            var body: [String: Any] = ["answer": answer.answer, "at": CrewTime.text(answer.at)]
            body["rev"] = answer.rev
            body["test"] = answer.test
            out.append(Waiting(name: "answers/\(Self.name(answer.alarmId)).json", member: member, press: answer.press ?? "-", method: "PUT", path: path, body: Self.json(body), at: answer.at))
        }
        if let status, !status.sent {
            // ⚠️ the only thing about a place that ever leaves the phone: in (true) or out (false)
            out.append(Waiting(name: "status.json", member: member, press: status.press ?? "-", method: "PUT", path: "/api/crew/status",
                               body: Self.json(["available": status.available, "source": "location", "at": CrewTime.text(status.at)]), at: status.at))
        }
        for file in names("receipts") {
            guard let body = try? Data(contentsOf: home.appendingPathComponent("receipts/\(file)")),
                  let at = (try? JSONDecoder().decode([Receipt].self, from: body))?.first.flatMap({ CrewTime.date($0.received_at) }),
                  now.timeIntervalSince(at) < Self.keepsWaiting else { remove(place("receipts/\(file)")); continue }
            out.append(Waiting(name: "receipts/\(file)", member: member, method: "POST", path: "/api/crew/receipts", body: body, at: at))
        }
        return out
    }

    /// The station has it, or (`refused`) will never take it. `holds`: the answer the station has now, which counts. A
    /// newer press under the same name stays.
    func settle(_ name: String, press: String, refused: Bool = false, holds: String? = nil) {
        if name.hasPrefix("receipts/") { remove(place(name)) }
        else if name == "status.json" {
            guard var now = status, now.press ?? "-" == press else { return }
            now.sent = true
            write(now, place(name))
        } else {
            alone {
                guard var now = read(place(name)) as Answer?, now.press ?? "-" == press else { return }
                if refused { now.refused = true } else { now.sent = true; now.answer = holds ?? now.answer }
                write(now, place(name))
            }
        }
    }

    /// The phone starts to tell the station about itself: what the station said before counts no more, also when this
    /// call reaches it and its answer gets lost.
    func tells() { var now = setup; now.told = nil; setup = now }
    /// The station confirmed it.
    func told(_ what: Told) { var now = setup; now.told = what; setup = now }
    /// Whether the station knows the phone as it is now, and can ring it.
    func registered(_ now: Told, at time: Date = Date()) -> Bool {
        var told = setup.told
        // that silence is over by now, and the station knew its end
        if let end = told?.mutedUntil, end <= time { told?.muted = false; told?.mutedUntil = nil }
        return now.token != nil && told == now
    }
    /// The end of a silence by the station's clock, where the phone knows it: a phone whose clock is wrong would stay off there for longer.
    func atStation(_ until: Date, now: Date = Date()) -> Date { clock?.now().map { $0.addingTimeInterval(until.timeIntervalSince(now)) } ?? until }

    /// A new sign-in, also of the same person: nothing of the one before stays.
    func begin(_ device: String, sound: String?, session: String? = nil) {
        remove("of")
        remove("clock.json")
        setup = Setup(deviceId: device, sound: sound, session: session)
    }

    /// Signed out: everything goes. What stays is that it was on purpose.
    func clear() {
        for part in (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? [] where part != "sent" { remove(part) }
        setup = Setup(signedOut: true)
    }

    // MARK: Receipts that the extension handed to iOS. Each has a session of transfers of its own, which only its name finds
    // again; the list stays after a sign-out, until the app has cancelled them.

    private struct Sent: Codable { var member: String, at: Date }
    /// ⚠️ Before the transfer starts. False = it could not be noted, so it must not start.
    func sends(_ name: String, now: Date = Date()) -> Bool { write(Sent(member: member, at: now), "sent/\(name)") }
    func arrived(_ name: String) { remove("sent/\(name)") }
    private var sent: [String] { (try? FileManager.default.contentsOfDirectory(atPath: folder.appendingPathComponent("sent").path)) ?? [] }
    /// Those of a sign-in that is over: they must not leave the phone.
    func strays() -> [String] {
        let own = active ? member : nil
        return sent.filter { (read("sent/\($0)") as Sent?)?.member != own || own == nil }.sorted()
    }

    /// What late work of an older sign-in left behind.
    func tidy(now: Date = Date()) {
        // iOS gives a transfer up after that time (CrewCall · transfers)
        for name in sent { if let one = read("sent/\(name)") as Sent?, now.timeIntervalSince(one.at) > Self.keepsWaiting { arrived(name) } }
        let own = active ? Self.name(member) : ""
        for old in (try? FileManager.default.contentsOfDirectory(atPath: folder.appendingPathComponent("of").path)) ?? [] where old != own { remove("of/\(old)") }
    }

    // MARK: Files

    /// An alarm's id comes from outside: never part of a path.
    static func name(_ id: String) -> String { SHA256.hash(data: Data(id.utf8)).prefix(16).map { String(format: "%02x", $0) }.joined() }
    private static func json(_ value: [String: Any]) -> Data { (try? JSONSerialization.data(withJSONObject: value, options: .sortedKeys)) ?? Data() }

    private func names(_ part: String) -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: home.appendingPathComponent(part).path)) ?? []).filter { $0.hasSuffix(".json") }.sorted()
    }
    private func read<T: Decodable>(_ name: String) -> T? {
        (try? Data(contentsOf: folder.appendingPathComponent(name))).flatMap { try? JSONDecoder().decode(T.self, from: $0) }
    }
    @discardableResult
    private func write<T: Encodable>(_ value: T?, _ name: String) -> Bool {
        guard let value else { remove(name); return true }
        let file = folder.appendingPathComponent(name), files = FileManager.default
        #if os(Linux)
        try? files.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        #else
        try? files.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true,
                                   attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var kept = folder
        try? kept.setResourceValues(values)
        #endif
        guard let data = try? JSONEncoder().encode(value) else { return false }
        #if os(iOS)
        return (try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])) != nil
        #else
        return (try? data.write(to: file, options: .atomic)) != nil
        #endif
    }
    private func remove(_ name: String) { try? FileManager.default.removeItem(at: folder.appendingPathComponent(name)) }
}

/// Times for the station: ISO 8601 in UTC with milliseconds, so that two presses keep their order.
enum CrewTime {
    private static func reader(_ fraction: Bool) -> ISO8601DateFormatter {
        let reader = ISO8601DateFormatter()
        reader.formatOptions = fraction ? [.withInternetDateTime, .withFractionalSeconds] : [.withInternetDateTime]
        return reader
    }
    static func text(_ date: Date) -> String { reader(true).string(from: date) }
    static func date(_ text: String) -> Date? { reader(true).date(from: text) ?? reader(false).date(from: text) }
}
