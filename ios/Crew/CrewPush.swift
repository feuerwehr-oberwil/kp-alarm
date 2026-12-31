// One push of the crew alarm: what stands in it, and whether it rings. Compiled into the app, the
// notification extension (Notify) and the Linux tests (Checks).
//
// Two numbers for two questions: `rev` says which words are the newest, `r` whether this is a ring the phone did not
// make yet. push/cases.json has the cases, the same for Android.
//
// The rule behind all of it: in doubt it rings, unless the kind, which stands in the open, is one without a tone. A key that is missing, a text that cannot be read and
// a file that is locked never make an alarm quiet, and a push that nobody can vouch for changes nothing the
// phone keeps.
import Foundation
#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto
#endif

/// The readable part of the push: `{v, id, rev, k, ts, r, n, c}`.
struct CrewPush {
    /// `check`: the station only asks how this phone is.
    enum Kind: String, Codable { case alarm, update, ended, test, message, check }
    /// The encrypted part. Google and Apple only pass it on. `page`: what a tap on a message opens.
    struct Text: Codable, Equatable {
        var title = "", address = "", text = "", group = "", page = ""
        var lat: Double?, lng: Double?

        init(title: String = "", address: String = "", text: String = "", group: String = "", lat: Double? = nil, lng: Double? = nil) {
            (self.title, self.address, self.text, self.group, self.lat, self.lng) = (title, address, text, group, lat, lng)
        }
        /// A field the sender leaves out must not cost the rest.
        init(from decoder: Decoder) throws {
            let said = try decoder.container(keyedBy: CodingKeys.self)
            func word(_ key: CodingKeys) -> String { (try? said.decodeIfPresent(String.self, forKey: key)) ?? "" }
            (title, address, text, group, page) = (word(.title), word(.address), word(.text), word(.group), word(.page))
            lat = (try? said.decodeIfPresent(Double.self, forKey: .lat)) ?? nil
            lng = (try? said.decodeIfPresent(Double.self, forKey: .lng)) ?? nil
        }
    }

    /// Older than this a push shows, but does not sound.
    static let fresh: TimeInterval = 600

    let id: String
    let rev: Int
    let kind: Kind
    let ts: Double?
    /// which ring of the alarm this is, from 1; nil = not said
    let r: Int?
    private let mark: String, nonce: String, sealed: String

    /// Nil = not a push of the crew alarm.
    init?(_ data: [AnyHashable: Any]) {
        func word(_ key: String) -> String? { (data[key] as? String) ?? (data[key] as? NSNumber)?.stringValue }
        guard word("v") != nil, let id = word("id"), !id.isEmpty, let kind = word("k") else { return nil }
        self.id = id
        rev = word("rev").flatMap { Int($0) } ?? 0
        // a kind this version does not know is an alarm rather than nothing
        self.kind = Kind(rawValue: kind) ?? .alarm
        r = word("r").flatMap { Int($0) }.flatMap { $0 > 0 ? $0 : nil }
        ts = word("ts").flatMap { Double($0) }
        nonce = word("n") ?? ""
        sealed = word("c") ?? ""
        mark = ([id, word("rev") ?? "", kind, word("ts") ?? ""] + (word("r").map { [$0] } ?? [])).joined(separator: "|")
    }

    /// Nil when the key does not fit or a byte was changed.
    func open(_ key: Data?) -> Text? {
        guard let key, key.count == 32, let nonce = Data(base64Encoded: nonce), let sealed = Data(base64Encoded: sealed), nonce.count == 12,
              let box = try? AES.GCM.SealedBox(combined: nonce + sealed),
              let plain = try? AES.GCM.open(box, using: SymmetricKey(data: key), authenticating: Data(mark.utf8)) else { return nil }
        return try? JSONDecoder().decode(Text.self, from: plain)
    }

    /// The first ring of a call: 1, 11, 21 … The numbers behind it are its repeats.
    var calls: Bool { r.map { $0 % 10 == 1 } ?? false }
    /// Its notice goes with an answer to ring `r`: the one of a newer ring, whose tone may just begin, stays.
    func answered(_ r: Int) -> Bool { self.r ?? 0 <= r }
    /// The alarm was only a test so far: it rings, and what the member did with the test says nothing about this.
    func turnsReal(_ known: CrewAlarm?) -> Bool { kind == .alarm && known.map { $0.kind == .test && names($0) } ?? false }
    /// Its words count. The end may have the number of the words before it, and those words do not open the alarm again.
    func newer(_ known: CrewAlarm) -> Bool { rev > known.rev || (rev == known.rev && (kind == .ended || known.kind != .ended)) }
    /// It says what the alarm is. Test or not goes by the ring, not by the words: the higher `r`; with the same `r` or none
    /// an alarm is one, whatever its `rev`.
    func names(_ known: CrewAlarm) -> Bool {
        guard kind == .alarm || kind == .test, known.kind != .ended else { return newer(known) }
        if let r, let call = known.call, r != call { return r > call }
        return kind == .alarm || newer(known)
    }

    /// `now` = the station's time (CrewClock). Not known, or no time in the push: never old.
    func old(_ now: Date?) -> Bool { ts.flatMap { ts in now.map { $0.timeIntervalSince1970 - ts > Self.fresh } } ?? false }

    /// Whether this push makes the alarm's tone. Only for one that `open` could read: of the others only
    /// `ended` and `check` are silent (NotifyService). `known` = what this phone holds of the same alarm; `answered`, `opened` = what the
    /// member did with it here; `muted` = the member switched the alarms on this phone off.
    func rings(_ known: CrewAlarm?, answered: Bool = false, opened: Bool = false, muted: Bool = false, now: Date?) -> Bool {
        guard !muted, !old(now) else { return false }
        // it came late: the alarm is over
        if let known, known.kind == .ended, rev <= known.rev { return false }
        switch kind {
        case .alarm, .test:
            guard let r, !turnsReal(known) else { return true }
            // a repeat is for somebody who did not look yet
            if !calls, answered || opened { return false }
            return r > known?.rung ?? -1
        // it can overtake its alarm, or stand for one that never came
        case .update: return !(known?.rang ?? false) && !answered
        case .ended, .message, .check: return false
        }
    }

    /// The words on the lock screen. ⚠️ An alarm says neither its type nor its address there: the tap on it opens the app, where the
    /// large answers are. `text` stands only in the opened app.
    /// `now`: what the alarm is by everything this phone has, whatever this push says.
    func words(_ text: Text, _ now: Kind) -> (title: String, body: String) {
        switch now {
        case .ended: ("Beendet: \(text.title)", text.address)
        // iOS shows the button only then
        case .test: ("Test – niemand muss kommen", [text.title, text.address, "Halte ihn gedrückt und tippe auf «Gehört»."].filter { !$0.isEmpty }.joined(separator: "\n"))
        case .message: (text.title, text.text)
        case .alarm, .update, .check: kind == .update ? ("Neue Angaben zum Alarm", "Tippen zum Ansehen") : ("Neuer Alarm", "Tippen zum Antworten")
        }
    }
}

/// An alarm as this phone received it.
struct CrewAlarm: Codable, Equatable {
    var id: String
    /// the newest one whose words this phone took
    var rev: Int
    var kind: CrewPush.Kind
    var text: CrewPush.Text
    var receivedAt: Date
    /// the `r` that said whether it is a test
    var call: Int?
    /// the highest `r` whose tone went to iOS, 0 = one without `r`
    var rung: Int?
    /// the newest ring this phone knows
    var newest: Int { max(call ?? 0, rung ?? 0) }
    /// the `rev` that came with it
    var rangRev: Int?
    var rang: Bool { rung != nil }
    /// what the station has a receipt for
    var told: [String] = []
    private static func name(_ push: CrewPush) -> String { "\(push.rev) \(push.r ?? 1)" }

    /// One receipt per words and ring; a second one only when it rang after all.
    static func tells(_ push: CrewPush, rang: Bool, known: CrewAlarm?) -> Bool { rang || !(known?.told.contains(name(push)) ?? false) }

    /// With one more push: the highest `rev` has the words, the highest `r` says whether it is a test.
    static func after(_ push: CrewPush, _ text: CrewPush.Text, known: CrewAlarm?, now: Date = Date()) -> CrewAlarm {
        // an update is the same alarm, with better words; a test stays a test
        let kind = push.kind == .update ? (known?.kind == .test ? .test : .alarm) : push.kind
        let call = push.kind == .alarm || push.kind == .test ? push.r : nil
        guard let known else { return CrewAlarm(id: push.id, rev: push.rev, kind: kind, text: text, receivedAt: now, call: call) }
        var alarm = known
        if push.newer(known) { (alarm.rev, alarm.text) = (push.rev, text) }
        if push.names(known) { (alarm.kind, alarm.call) = (kind, call ?? known.call) }
        return alarm
    }

    /// What stands in place of its notice after an answer; nil = nothing, because a test asks for no more and one that ended says so itself.
    /// The page's words (web: crew.ts).
    func said(_ answer: CrewBox.Answer?) -> String? {
        guard let answer, kind != .test, kind != .ended else { return nil }
        if answer.refused { return "Die Feuerwehr hat deine Antwort nicht angenommen" }
        return (answer.answer == "coming" ? "Du kommst" : "Du kommst nicht") + (answer.sent ? "" : " – noch nicht gesendet")
    }

    /// iOS has the notice of this push.
    mutating func shown(_ push: CrewPush, rang: Bool) {
        if rang { (rung, rangRev) = (max(push.r ?? 0, rung ?? 0), push.rev) }
        if !told.contains(Self.name(push)) { told.append(Self.name(push)) }
    }

    /// Whether a new push takes the notice of an older one away, and with it a tone that still sounds: the end and a new
    /// ring take all, an update takes older updates but not the one that rang.
    func replaces(_ old: CrewPush, by push: CrewPush, rings: Bool) -> Bool {
        guard old.id == push.id else { return false }
        if push.kind == .ended { return kind == .ended && old.rev <= push.rev }
        return rings || (push.kind == .update && old.kind == .update && old.rev < push.rev && old.rev != rangRev)
    }
}

/// How far the phone's clock is from the station's, from the `Date` of its last answer. The phone's own clock can be
/// wrong, and a fresh alarm must not count as old because of it.
struct CrewClock: Codable {
    private var ahead: Double, start: Double

    init(station: Date, phone: Date = Date(), running: Double = CrewClock.running) {
        ahead = station.timeIntervalSince(phone)
        start = phone.timeIntervalSince1970 - running
    }
    /// The station's time. Nil after a restart of the phone or a change of its clock, until the station answers again.
    func now(phone: Date = Date(), running: Double = CrewClock.running) -> Date? {
        abs(phone.timeIntervalSince1970 - running - start) < 30 ? phone.addingTimeInterval(ahead) : nil
    }
    /// A time of the phone's clock as the station would say it, never later than now. Nil like `now`.
    func time(_ at: Date, phone: Date = Date(), running: Double = CrewClock.running) -> Date? {
        now(phone: phone, running: running).map { min(at.addingTimeInterval(ahead), $0) }
    }
    /// Seconds since the phone started; on iOS also while it sleeps.
    fileprivate static var running: Double {
        var time = timespec()
        clock_gettime(CLOCK_MONOTONIC, &time)
        return Double(time.tv_sec) + Double(time.tv_nsec) / 1e9
    }

    /// The `Date` line of an answer.
    static func date(_ line: String?) -> Date? {
        let reader = DateFormatter()
        reader.locale = Locale(identifier: "en_US_POSIX")
        reader.timeZone = TimeZone(secondsFromGMT: 0)
        reader.dateFormat = "EEE, dd MMM yyyy HH:mm:ss zzz"
        return line.flatMap(reader.date)
    }
}
