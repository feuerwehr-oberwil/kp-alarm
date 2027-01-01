import Foundation
import XCTest
@testable import Crew

/// What the server and the Android app test against too.
private func shared<T: Decodable>(_ name: String) throws -> T {
    try JSONDecoder().decode(T.self, from: Data(contentsOf: URL(fileURLWithPath: #filePath).appendingPathComponent("../../../../../push/\(name)").standardized))
}

final class CrewPushTests: XCTestCase {
    private struct Vector: Decodable {
        struct Push: Decodable { var payload: [String: String] }
        var payload: [String: String], without_r: Push
    }
    private let vector: Vector = try! shared("push_vector.json")
    private var key: Data { Data(0..<32) }
    private let now = Date(timeIntervalSince1970: 1_798_542_010)

    private func push(_ kind: String, rev: Int = 10, r: String? = "1", ts: Double? = nil) -> CrewPush {
        var data = ["v": "1", "id": "a", "rev": String(rev), "k": kind, "ts": String(Int(ts ?? now.timeIntervalSince1970))]
        data["r"] = r
        return CrewPush(data)!
    }
    private func held(_ kind: CrewPush.Kind = .alarm, rev: Int = 10, rang: Bool = true) -> CrewAlarm {
        CrewAlarm(id: "a", rev: rev, kind: kind, text: .init(title: "Alt"), receivedAt: now, rung: rang ? 1 : nil, rangRev: rang ? rev : nil)
    }

    func testVector() throws {
        for payload in [vector.payload, vector.without_r.payload] {
            let text = try XCTUnwrap(CrewPush(payload)?.open(key))
            XCTAssertEqual(text, .init(title: "Brand mittel, Teststrasse 37", address: "Musterdorf, Teststrasse 37", text: "Rauch aus Dachstock – Übung", group: "Alarmgruppe 1", lat: 47.5, lng: 7.5))
        }
        XCTAssertEqual([CrewPush(vector.payload)?.r, CrewPush(vector.without_r.payload)?.r], [1, nil])
    }

    /// Every part that stands in the open is signed; a wrong key or a cut text opens nothing.
    func testChangedPushDoesNotOpen() {
        for (name, value) in [("id", "test-0002"), ("rev", "3"), ("k", "ended"), ("ts", "1798542001"), ("r", "2"), ("r", nil), ("n", "AAECAwQFBgcICQoM"), ("c", "AAAA"), ("c", "?")] as [(String, String?)] {
            var changed = vector.payload
            changed[name] = value
            XCTAssertNil(CrewPush(changed)?.open(key), name)
        }
        XCTAssertNil(CrewPush(vector.payload)?.open(Data(repeating: 1, count: 32)))
        XCTAssertNil(CrewPush(vector.payload)?.open(nil))
    }

    func testOnlyCrewPushes() {
        XCTAssertNil(CrewPush(["url": "/", "title": "Neu"]))
        XCTAssertEqual(CrewPush(["v": "2", "id": "a", "k": "something new"])?.kind, .alarm)
    }

    /// push/cases.json by the rules alone; AppTests run the same through the extension.
    func testCases() throws {
        struct Cases: Decodable {
            struct Case: Decodable { var name: String, steps: [Step] }
            struct Step: Decodable {
                var `do`: String?, k: String?, rev: Int?, r: Ring?, title: String?, seal: String?, rings: Bool?, holds: [String]?
            }
            /// a number, or what is none
            struct Ring: Decodable {
                var text: String
                init(from decoder: Decoder) throws {
                    let one = try decoder.singleValueContainer()
                    text = try (try? one.decode(Int.self)).map(String.init) ?? one.decode(String.self)
                }
            }
            var cases: [Case]
        }
        let all: Cases = try shared("cases.json")
        XCTAssertGreaterThan(all.cases.count, 20)
        for one in all.cases {
            var known: CrewAlarm?, answered = false, opened = false
            for (n, step) in one.steps.enumerated() {
                let name = "\(one.name), step \(n + 1)"
                guard let kind = step.k else {
                    switch step.do {
                    case "answer": answered = true
                    case "open": opened = true
                    case "reinstall": (known, answered, opened) = (nil, false, false)
                    default: XCTFail(name)
                    }
                    continue
                }
                var data = ["v": "1", "id": "a", "rev": String(step.rev ?? 0), "k": kind]
                data["r"] = step.r?.text
                if step.title != nil { data["c"] = "sealed" }
                let push = CrewPush(data)!, rings: Bool
                if step.seal != nil || push.kind == .check { rings = push.kind != .ended && push.kind != .check } else {
                    if push.turnsReal(known) { (answered, opened) = (false, false) }
                    rings = push.rings(known, answered: answered, opened: opened, now: now)
                    if rings, push.calls { opened = false }
                    if push.kind != .message {
                        known = .after(push, .init(title: step.title ?? ""), known: known, now: now)
                        known?.shown(push, rang: rings)
                    }
                }
                XCTAssertEqual(rings, step.rings, name)
                XCTAssertEqual(known.map { [$0.kind.rawValue, $0.text.title] }, step.holds, name)
            }
        }
    }

    func testMutedPhoneIsQuiet() {
        for kind in ["alarm", "test", "update"] { XCTAssertFalse(push(kind).rings(nil, muted: true, now: now), kind) }
        XCTAssertTrue(push("update", rev: 11).rings(held(rang: false), now: now), "on again while the alarm still runs")
    }

    /// Not noted as rung: the next push for the alarm rings.
    func testAlarmThatIosNeverGotRingsAgain() {
        let lost = CrewAlarm.after(push("alarm"), .init(), known: nil, now: now)
        XCTAssertFalse(lost.rang)
        XCTAssertTrue(push("alarm").rings(lost, now: now))
        XCTAssertFalse(push("update", rev: 11).rings(lost, answered: true, now: now), "answered on the page before it came")
        XCTAssertTrue(push("update", rev: 11).rings(lost, now: now))
    }

    func testANoticeGoesForTheEndAndForANewRingAndTheOneThatRangStaysForAnUpdate() {
        var rang = CrewAlarm(id: "a", rev: 11, kind: .alarm, text: .init(), receivedAt: now, rung: 1, rangRev: 11)
        func gone(_ old: CrewPush, _ new: CrewPush, rings: Bool = false) -> Bool { rang.replaces(old, by: new, rings: rings) }
        XCTAssertFalse(gone(push("update", rev: 11), push("update", rev: 13)))
        XCTAssertTrue(gone(push("update", rev: 12), push("update", rev: 13)))
        XCTAssertFalse(gone(push("alarm", rev: 10), push("update", rev: 13)))
        XCTAssertFalse(gone(push("alarm", rev: 11), push("ended", rev: 12)), "an old end of an alarm that went on")
        rang.kind = .ended
        XCTAssertTrue(gone(push("update", rev: 11), push("ended", rev: 13)))
        XCTAssertTrue(gone(push("alarm", rev: 11), push("ended", rev: 11)))
        XCTAssertTrue(gone(push("alarm", rev: 11), push("alarm", rev: 11, r: "2"), rings: true))
    }

    func testOldPushIsQuiet() {
        let sent = now.timeIntervalSince1970
        XCTAssertTrue(push("alarm", ts: sent - 599).rings(nil, now: now))
        XCTAssertFalse(push("alarm", ts: sent - 601).rings(nil, now: now))
        XCTAssertTrue(push("alarm", ts: sent + 3600).rings(nil, now: now), "a phone whose clock is late still rings")
        XCTAssertTrue(CrewPush(["v": "1", "id": "a", "k": "alarm"])!.rings(nil, now: now), "no time, no reason for silence")
    }

    func testNewestRevisionHasTheWords() {
        let first = CrewAlarm.after(push("alarm"), .init(title: "Brand"), known: nil, now: now)
        let better = CrewAlarm.after(push("update", rev: 12), .init(title: "Brand gross"), known: first, now: now)
        XCTAssertEqual([better.text.title, better.kind.rawValue], ["Brand gross", "alarm"])
        XCTAssertEqual(CrewAlarm.after(push("update", rev: 11), .init(title: "Brand klein"), known: better, now: now).text.title, "Brand gross")
    }

    /// The station counts one result per words and ring; only a tone after all is news.
    func testOneReceiptPerWordsAndRing() {
        XCTAssertTrue(CrewAlarm.tells(push("alarm"), rang: false, known: nil))
        var quiet = CrewAlarm.after(push("alarm"), .init(), known: nil, now: now)
        quiet.shown(push("alarm"), rang: false)
        XCTAssertFalse(CrewAlarm.tells(push("alarm"), rang: false, known: quiet))
        XCTAssertTrue(CrewAlarm.tells(push("alarm"), rang: true, known: quiet))
        XCTAssertTrue(CrewAlarm.tells(push("update", rev: 11), rang: false, known: quiet))
        XCTAssertTrue(CrewAlarm.tells(push("alarm", r: "2"), rang: false, known: quiet))
    }

    func testAnAnswerLooksSentOnlyOnceTheStationHasIt() {
        var answer = CrewBox.Answer(alarmId: "a", answer: "coming", at: now, after: nil)
        XCTAssertNil(held().said(nil))
        XCTAssertEqual(held().said(answer), "Du kommst – noch nicht gesendet")
        answer.sent = true
        XCTAssertEqual(held().said(answer), "Du kommst")
        XCTAssertNil(held(.ended).said(answer))
        XCTAssertNil(held(.test).said(answer))
    }

    func testLockScreenSaysNeitherTypeNorAddressOfAnAlarm() {
        let text = CrewPush.Text(title: "Brand", address: "Teststrasse 1", text: "Schlüssel beim Nachbarn", group: "Gruppe 1")
        XCTAssertEqual(push("alarm").words(text, .alarm).title, "Neuer Alarm")
        XCTAssertEqual(push("alarm").words(text, .alarm).body, "Tippen zum Antworten")
        XCTAssertEqual(push("update").words(text, .alarm).title, "Neue Angaben zum Alarm")
        for kind in ["test", "ended"] {
            let shown = push(kind).words(text, push(kind).kind)
            XCTAssertTrue(shown.title.contains("Brand") || shown.body.contains("Brand"), kind)
            XCTAssertTrue(shown.body.contains("Teststrasse 1"), kind)
            XCTAssertFalse((shown.title + shown.body).contains("Schlüssel"), kind)
        }
    }

    /// A test and its news say so; an alarm behind a test of the same id is an alarm.
    func testOnlyATestSaysThatNobodyHasToCome() {
        let text = CrewPush.Text(title: "Probe", address: "Teststrasse 1"), known = CrewAlarm.after(push("test"), text, known: nil, now: now)
        let real = CrewAlarm.after(push("alarm"), text, known: nil, now: now)
        func title(_ push: CrewPush, _ known: CrewAlarm?) -> String { push.words(text, CrewAlarm.after(push, text, known: known, now: now).kind).title }
        for push in [push("test"), push("update", rev: 11)] { XCTAssertEqual(title(push, known), "Test – niemand muss kommen") }
        XCTAssertEqual(push("test").words(text, .test).body, "Probe\nTeststrasse 1\nHalte ihn gedrückt und tippe auf «Gehört».")
        XCTAssertEqual(title(push("alarm", rev: 11), known), "Neuer Alarm")
        XCTAssertEqual(title(push("alarm", rev: 9, r: "11"), known), "Neuer Alarm", "its words are older, its ring is not")
        XCTAssertEqual(title(push("update", rev: 11), real), "Neue Angaben zum Alarm")
        XCTAssertEqual(title(push("update"), nil), "Neue Angaben zum Alarm", "news of something unknown is an alarm")
        XCTAssertTrue(push("test").rings(nil, now: now))
    }

    /// Two hours wrong in either direction: the station's time decides.
    func testWrongPhoneClock() throws {
        let sent = now.timeIntervalSince1970
        for wrong in [-7200.0, 7200] {
            let phone = now.addingTimeInterval(wrong), clock = CrewClock(station: now, phone: phone, running: 500)
            let later = { (s: Double) in clock.now(phone: phone.addingTimeInterval(s), running: 500 + s) }
            XCTAssertTrue(push("alarm", ts: sent).rings(nil, now: later(300)))
            XCTAssertFalse(push("alarm", ts: sent).rings(nil, now: later(700)))
            XCTAssertNil(clock.now(phone: phone.addingTimeInterval(3600), running: 510), "somebody set the clock")
            XCTAssertNil(clock.now(phone: phone.addingTimeInterval(60), running: 20), "the phone started anew")
        }
        XCTAssertTrue(push("alarm", ts: sent - 9999).rings(nil, now: nil), "time not known: it rings")
        XCTAssertEqual(CrewClock.date("Tue, 29 Dec 2026 11:00:10 GMT"), now)
        XCTAssertNil(CrewClock.date("gestern"))
    }
}

final class CrewBoxTests: XCTestCase {
    private let box = CrewBox(FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString))
    override func setUp() { box.begin("phone-0001", sound: nil) }
    private let now = Date(timeIntervalSince1970: 1_798_542_000.125)
    override func tearDown() { try? FileManager.default.removeItem(at: box.folder) }

    /// Receipts that iOS holds outlive the sign-in in the list, and only those of another one are strays.
    func testReceiptsOfAnOldSignInAreFound() {
        XCTAssertTrue(box.sends("one"))
        XCTAssertEqual(box.strays(), [])
        box.clear()
        XCTAssertEqual(box.strays(), ["one"], "signed out")
        box.begin("phone-0002", sound: nil)
        XCTAssertTrue(box.sends("two"))
        XCTAssertEqual(box.strays(), ["one"], "somebody else signed in")
        box.arrived("two")
        box.tidy(now: Date().addingTimeInterval(CrewBox.keepsWaiting - 60))
        XCTAssertEqual(box.strays(), ["one"])
        box.tidy(now: Date().addingTimeInterval(CrewBox.keepsWaiting + 60))
        XCTAssertEqual(box.strays(), [])
    }

    func testAnswerWaitsUntilTheStationHasIt() throws {
        XCTAssertTrue(box.answer("../x/1", "coming", at: now, clock: nil))
        let first = try XCTUnwrap(box.waiting(now: now).first)
        XCTAssertEqual([first.method, first.path], ["PUT", "/api/crew/alarms/%2E%2E%2Fx%2F1/answer"])
        XCTAssertEqual(String(decoding: first.body, as: UTF8.self), #"{"answer":"coming","at":"2026-12-29T11:00:00.125Z"}"#)

        // changed while the first one is on its way: the late word about it does not settle the new one
        // …also when the clock went back an hour, and the station still gets a later time
        box.answer("../x/1", "not_coming", at: now.addingTimeInterval(-3600), clock: nil)
        box.settle(first.name, press: first.press)
        let second = try XCTUnwrap(box.waiting(now: now).first)
        XCTAssertEqual(String(decoding: second.body, as: UTF8.self), #"{"answer":"not_coming","at":"2026-12-29T11:00:00.126Z"}"#)
        XCTAssertEqual(box.answer("../x/1")?.sent, false)
        box.settle(second.name, press: second.press)
        XCTAssertEqual(box.answer("../x/1")?.sent, true)
        XCTAssertEqual(box.unsent().count, 0)
        XCTAssertEqual(box.answer("../x/1")?.answer, "not_coming", "the page still shows it")
        // the words that it was given to, by the page's word; an earlier version kept none
        box.answer("../x/1", "coming", at: now, rev: 7, test: true, clock: nil)
        XCTAssertTrue(String(decoding: try XCTUnwrap(box.waiting(now: now).first).body, as: UTF8.self).hasSuffix(#""rev":7,"test":true}"#))
    }

    /// The corrected words can come before the real call.
    func testHeardForATestWithCorrectedWordsIsStillAnAnswerToTheTest() throws {
        let words = try XCTUnwrap(CrewPush(["v": "1", "id": "a", "rev": "30", "k": "update", "ts": "1798542000"]))
        let test = CrewAlarm(id: "a", rev: 10, kind: .test, text: .init(title: "Probe"), receivedAt: now)
        box.save(CrewAlarm.after(words, .init(title: "Neu"), known: test, now: now))
        box.answer("a", "coming", at: now, clock: nil)
        XCTAssertEqual(box.answer("a")?.rev, 30)
        XCTAssertEqual(box.answer("a")?.test, true)
    }

    func testRefusedAnswerIsNotSentAndNotTriedAgain() throws {
        box.answer("a", "coming", at: now, clock: nil)
        let waiting = try XCTUnwrap(box.waiting(now: now).first)
        box.settle(waiting.name, press: waiting.press, refused: true)
        XCTAssertTrue(box.waiting(now: now).isEmpty)
        XCTAssertEqual([box.answer("a")?.sent, box.answer("a")?.refused], [false, true])
        box.answer("a", "not_coming", at: now, clock: nil)
        XCTAssertEqual(box.waiting(now: now).count, 1, "a new press is a new try")
    }

    /// The phone's clock is an hour late or early, or it is not known: the last press has the newest time for the station.
    func testLastPressIsTheNewestForTheStation() throws {
        for wrong in [-3600.0, 3600] {
            let phone = { (s: Double) in self.now.addingTimeInterval(s + wrong) }
            let clock = CrewClock(station: now, phone: phone(0), running: 500), id = "\(wrong)"
            // two presses before the station's time is known, one of them already with iOS
            box.answer(id, "coming", at: phone(-20), clock: nil)
            let held = try XCTUnwrap(box.waiting(now: phone(0)).first { $0.path.contains(CrewCall.answer(id)!) })
            box.answer(id, "not_coming", at: phone(-10), clock: nil)
            // the station's time as it is at the press
            XCTAssertEqual(try XCTUnwrap(clock.time(phone(-10), phone: phone(0), running: 500)).timeIntervalSince(now), -10, accuracy: 0.01)
            XCTAssertEqual(clock.time(phone(99), phone: phone(0), running: 500), now, "never in the station's future")
            let sent = try XCTUnwrap(box.waiting(now: phone(0)).first { $0.path.contains(CrewCall.answer(id)!) })
            XCTAssertNotEqual(sent.press, held.press)
            XCTAssertGreaterThan(sent.at, held.at)
            XCTAssertTrue(CrewBox.Waiting.stale(held.mark, [sent]), "iOS gives it back before the newer one goes")
            XCTAssertFalse(CrewBox.Waiting.stale(sent.mark, [sent]) || CrewBox.Waiting.stale("back", [sent]))
        }
    }

    func testPressGetsTheStationsTimeOnceItIsKnown() throws {
        let start = Date(), ahead = CrewClock(station: start.addingTimeInterval(-3600), phone: start)
        box.answer("a", "coming", at: start, clock: nil)
        let raw = try XCTUnwrap(box.answer("a"))
        box.correct(nil)
        XCTAssertEqual(box.answer("a")?.at, raw.at, "still unknown")
        box.correct(ahead)
        let exact = try XCTUnwrap(box.answer("a"))
        XCTAssertEqual(exact.at.timeIntervalSince(start), -3600, accuracy: 1)
        XCTAssertNotEqual(exact.press, raw.press, "what iOS holds with the old time is stale")
        box.correct(ahead)
        XCTAssertEqual(box.answer("a")?.at, exact.at, "once")
        // a later press, made after a restart of the phone: not known again, and still newer when it is
        box.answer("a", "not_coming", at: start.addingTimeInterval(-9000), clock: nil)
        box.correct(ahead)
        XCTAssertGreaterThan(try XCTUnwrap(box.answer("a")).at, exact.at)
        XCTAssertLessThan(try XCTUnwrap(box.answer("a")).at.timeIntervalSince(start), -3590)
    }

    /// The order is one per alarm: a press for another alarm changes nothing here.
    func testEachAlarmHasItsOwnOrder() {
        box.answer("a", "coming", at: now, clock: nil)
        box.answer("b", "not_coming", at: now.addingTimeInterval(-60), clock: nil)
        box.answer("b", "coming", at: now.addingTimeInterval(-50), clock: nil)
        XCTAssertEqual(box.answer("a")?.at, now)
        XCTAssertEqual(box.answer("b")?.at, now.addingTimeInterval(-50))
    }

    /// «Gehört» is still on its way when the test becomes real and the member answers that.
    func testTheAnswerToATestSettlesNoRealOne() throws {
        box.answer("a", "coming", at: now, clock: nil)
        let test = try XCTUnwrap(box.waiting(now: now).first)
        box.forgetOpened("a", answer: true)
        box.answer("a", "not_coming", at: now, clock: nil)
        box.settle(test.name, press: test.press, holds: "coming")
        XCTAssertEqual(box.answer("a")?.answer, "not_coming")
        XCTAssertEqual(box.answer("a")?.sent, false)
        XCTAssertTrue(CrewBox.Waiting.stale(test.mark, box.waiting(now: now)))
    }

    /// Between the look at an old answer and its end, the extension must not meet a new one under the same name.
    func testAnAnswerWaitsForTheExtension() throws {
        let box = self.box, held = try XCTUnwrap(box.lock()), pressed = expectation(description: "pressed")
        DispatchQueue.global().async {
            XCTAssertTrue(box.press("a", "coming", at: Date(), rev: 2, heard: false))
            pressed.fulfill()
        }
        usleep(200_000)
        XCTAssertNil(box.answer("a"), "the extension is still at it")
        CrewBox.unlock(held)
        wait(for: [pressed], timeout: 5)
        XCTAssertEqual(box.answer("a")?.test, false)
    }

    /// The alarm turned real while the press for the test waited for the extension.
    func testAHeardThatWaitedIsNoWordAboutTheRealAlarm() throws {
        let box = self.box, held = try XCTUnwrap(box.lock()), pressed = expectation(description: "pressed")
        box.save(CrewAlarm(id: "a", rev: 1, kind: .test, text: .init(title: "Test"), receivedAt: now))
        DispatchQueue.global().async {
            XCTAssertFalse(box.press("a", "coming", at: Date(), rev: 1, heard: true))
            pressed.fulfill()
        }
        usleep(200_000)
        box.save(CrewAlarm(id: "a", rev: 2, kind: .alarm, text: .init(title: "Brand"), receivedAt: now))
        box.forgetOpened("a", answer: true)
        CrewBox.unlock(held)
        wait(for: [pressed], timeout: 5)
        XCTAssertNil(box.answer("a"))
    }

    func testAnAnswerTakesNoNoticeOfANewerRing() throws {
        func push(_ r: String) throws -> CrewPush { try XCTUnwrap(CrewPush(["v": "1", "id": "a", "rev": "9", "k": "alarm", "r": r])) }
        XCTAssertEqual(try ["", "1", "3", "11"].map { try push($0).answered(3) }, [true, true, true, false])
        var alarm = CrewAlarm.after(try push("11"), .init(title: "Brand"), known: nil)
        alarm.shown(try push("12"), rang: true)
        XCTAssertEqual(alarm.newest, 12)
    }

    func testTheStationsAnswerCounts() throws {
        box.answer("a", "coming", at: now, clock: nil)
        let waiting = try XCTUnwrap(box.waiting(now: now).first)
        box.settle(waiting.name, press: waiting.press, holds: CrewCall.holds(Data(#"{"id":"a","my_answer":"not_coming"}"#.utf8)))
        XCTAssertEqual(box.answer("a")?.answer, "not_coming")
        XCTAssertNil(CrewCall.holds(Data(#"{"my_answer":null}"#.utf8)))
        XCTAssertNil(CrewCall.holds(Data("<html>".utf8)))
    }

    /// The station can have taken a write whose answer got lost.
    func testAnOlderConfirmationEndsWhenAWriteStarts() {
        let loud = CrewBox.Told(token: "t", muted: false, checks: [:]), muted = CrewBox.Told(token: "t", muted: true, checks: [:])
        box.tells(); box.told(loud)
        XCTAssertTrue(box.registered(loud))
        box.tells()   // «muted»; no answer comes
        XCTAssertFalse(box.registered(loud), "on again without a network")
        box.told(muted)
        XCTAssertFalse(box.registered(loud))
        XCTAssertFalse(box.registered(.init(build: 2, token: "t", muted: true, checks: [:])), "the app was updated")
        box.told(.init(token: nil, muted: false, checks: [:]))
        XCTAssertFalse(box.registered(.init(token: nil, muted: false, checks: [:])), "no token, no push")
        let end = Date().addingTimeInterval(3600)
        box.told(.init(token: "t", muted: true, mutedUntil: end, checks: [:]))
        XCTAssertFalse(box.registered(loud), "on again before its end: the station has to hear it")
        XCTAssertTrue(box.registered(loud, at: end), "over by itself, and the station knew the end")
    }

    /// Work that began under one sign-in ends there, also when the same person signs in again.
    func testNothingCrossesASignIn() throws {
        let old = box.mine
        old.answer("a", "coming", at: now, clock: nil)
        old.save(CrewAlarm(id: "a", rev: 1, kind: .alarm, text: .init(title: "Brand"), receivedAt: now, rung: 1, rangRev: 1))
        box.begin("phone-0002", sound: "horn")
        XCTAssertFalse(old.active)
        XCTAssertTrue(box.active)
        // the extension and an answer button that were still at work
        old.save(CrewAlarm(id: "b", rev: 1, kind: .alarm, text: .init(title: "Brand"), receivedAt: now, rung: 1, rangRev: 1))
        old.answer("b", "coming", at: now, clock: nil)
        old.receipt(CrewPush(["v": "1", "id": "b", "rev": "1", "k": "alarm"])!, rang: true, now: now)
        XCTAssertTrue(box.alarms().isEmpty && box.waiting(now: now).isEmpty)
        box.tidy()
        XCTAssertFalse(FileManager.default.fileExists(atPath: old.home.path))
        box.answer("c", "coming", at: now, clock: nil)
        box.tidy()
        XCTAssertEqual(box.waiting(now: now).map(\.member), ["phone-0002"])
    }

    func testOnePushAtATime() throws {
        let first = try XCTUnwrap(box.lock())
        XCTAssertNil(box.lock(wait: 0.1), "the push goes on without it")
        CrewBox.unlock(first)
        CrewBox.unlock(try XCTUnwrap(box.lock(wait: 0.1)))
    }

    /// Files as the build before `r` wrote them: an old alarm is none, so it rings again; an old receipt goes out as it is.
    func testFilesOfTheBuildBefore() throws {
        func put(_ name: String, _ text: String) throws {
            let file = box.home.appendingPathComponent(name)
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(text.utf8).write(to: file)
        }
        for kind in ["alarm", "standdown"] {
            try put("alarms/\(CrewBox.name("a")).json", #"{"id":"a","rev":10,"kind":"\#(kind)","text":{"title":"Alt","address":"","text":"","group":""},"receivedAt":820234800,"rangRev":10,"told":[10]}"#)
            XCTAssertNil(box.alarm("a"), kind)
        }
        XCTAssertTrue(box.alarms().isEmpty)
        let old = #"[{"alarm_id":"a","rev":10,"device_id":"phone-0001","received_at":"2026-12-29T11:00:00.125Z","rang":true}]"#
        try put("receipts/old.json", old)
        try put("receipts/broken.json", "[{}]")
        try put("answers/broken.json", "{}")
        XCTAssertEqual(box.waiting(now: now).map { String(decoding: $0.body, as: UTF8.self) }, [old])
        try put("area.json", #"{"areas":[[[[7.5,47.5],[7.6,47.5],[7.6,47.6]]]],"inside":true}"#)
        XCTAssertEqual(box.area?.inside, true)
        box.save(CrewAlarm(id: "a", rev: 11, kind: .alarm, text: .init(title: "Neu"), receivedAt: now))
        XCTAssertEqual(box.alarm("a")?.text.title, "Neu")
        try Data(#"{"deviceId":"phone-0001","signedOut":false,"token":"t","told":{"token":"t","muted":false,"checks":{"loud":false}}}"#.utf8).write(to: box.folder.appendingPathComponent("setup.json"))
        XCTAssertTrue(box.active)
    }

    func testReceipt() throws {
        let push = CrewPush(["v": "1", "id": "a", "rev": "7", "k": "alarm", "r": "2"])!
        XCTAssertNotNil(box.receipt(push, rang: true, now: now))
        let waiting = try XCTUnwrap(box.waiting(now: now).first)
        XCTAssertEqual(String(decoding: try JSONSerialization.data(withJSONObject: JSONSerialization.jsonObject(with: waiting.body), options: .sortedKeys), as: UTF8.self),
                       #"[{"alarm_id":"a","device_id":"phone-0001","r":2,"rang":true,"received_at":"2026-12-29T11:00:00.125Z","rev":7}]"#)
        box.settle(waiting.name, press: waiting.press)
        XCTAssertTrue(box.waiting(now: now).isEmpty)
    }

    /// Nothing but in or out may ever go to the station.
    func testStatusHasNoPlace() throws {
        box.area = .init(areas: [[[[7.5, 47.5], [7.6, 47.5], [7.6, 47.6]]]], inside: true)
        box.say(false, at: now)
        XCTAssertEqual(box.waiting(now: now).map { String(decoding: $0.body, as: UTF8.self) }, [#"{"at":"2026-12-29T11:00:00.125Z","available":false,"source":"location"}"#])
    }

    func testOldWorkIsDropped() {
        box.answer("a", "coming", at: now, clock: nil)
        XCTAssertTrue(box.waiting(now: now.addingTimeInterval(CrewBox.keepsWaiting + 1)).isEmpty)
    }

    func testSwitchedOffEndsByItselfAndInDoubtItRings() {
        var setup = CrewBox.Setup()
        XCTAssertFalse(setup.off(now))
        setup.mute(now.addingTimeInterval(7200), now: now)
        XCTAssertTrue(setup.off(now.addingTimeInterval(3600)))
        XCTAssertFalse(setup.off(now.addingTimeInterval(7200)), "over")
        XCTAssertFalse(setup.off(now.addingTimeInterval(-30 * 24 * 3600)), "the clock went back by a month")
        setup.mute(.distantFuture, now: now)
        XCTAssertTrue(setup.off(now.addingTimeInterval(CrewBox.mutedAtMost - 2)))
        XCTAssertFalse(setup.off(now.addingTimeInterval(CrewBox.mutedAtMost)), "two weeks at the latest")
        box.setup.mute(now.addingTimeInterval(7200.7), now: now)
        XCTAssertEqual(CrewBox(box.folder).setup.mutedUntil, box.setup.mutedUntil, "what the station confirmed is compared with it")
        setup.mute(nil)
        XCTAssertFalse(setup.off(now))
    }

    func testAlarmsHaveALimitAndSignOutTakesAll() {
        for n in 0..<(CrewBox.keepsAlarms + 3) { box.save(CrewAlarm(id: "\(n)", rev: 1, kind: .alarm, text: .init(), receivedAt: now.addingTimeInterval(Double(n)), rung: 1, rangRev: 1)) }
        XCTAssertEqual(box.alarms().count, CrewBox.keepsAlarms)
        XCTAssertNil(box.alarm("0"))
        // an answer that still waits outlives its place in the list
        box.setup.muted = true
        XCTAssertEqual(CrewBox(box.folder).setup.muted, true, "survives a restart")
        box.answer("3", "coming", at: Date(), clock: nil)
        box.save(CrewAlarm(id: "new", rev: 1, kind: .alarm, text: .init(), receivedAt: now.addingTimeInterval(1000), rung: 1, rangRev: 1))
        XCTAssertEqual(box.unsent().map(\.alarmId), ["3"])
        box.clear()
        XCTAssertTrue(box.alarms().isEmpty)
        XCTAssertNil(box.setup.muted, "the next member starts with alarms")
        XCTAssertTrue(box.setup.signedOut)
        XCTAssertNil(box.setup.deviceId)
    }
}

final class CrewCallTests: XCTestCase {
    private let pass = CrewPass(station: "https://station.example:8443", cookie: "geheim")

    func testOnlyTheMembersPartOfTheStation() {
        let ask = CrewCall.request(pass, "PUT", "/api/crew/status")
        XCTAssertEqual(ask?.url?.absoluteString, "https://station.example:8443/api/crew/status")
        XCTAssertEqual(ask?.value(forHTTPHeaderField: "Cookie"), "crew_session=geheim")
        for path in ["/api/incidents", "/api/crew/../incidents", "/api/crew/%2e%2e/incidents", "@evil.example/api/crew/", "/api/crew/%5c"] { XCTAssertNil(CrewCall.request(pass, "GET", path), path) }
        XCTAssertNil(CrewCall.request(CrewPass(station: "http://station.example", cookie: "x"), "PUT", "/api/crew/status"))
    }

    /// iOS follows redirects in a transfer that it holds.
    func testTheNudgeNamesNobody() {
        let ask = CrewCall.nudge(pass)
        XCTAssertEqual(ask?.url?.absoluteString, "https://station.example:8443/api/config")
        XCTAssertEqual(ask?.allHTTPHeaderFields ?? [:], [:])
    }

    func testAModelTheTableDoesNotKnowKeepsItsNumber() {
        XCTAssertEqual(["iPhone15,2", "iPhone99,1"].map(CrewModel.name), ["iPhone 14 Pro", "iPhone99,1"])
        XCTAssertFalse(CrewModel.name.isEmpty)
    }

    func testWhatIsTriedAgain() {
        let own = Data(#"{"detail":{"code":"too_late"}}"#.utf8), foreign = Data(#"{"detail":"Forbidden"}"#.utf8), page = Data("<html>Bitte anmelden</html>".utf8), alarm = Data(#"{"id":"a","my_answer":"coming"}"#.utf8)
        XCTAssertEqual([401, 408, 429, 503].map { CrewCall.outcome($0, own) }, Array(repeating: .later, count: 4))
        XCTAssertEqual([400, 403, 404, 409, 422].map { CrewCall.outcome($0, own) }, Array(repeating: .never, count: 5))
        XCTAssertEqual([400, 403, 404, 409, 422].map { CrewCall.outcome($0, foreign) }, Array(repeating: .later, count: 5), "a proxy can say «detail» too")
        // the phone forgets its member for one code only
        func says(_ detail: String) -> Data { Data(#"{"detail":\#(detail)}"#.utf8) }
        XCTAssertTrue(CrewCall.signedOut(401, says(#"{"code":"signed_out"}"#)))
        for other in [#"{"code":"session_unknown"}"#, #""Nicht angemeldet""#, #""signed_out""#, "{}"] {
            XCTAssertFalse(CrewCall.signedOut(401, says(other)), other)
            XCTAssertEqual(CrewCall.outcome(401, says(other)), .later, "the answer waits on")
        }
        XCTAssertFalse(CrewCall.signedOut(403, says(#"{"code":"signed_out"}"#)) || CrewCall.signedOut(401, page) || CrewCall.signedOut(nil, Data()))
        // a session is over by the station's word only
        XCTAssertTrue(CrewCall.ended(204, Data()) && CrewCall.ended(401, own))
        XCTAssertFalse(CrewCall.ended(200, page) || CrewCall.ended(401, foreign) || CrewCall.ended(503, own) || CrewCall.ended(nil, Data()))
        XCTAssertEqual(CrewCall.outcome(200, Data("{}".utf8)), .done)
        XCTAssertEqual(CrewCall.outcome(200, alarm, press: true), .done)
        XCTAssertEqual(CrewCall.outcome(nil, Data()), .later)
        // a proxy's page or bare refusal settles nothing, and an alarm without the answer neither
        XCTAssertEqual([200, 302, 401, 403].map { CrewCall.outcome($0, page) }, Array(repeating: .later, count: 4))
        XCTAssertEqual(CrewCall.outcome(403, Data()), .later)
        XCTAssertEqual(CrewCall.outcome(200, Data(#"{"id":"a","my_answer":null}"#.utf8), press: true), .later)
        XCTAssertTrue(CrewCall.unknown(Data(#"{"stored":0,"unknown":["a"]}"#.utf8)))
        XCTAssertFalse(CrewCall.unknown(Data(#"{"stored":1,"unknown":[]}"#.utf8)))
    }
}

final class CrewAreaTests: XCTestCase {
    /// an L of 2 × 2 km whose upper right quarter is missing: its circle is far larger than the area
    private let area = CrewArea([[[[7.50, 47.50], [7.5266, 47.50], [7.5266, 47.509], [7.5133, 47.509], [7.5133, 47.518], [7.50, 47.518], [7.50, 47.50]]]])!
    private let village = CrewArea.Point(lat: 47.504, lng: 7.504), gap = CrewArea.Point(lat: 47.515, lng: 7.522)

    func testThePolygonDecidesAndNotTheCircle() {
        XCTAssertGreaterThan(area.depth(village), 250)
        XCTAssertLessThan(area.depth(gap), -500)
        XCTAssertEqual(area.inside(village, accuracy: 20, before: nil), true)
        XCTAssertEqual(area.inside(gap, accuracy: 20, before: true), false)
        // …and the phone's own circle in the gap ends before the area begins
        XCTAssertEqual(area.leash(gap).radius, -area.depth(gap), accuracy: 1)
    }

    func testTheEdgeDoesNotFlicker() {
        func out(_ metres: Double) -> CrewArea.Point { .init(lat: 47.50 - metres / 111_320, lng: 7.51) }
        XCTAssertEqual(area.inside(out(60), accuracy: 20, before: true), true)
        XCTAssertEqual(area.inside(out(60), accuracy: 20, before: false), false)
        XCTAssertEqual(area.inside(out(140), accuracy: 20, before: true), false)
        XCTAssertEqual(area.inside(out(-10), accuracy: 20, before: false), true)
        XCTAssertEqual(area.inside(out(140), accuracy: 900, before: true), true, "too coarse to say")
        XCTAssertNil(area.inside(out(140), accuracy: 900, before: nil))
    }

    func testSecondAreaAndHole() {
        let square = { (lng: Double, lat: Double, size: Double) in [[lng, lat], [lng + size, lat], [lng + size, lat + size], [lng, lat + size]] }
        let two = CrewArea([[square(7.50, 47.50, 0.03), square(7.51, 47.51, 0.01)], [square(7.70, 47.50, 0.01)]])!
        XCTAssertGreaterThan(two.depth(.init(lat: 47.505, lng: 7.705)), 0)
        XCTAssertLessThan(two.depth(.init(lat: 47.515, lng: 7.515)), 0, "the hole")
        XCTAssertEqual(two.fences.count, 2)
        XCTAssertNil(CrewArea([[square(7.50, 47.50, 0.03), []]]), "a hole without points")
    }

    func testNoMoreCirclesThanIosTakes() {
        let many: [[[[Double]]]] = (0..<25).map { n in
            let west = 7 + Double(n) / 100
            return [[[west, 47.5], [west + 0.005, 47.5], [west, 47.505]]]
        }
        XCTAssertEqual(CrewArea(many)?.fences.count, 1)
        XCTAssertNil(CrewArea([]))
        XCTAssertNil(CrewArea([[[[7.5, 47.5], [7.6, 47.5]]]]))
        XCTAssertNil(CrewArea([[[[7.5, 97.5], [7.6, 47.5], [7.6, 47.6]]]]))
    }
}
