// Addresses the app takes and asks. Pure rules, tested in Checks.
import Foundation

enum StationPath {
    /// «/api/…» as the station will read it: no way out by «..», an empty part or a backslash.
    static func isApi(_ path: String) -> Bool { path.hasPrefix("/api/") && read(path) != nil }
    /// The part of the members. ⚠️ Only it ever gets the member's session.
    static func isCrew(_ path: String) -> Bool { path.hasPrefix("/api/") && read(path)?.hasPrefix("/api/crew/") == true }
    static func endsSession(_ method: String, _ path: String) -> Bool { method == "DELETE" && read(path) == "/api/crew/session" }

    /// Decoded and without the query, as the station matches it.
    private static func read(_ path: String) -> String? {
        guard let read = path.split(separator: "?", maxSplits: 1).first?.removingPercentEncoding, !read.contains("\\") else { return nil }
        let parts = read.dropFirst().split(separator: "/", omittingEmptySubsequences: false)
        return parts.dropLast().contains("") || parts.contains(".") || parts.contains("..") ? nil : read
    }

    /// The page's start at a new station: a member's personal link (`/crew#…`), or the first page.
    static func start(_ path: String?) -> String {
        path.flatMap { $0.range(of: #"^/crew(#[\w-]*)?$"#, options: .regularExpression) == nil ? nil : $0 } ?? "/"
    }

    /// An origin only, HTTPS only: no path, no user, no query. `plainHTTP` is for the tests on this machine.
    static func origin(_ text: String, plainHTTP: Bool = false) -> String? {
        var parts = URLComponents(string: text.trimmingCharacters(in: .whitespacesAndNewlines))
        if parts?.path == "/" { parts?.path = "" }
        guard let parts, let host = parts.host, !host.isEmpty, parts.path.isEmpty, parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.scheme == "https" || (plainHTTP && parts.scheme == "http") else { return nil }
        return parts.url?.absoluteString
    }
}
