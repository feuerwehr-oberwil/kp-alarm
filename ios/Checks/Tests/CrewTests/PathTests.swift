import XCTest
@testable import Crew

final class PathTests: XCTestCase {
    func testOnlyTheMembersPart() {
        for path in ["/api/crew/me", "/api/crew/events/a%2Fb?x=/../y"] { XCTAssertTrue(StationPath.isCrew(path), path) }
        for path in ["/api/crew", "/api/crewmen/x", "/api/crew/../admin/people", "/api/crew/%2e%2e/admin", "/api//crew/me", "/api/crew/%5c", "/crew/me", "/api/admin/people"] { XCTAssertFalse(StationPath.isCrew(path), path) }
        XCTAssertTrue(StationPath.isApi("/api/config"))
        XCTAssertFalse(StationPath.isApi("/api/../config") || StationPath.isApi("/crew"))
        XCTAssertTrue(StationPath.endsSession("DELETE", "/api/crew/session"))
        XCTAssertFalse(StationPath.endsSession("POST", "/api/crew/session"))
    }

    func testAStationIsAnOriginOverHttps() {
        XCTAssertEqual(StationPath.origin(" https://alarm.example:8443/ "), "https://alarm.example:8443")
        for text in ["http://alarm.example", "https://a@alarm.example", "https://alarm.example/x", "https://alarm.example?x", "alarm.example", "https://", ""] { XCTAssertNil(StationPath.origin(text), text) }
    }

    /// Nothing but a personal link may open another first page.
    func testTheFirstPage() {
        XCTAssertEqual(StationPath.start("/crew#Abc_123-x"), "/crew#Abc_123-x")
        for path in [nil, "/", "/admin", "/crew/x", "/crew?x#y", "//other.example/crew#x", "/crew#x\"y"] { XCTAssertEqual(StationPath.start(path), "/", path ?? "nil") }
    }
}
