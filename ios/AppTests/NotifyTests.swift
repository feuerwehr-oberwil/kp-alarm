// The notification extension's own code on the simulator, with the real keychain, app group and notices.
import UserNotifications
import XCTest
@testable import App

@MainActor
final class NotifyTests: XCTestCase {
    private let key = Data(0..<32), box = CrewBox.shared

    override func setUp() async throws {
        box.clear()
        box.begin("ios-simulator", sound: nil)
        CrewSecrets.set(CrewSecret(member: "ios-simulator", key: key, pass: CrewPass(station: "https://station.invalid", cookie: "x")))
        XCTAssertNotNil(AppGroup.folder, "no app group: the app is not signed")
    }
    override func tearDown() async throws { CrewPhone.stop() }

    private func shown(_ kind: String, _ id: String, rev: Int, r: String? = "1", age: TimeInterval = 0, title: String = "Brand mittel", key: Data? = nil) async -> UNNotificationContent {
        let notice = await Lab.shown(Lab.push(kind, id, rev: rev, r: r, age: age, title: title, key: key ?? self.key))
        // «it rang» is noted right after iOS has the notice
        try? await Task.sleep(nanoseconds: 300_000_000)
        return notice
    }
    /// With the alarm's tone; a message has the ordinary one of iOS.
    private func alarms(_ notice: UNNotificationContent) -> Bool { notice.sound != nil && notice.interruptionLevel == .timeSensitive }
    private func receipts() -> [String] { box.waiting().filter { $0.name.hasPrefix("receipts/") }.map { String(decoding: $0.body, as: UTF8.self) } }

    func testAnAlarmRingsOncePerRing() async {
        let first = await shown("alarm", "a", rev: 10)
        XCTAssertNotNil(first.sound)
        XCTAssertEqual(first.interruptionLevel, .timeSensitive)
        XCTAssertEqual([first.title, first.body, first.categoryIdentifier, first.userInfo[CrewAlarm.member] as? String], ["Neuer Alarm", "Tippen zum Antworten", CrewAlarm.category, "ios-simulator"])
        let same = await shown("alarm", "a", rev: 10)
        XCTAssertNil(same.sound)
        XCTAssertEqual(receipts().count, 1, "one receipt per words and ring")

        let update = await shown("update", "a", rev: 30), second = await shown("alarm", "a", rev: 20, r: "2"), again = await shown("alarm", "a", rev: 20, r: "2")
        XCTAssertNil(update.sound)
        XCTAssertNotNil(second.sound, "called again, behind a faster update")
        XCTAssertNil(again.sound)
        XCTAssertEqual([box.alarm("a")?.rev, box.alarm("a")?.rangRev], [30, 20])
        XCTAssertEqual(receipts().count, 3)

        let end = await shown("ended", "a", rev: 31)
        XCTAssertNil(end.sound)
        XCTAssertEqual([end.title, end.categoryIdentifier], ["Beendet: Brand mittel", ""])
        let late = await shown("alarm", "a", rev: 20, r: "3")
        XCTAssertNil(late.sound)
        XCTAssertEqual([late.title, late.categoryIdentifier], ["Beendet: Brand mittel", ""], "it came after the end")
    }

    /// push/cases.json, the same for Android, through all that the extension does.
    func testCases() async throws {
        let file = URL(fileURLWithPath: #filePath).appendingPathComponent("../../../push/cases.json").standardized
        let all = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: Any])
        for one in try XCTUnwrap(all["cases"] as? [[String: Any]]) {
            var key = Data(repeating: 1, count: 32), before = key
            func signIn(_ key: Data) {
                let device = "ios-\(UUID().uuidString)"
                box.begin(device, sound: nil)
                CrewSecrets.set(CrewSecret(member: device, key: key, pass: CrewPass(station: "https://station.invalid", cookie: "x")))
            }
            signIn(key)
            for (n, step) in try XCTUnwrap(one["steps"] as? [[String: Any]]).enumerated() {
                let name = "\(one["name"] ?? ""), step \(n + 1)"
                switch step["do"] as? String {
                case "answer": XCTAssertTrue(box.answer("a", "coming", at: Date(), clock: nil), name); continue
                case "open": box.markOpened("a"); continue
                case "reinstall": (before, key) = (key, Data(repeating: 2, count: 32)); signIn(key); continue
                default: break
                }
                let seal = step["seal"] as? String, secret = CrewSecrets.of(box.member)
                if seal == "no key" { CrewSecrets.set(nil) }
                let push = Lab.push(try XCTUnwrap(step["k"] as? String), "a", rev: try XCTUnwrap(step["rev"] as? Int), r: step["r"].map { "\($0)" }, title: step["title"] as? String ?? "",
                                    key: seal == "broken" ? Data(count: 32) : seal == "old key" ? before : key).mutableCopy() as! UNMutableNotificationContent
                if step["title"] == nil { push.userInfo["c"] = nil; push.userInfo["n"] = nil }
                let notice = await Lab.shown(push)
                // free once «it rang» and the receipt are noted
                CrewBox.unlock(try XCTUnwrap(box.lock(), name))
                XCTAssertEqual(alarms(notice), step["rings"] as? Bool, name)
                XCTAssertEqual(box.alarm("a").map { [$0.kind.rawValue, $0.text.title] }, step["holds"] as? [String], name)
                CrewSecrets.set(secret)
            }
        }
    }

    /// iOS can hand over two pushes at the same time.
    func testTwoAtTheSameTimeRingOnce() async {
        for n in 0..<5 {
            let push = Lab.push("alarm", "p\(n)", rev: 1, key: key)
            async let one = Lab.shown(push), two = Lab.shown(push)
            let both = await [one, two]
            XCTAssertEqual(both.filter { $0.sound != nil }.count, 1)
        }
    }

    /// iOS can call time in the middle of it, also twice: shown once, and the lock is free only when nobody needs it any more.
    func testTheEndOfTheTimeFreesNoLockInUse() async throws {
        let service = NotifyService(), box = self.box
        let push = Lab.push("alarm", "x", rev: 1, key: key)
        let ask = { (id: String) in UNNotificationRequest(identifier: id, content: push, trigger: nil) }
        let kept = await withCheckedContinuation { go in
            service.didReceive(ask("1")) { @Sendable _ in
                service.serviceExtensionTimeWillExpire()
                let other = box.lock(wait: 0)
                if let other { CrewBox.unlock(other) }
                go.resume(returning: other == nil)
            }
        }
        XCTAssertTrue(kept, "«it rang» is not noted yet")
        CrewBox.unlock(try XCTUnwrap(box.lock()))
        XCTAssertEqual(box.alarm("x")?.rang, true)

        // before it got the lock
        box.save(CrewAlarm(id: "x", rev: 0, kind: .alarm, text: .init(), receivedAt: Date()))
        let held = try XCTUnwrap(box.lock()), late = NotifyService(), shown = expectation(description: "shown once"), through = expectation(description: "through")
        DispatchQueue.global().async {
            late.didReceive(ask("2")) { @Sendable _ in shown.fulfill() }
            through.fulfill()
        }
        try await Task.sleep(nanoseconds: 500_000_000)
        late.serviceExtensionTimeWillExpire()
        await fulfillment(of: [shown], timeout: 5)
        CrewBox.unlock(held)
        await fulfillment(of: [through], timeout: 10)
        CrewBox.unlock(try XCTUnwrap(box.lock(wait: 0), "free again"))
        XCTAssertEqual(box.alarm("x")?.rev, 1)
        XCTAssertEqual(box.alarm("x")?.rang, false, "the next push rings")
    }

    /// The app was closed between the button and the network: the next start that nobody sees gives the answer to iOS.
    func testAnAnswerThatWasCutOffGoesToIosOnTheNextWake() async throws {
        XCTAssertTrue(box.answer("w", "coming", at: Date(), clock: nil))
        let mark = try XCTUnwrap(box.waiting().first).mark
        _ = await CrewPhone.report()
        let there = await CrewSender.shared.later.allTasks.compactMap(\.taskDescription)
        XCTAssertTrue(there.contains(mark), "\(there)")
    }

    /// The notice of a test, pressed when the alarm is real already.
    func testHeardSaysNothingAboutARealAlarm() async {
        _ = await shown("test", "h", rev: 1)
        XCTAssertTrue(CrewPhone.keep("h", "coming", r: 1, at: Date(), member: box.member, heard: true))
        _ = await shown("alarm", "h", rev: 2, r: "11")
        XCTAssertFalse(CrewPhone.keep("h", "coming", r: 1, at: Date(), member: box.member, heard: true))
        XCTAssertNil(box.answer("h"))
        XCTAssertTrue(CrewPhone.keep("h", "coming", r: 11, at: Date(), member: box.member, heard: false, rev: 1))
        XCTAssertEqual([box.answer("h")?.rev], [1], "the notice says which words it showed, not what came since")
        XCTAssertEqual(box.answer("h")?.test, false)
    }

    /// The page knew from the station that it is real, and the push comes after the answer: it waits for a network.
    func testAnAnswerToTheRealAlarmOutlivesItsPush() async {
        _ = await shown("test", "q", rev: 1)
        XCTAssertTrue(CrewPhone.keep("q", "not_coming", r: 1, at: Date(), member: box.member, heard: false, rev: 2))
        let real = await shown("alarm", "q", rev: 2, r: "11")
        XCTAssertNotNil(real.sound, "it rings all the same")
        XCTAssertEqual(box.answer("q")?.answer, "not_coming")
        XCTAssertEqual(box.unsent().map(\.alarmId).filter { $0 == "q" }, ["q"])
    }

    /// The alarm goes on by a newer word: a late «ended» of before is no end.
    func testAnOldEndBehindANewerAlarm() async {
        _ = await shown("ended", "o", rev: 12)
        _ = await shown("alarm", "o", rev: 20)
        let old = await shown("ended", "o", rev: 12)
        XCTAssertNil(old.sound)
        XCTAssertEqual([old.title, old.categoryIdentifier], ["Neuer Alarm", CrewAlarm.category])
    }

    /// The keychain lost the key: it rings all the same, and the same session gets a new key without losing anything.
    func testALostKeyIsMadeAnew() async throws {
        let pass = CrewPass(station: "https://station.invalid", cookie: "y")
        XCTAssertTrue(CrewPhone.begin(pass))
        let member = box.member, key = try XCTUnwrap(CrewSecrets.of(member)?.key)
        _ = await shown("alarm", "k", rev: 1, key: key)
        CrewSecrets.set(nil)
        let blind = await shown("alarm", "k", rev: 1, key: key)
        XCTAssertNotNil(blind.sound)
        XCTAssertTrue(CrewPhone.begin(pass))
        XCTAssertEqual(box.member, member)
        XCTAssertNotNil(box.alarm("k"))
        XCTAssertNotEqual(CrewSecrets.of(member)?.key, key)
        // another session starts empty
        CrewSecrets.set(nil)
        XCTAssertTrue(CrewPhone.begin(CrewPass(station: pass.station, cookie: "z")))
        XCTAssertNotEqual(box.member, member)
        XCTAssertNil(box.alarm("k"))
    }

    /// A tap on it opens the page that the station named.
    func testAMessageSaysItsPage() async {
        let push = Lab.push("message", "m", rev: 1, page: "events", key: key), notice = await Lab.shown(push)
        XCTAssertFalse(alarms(notice))
        XCTAssertEqual(notice.userInfo[CrewAlarm.page] as? String, "events")
    }

    /// It rings like an alarm and asks for no answer.
    func testATestHasOneButton() async {
        let test = await shown("test", "t", rev: 1)
        XCTAssertNotNil(test.sound)
        XCTAssertEqual(test.interruptionLevel, .timeSensitive)
        XCTAssertEqual([test.title, test.body, test.categoryIdentifier], ["Test – niemand muss kommen", "Brand mittel\nMusterdorf, Teststrasse 37\nHalte ihn gedrückt und tippe auf «Gehört».", CrewAlarm.testCategory])
        let known = await UNUserNotificationCenter.current().notificationCategories()
        func buttons(_ id: String) -> [String] { known.first { $0.identifier == id }?.actions.map(\.title) ?? [] }
        XCTAssertEqual(buttons(test.categoryIdentifier), ["Gehört"])
        XCTAssertEqual(buttons(CrewAlarm.category), ["Ich komme", "Ich komme nicht"])
        // the same id in earnest
        let alarm = await shown("alarm", "t", rev: 2, r: "2")
        XCTAssertNotNil(alarm.sound)
        XCTAssertEqual([alarm.title, alarm.categoryIdentifier], ["Neuer Alarm", CrewAlarm.category])
    }

    func testAnUpdateWithoutItsAlarmRings() async {
        let update = await shown("update", "b", rev: 5)
        XCTAssertNotNil(update.sound)
    }

    /// Nobody can vouch for it: it rings, and nothing that is kept changes.
    func testAPushThatDoesNotOpenRings() async {
        let end = await shown("ended", "c", rev: 1, key: Data(1..<33))
        XCTAssertNil(end.sound)
        for kind in ["alarm", "update"] {
            let notice = await shown(kind, "c", rev: 1, key: Data(1..<33))
            XCTAssertNotNil(notice.sound, kind)
            XCTAssertEqual([notice.title, notice.body, notice.categoryIdentifier], ["Alarm", "App öffnen für die Angaben.", ""])
            XCTAssertNil(notice.userInfo[CrewAlarm.member])
        }
        XCTAssertNil(box.alarm("c"))
        XCTAssertTrue(receipts().isEmpty)
    }

    func testAnOldPushIsQuietOnlyByTheStationsClock() async {
        let unknown = await shown("alarm", "d", rev: 1, age: 700)
        XCTAssertNotNil(unknown.sound)
        box.clock = CrewClock(station: Date())
        let old = await shown("alarm", "e", rev: 1, age: 700)
        XCTAssertNil(old.sound)
        XCTAssertNotNil(box.alarm("e"), "the page still shows it")
    }

    func testMutedAndSignedOutPhonesAreQuiet() async {
        box.setup.mute(Date().addingTimeInterval(-1))
        let over = await shown("alarm", "h", rev: 1)
        XCTAssertNotNil(over.sound, "the time is over")
        box.setup.mute(Date().addingTimeInterval(3600))
        let muted = await shown("alarm", "f", rev: 1)
        XCTAssertNil(muted.sound)
        XCTAssertEqual(box.alarm("f")?.rang, false)
        CrewPhone.stop()
        let out = await shown("alarm", "g", rev: 1)
        XCTAssertNil(out.sound)
        XCTAssertEqual(out.title, "Dieses iPhone ist abgemeldet")
    }

    /// A receipt that iOS holds for the extension does not leave after the sign-out.
    func testASignOutTakesWaitingReceiptsBack() async throws {
        let name = UUID().uuidString, id = CrewCall.receiptTransfers + name
        XCTAssertTrue(box.sends(name))
        let file = try XCTUnwrap(box.receipt(XCTUnwrap(CrewPush(Lab.push("alarm", "r", rev: 1, key: key).userInfo)), rang: true))
        let session = URLSession(configuration: CrewCall.transfers(id)), pass = CrewPass(station: "https://station.invalid", cookie: "x")
        let item = CrewBox.Waiting(name: "receipts/r", member: box.member, method: "POST", path: "/api/crew/receipts", body: Data(), at: Date())
        let task = try XCTUnwrap(CrewCall.transfer(item, file, in: session, pass))
        task.earliestBeginDate = Date().addingTimeInterval(3600)
        task.resume()
        let before = await session.allTasks.count
        XCTAssertEqual(before, 1)
        CrewPhone.stop()
        XCTAssertTrue(box.strays().contains(name))
        for _ in 0..<40 where task.state != .completed { try await Task.sleep(nanoseconds: 500_000_000) }
        XCTAssertEqual(task.state, .completed)
    }

    /// Without Apple's permission in the build the phone never asks for the critical sound.
    func testLoudNeedsThePermission() async {
        let checks = await CrewPhone.checks()
        XCTAssertEqual(checks["loud"], false)
        XCTAssertNotNil(checks["time_sensitive"])
        let notice = await shown("alarm", "l", rev: 1)
        XCTAssertEqual(notice.interruptionLevel, .timeSensitive)
    }

    /// iOS looks for the tone of a notice from an extension in the app group.
    func testTheSoundsAreWhereIosLooks() throws {
        CrewSound.share()
        XCTAssertEqual(CrewSound.all.first?.id, CrewAlarm.sound)
        XCTAssertEqual(CrewSound.all.count, 5)
        let folder = try XCTUnwrap(AppGroup.folder).appendingPathComponent("Library/Sounds")
        for sound in CrewSound.all { XCTAssertTrue(FileManager.default.fileExists(atPath: folder.appendingPathComponent("\(sound.id).wav").path), sound.id) }
    }
}
