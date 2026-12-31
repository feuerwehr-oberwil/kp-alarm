// The phone's own calls to the station, without the page: answers, receipts, status, the device.
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// The member's session as the phone's own calls use it: one cookie of one station. StationProxy hands it
/// over (StationProxy · onCrew); nobody else makes one.
struct CrewPass: Codable, Equatable { var station: String, cookie: String }

enum CrewCall {
    static let cookie = "crew_session"

    /// Only to that station, only over HTTPS, only below /api/crew, and only with the member's cookie.
    static func request(_ pass: CrewPass, _ method: String, _ path: String) -> URLRequest? {
        guard StationPath.isCrew(path), let station = URL(string: pass.station), station.scheme == "https", let host = station.host,
              let url = URL(string: pass.station + path), url.scheme == "https", url.host == host, url.port == station.port, url.user == nil else { return nil }
        var out = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
        out.httpMethod = method
        out.httpShouldHandleCookies = false
        out.setValue("\(cookie)=\(pass.cookie)", forHTTPHeaderField: "Cookie")
        out.setValue("application/json", forHTTPHeaderField: "Content-Type")
        return out
    }

    /// Asks the station for nothing and says nobody's name: iOS follows redirects in a transfer that it holds.
    static func nudge(_ pass: CrewPass) -> URLRequest? {
        guard let station = URL(string: pass.station), station.scheme == "https" else { return nil }
        var out = URLRequest(url: station.appendingPathComponent("api/config"))
        out.httpMethod = "HEAD"
        out.httpShouldHandleCookies = false
        return out
    }

    static func answer(_ alarm: String) -> String? {
        alarm.addingPercentEncoding(withAllowedCharacters: CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")).map { "/api/crew/alarms/\($0)/answer" }
    }

    enum Outcome { case done, later, never }
    /// A 404 without a code: the push can be faster than the station's own note of the alarm. ⚠️ After a 401 everything waits on:
    /// only `signedOut` ends the sign-in.
    /// ⚠️ Only the station's own word settles anything: a proxy on the way answers too, also with 200 or 403. So a success
    /// is JSON, and a refusal is final only with the station's `detail.code`. `press`: an answer to an alarm is there once the station says which one it holds.
    static func outcome(_ status: Int?, _ body: Data, press: Bool = false) -> Outcome {
        guard let status, (try? JSONSerialization.jsonObject(with: body)) is [String: Any] else { return .later }
        switch status {
        case 200..<300: return press && holds(body) == nil ? .later : .done
        case 401, 408, 425, 429: return .later
        case 400..<500: return refused(body) ? .never : .later
        default: return .later
        }
    }
    /// The station's own refusal: `{"detail": {"code": …}}`.
    private static func code(_ body: Data) -> String? {
        let said = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        return (said?["detail"] as? [String: Any])?["code"] as? String
    }
    private static func refused(_ body: Data) -> Bool { code(body)?.isEmpty == false }
    /// The station ended this session, and the phone lets go of all it kept. ⚠️ `session_unknown` does not: a station that lost its
    /// memory must not make its phones silent.
    static func signedOut(_ status: Int?, _ body: Data) -> Bool { status == 401 && code(body) == "signed_out" }
    static let me = "/api/crew/me"

    static let session = "/api/crew/session"
    /// Whether the station has ended the session it was asked to end, or knows none like it.
    static func ended(_ status: Int?, _ body: Data) -> Bool {
        guard let status else { return false }
        return status == 204 || (![408, 425, 429].contains(status) && (400..<500).contains(status) && refused(body))
    }
    /// The answer that the station holds after a press.
    static func holds(_ body: Data) -> String? {
        ((try? JSONSerialization.jsonObject(with: body)) as? [String: Any])?["my_answer"].flatMap { $0 as? String }.flatMap { ["coming", "not_coming"].contains($0) ? $0 : nil }
    }
    /// The station names receipts whose alarm it does not know yet.
    static func unknown(_ body: Data) -> Bool { !((((try? JSONSerialization.jsonObject(with: body)) as? [String: Any])?["unknown"] as? [String]) ?? []).isEmpty }

    /// Until the next try of the system's own transfer: soon at first, then every quarter of an hour.
    static func pause(_ age: TimeInterval) -> TimeInterval { min(max(age, 15), 900) }
}
