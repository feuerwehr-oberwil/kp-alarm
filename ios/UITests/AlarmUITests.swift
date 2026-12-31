// The way of a member on the simulator, against an invented station (station.json, App/Lab): the station's address, the
// personal link, an alarm on the lock screen, the answer from there with the app closed, and the way out.
import CoreLocation
import XCTest

final class AlarmUITests: XCTestCase {
    private let app = XCUIApplication()
    private let system = XCUIApplication(bundleIdentifier: "com.apple.springboard")

    override func setUp() { continueAfterFailure = false }

    private func open(_ environment: [String: String] = [:]) throws {
        let file = try XCTUnwrap(Bundle(for: Self.self).url(forResource: "station", withExtension: "json"))
        app.launchEnvironment = environment.merging(["LAB_STATION": try String(contentsOf: file, encoding: .utf8), "LAB_NO_MAP": "1"]) { $1 }
        app.launch()
    }
    /// What the page says to a question in JavaScript.
    private func ask(_ question: String, _ environment: [String: String] = [:]) throws -> String {
        try open(environment.merging(["LAB_ASK": "const P = Capacitor.Plugins.CrewPhone; \(question)"]) { $1 })
        let answer = app.staticTexts["answer"]
        XCTAssert(answer.waitForExistence(timeout: 90))
        return answer.label
    }
    private func tap(_ label: String) {
        let button = app.webViews.firstMatch.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", label)).firstMatch
        XCTAssert(button.waitForExistence(timeout: 60), label)
        button.tap()
    }
    private func shot(_ name: String) {
        let picture = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        picture.name = name
        picture.lifetime = .keepAlways
        add(picture)
    }
    /// The system's own question.
    private func allow() {
        let words = NSPredicate(format: "label IN %@", ["Allow", "Erlauben", "Allow While Using App", "Beim Verwenden der App erlauben", "Change to Always Allow", "Immer erlauben"])
        let button = system.buttons.matching(words).firstMatch
        XCTAssert(button.waitForExistence(timeout: 20), "no question")
        button.tap()
    }

    func testTheWayOfAnAlarm() throws {
        // the station, and with a personal link the member
        try open()
        shot("1-door")
        tap("Link einfügen")
        let field = app.textFields.firstMatch
        XCTAssert(field.waitForExistence(timeout: 10))
        field.tap()
        field.typeText("https://station.invalid/crew#invented-invite-0123456789")
        tap("Weiter")
        // a personal link names its station: the next question is the sign-in
        tap("Anmelden")
        XCTAssert(app.staticTexts["Alarme anzeigen"].waitForExistence(timeout: 60))
        shot("3-setup")
        tap("Erlauben")
        allow()

        // the area: the phone finds out by itself
        XCUIDevice.shared.location = XCUILocation(location: CLLocation(latitude: 47.5, longitude: 7.5))
        app.launchArguments = ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryXXXL"]
        let first = try ask("""
        const square = [[[[7.49, 47.49], [7.51, 47.49], [7.51, 47.51], [7.49, 47.51], [7.49, 47.49]]]]
        await P.setAreas({ areas: { type: 'MultiPolygon', coordinates: square } })
        await new Promise((r) => setTimeout(r, 6000))
        const muted = (await P.setMuted({ muted: true })).muted && !(await P.setMuted({ muted: false })).muted
        return JSON.stringify({ muted, state: await P.state(), sounds: (await P.sounds()).sounds.length, text: getComputedStyle(document.body).webkitTextSizeAdjust })
        """)
        app.launchArguments = []
        XCTAssert(first.contains(#""text":"130%""#), "the system's text size: \(first)")
        // no push token without Firebase: the phone never says that it is ready
        for part in [#""muted":true"#, #""notifications":true"#, #""loud":false"#, #""registered":false"#, #""sounds":5"#] { XCTAssert(first.contains(part), "\(part): \(first)") }
        if ProcessInfo.processInfo.environment["LAB_LOCATION"] != nil { XCTAssert(first.contains(#""inside":true"#), first) }

        // an alarm is planned, and the app is closed before it comes
        try open(["LAB_NOTICE": "lab-1"])
        sleep(5)
        XCUIDevice.shared.press(.home)
        app.terminate()

        // the notice, opened by the phone's key, and the answer with the app closed
        // only an opened text has these words; what and where it is stays off the locked screen
        let notice = system.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Neuer Alarm' AND label CONTAINS 'Tippen zum Antworten'")).firstMatch
        XCTAssert(notice.waitForExistence(timeout: 40), "the text was not opened")
        XCTAssertFalse(notice.label.contains("Teststrasse"), notice.label)
        shot("4-notice")
        notice.press(forDuration: 1.5)
        XCTAssert(system.buttons["Ich komme"].waitForExistence(timeout: 10))
        shot("5-buttons")
        system.buttons["Ich komme"].tap()
        // iOS starts the closed app for it. ⚠️ No longer than this: an app that loads its page first takes half a minute. That
        // start has no station here, so the answer waits; the next one takes it there
        sleep(20)
        let after = try ask("""
        for (let i = 0; i < 20 && (await P.state()).waiting; i++) await new Promise((r) => setTimeout(r, 1000))
        return JSON.stringify({ waiting: (await P.state()).waiting, alarms: (await P.alarms()).alarms, notices })
        """)
        for part in [#""notices":["Du kommst"#, #""answer":"coming""#, #""rang":true"#, #""waiting":0"#] { XCTAssert(after.contains(part), "\(part): \(after)") }
        shot("6-page")

        // the swipe from the left edge: let go early the page stays, and pulled over it goes back
        try open()
        tap("Einstellungen")
        let title = app.staticTexts["Einstellungen"], edge = app.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0.5))
        XCTAssert(title.waitForExistence(timeout: 10))
        edge.press(forDuration: 0.1, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.25, dy: 0.5)), withVelocity: .slow, thenHoldForDuration: 0.5)
        sleep(1)
        XCTAssert(title.exists, "a short pull went back")
        edge.press(forDuration: 0.1, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)))
        XCTAssert(title.waitForNonExistence(timeout: 5), "the pull did not go back")
        shot("6b-swiped-back")

        // the calendar's own form for a Termin, and an alarm that comes meanwhile: it takes the form away
        try open(["LAB_NOTICE": "lab-2", "LAB_NOTICE_IN": "90", "LAB_ASK": """
        await Capacitor.Plugins.CrewPhone.addEvent({ title: 'Übung', place: 'Teststrasse 37', notes: '', start: Date.UTC(2030, 0, 8), end: Date.UTC(2030, 0, 9), allDay: true })
        return 'shown'
        """])
        let page = app.webViews.firstMatch
        XCTAssert(page.waitForExistence(timeout: 30))
        wait(for: [expectation(for: NSPredicate { _, _ in page.isHittable }, evaluatedWith: nil)], timeout: 30)
        wait(for: [expectation(for: NSPredicate { _, _ in !page.isHittable }, evaluatedWith: nil)], timeout: 50)
        shot("6c-calendar")
        let coming = app.webViews.firstMatch.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Ich komme'")).firstMatch
        XCTAssert(coming.waitForExistence(timeout: 90), "no alarm over the calendar")
        XCTAssert(coming.isHittable, "the calendar lies over the alarm")
        XCTAssertEqual(app.staticTexts["answer"].label, "shown")
        shot("6d-alarm")

        // the officer's way to the Einsatz: no other app here, so the page in the browser
        let opened = try ask("void P.openEinsatz({ url: 'https://station.invalid/einsatz' }); return 'asked'")
        XCTAssertEqual(opened, "asked")
        XCTAssert(XCUIApplication(bundleIdentifier: "com.apple.mobilesafari").wait(for: .runningForeground, timeout: 20))

        // the way out: nothing of the member stays, and the door is back
        _ = try ask("void Capacitor.Plugins.Station.leave(); return 'asked'")
        XCTAssert(app.webViews.firstMatch.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Link einfügen'")).firstMatch.waitForExistence(timeout: 30))
        shot("7-door-again")
        let left = try ask("return JSON.stringify({ station: await Capacitor.Plugins.Station.current(), alarms: (await P.alarms()).alarms.length, device: (await P.state()).deviceId })")
        for part in [#""url":null"#, #""alarms":0"#, #""device":"""#] { XCTAssert(left.contains(part), "\(part): \(left)") }
    }
}
