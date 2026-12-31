// The page in the app talks to «/api/…» as in a browser. This proxy answers those requests: it asks the chosen
// station over HTTPS and holds the member's session.
//
// The page's address is capacitor://localhost, so the station's cookie cannot live in the web view. It stays here:
//   · the page never sees it – `Set-Cookie` is taken off every answer, `Cookie` off every request;
//   · only «/api/crew/…» of the ONE chosen station gets it, over HTTPS, and no redirect is followed;
//   · `Origin`, `Referer` and `Sec-Fetch-*` are left out: the station treats the app like a client that is no browser;
//   · only an answer of «/api/crew/…» brings or renews the session, and none of them ends it, whoever on the way made
//     it. It ends when the page says so (DELETE /api/crew/session), at once, whatever the station answers. What stays is
//     a sealed note (`Ending`), good only to end this session at the station, until the station has done it;
//   · a sign-in is one «visit». After a sign-out, another sign-in or another station, an answer that is still on its
//     way brings no session and does not reach the page.
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// One request of the page. `path` is everything after the host, as asked.
struct StationRequest {
    var method: String
    var path: String
    var headers: [String: String]
    var body: Data?
    /// only in this visit (a body that was read beside the page)
    var visit: Int?
}

/// Where an answer goes: `head`, any number of `body`, then `end` – or `fail`. On the proxy's queue.
protocol StationSink: AnyObject {
    func head(_ status: Int, _ headers: [String: String])
    func body(_ data: Data)
    func end()
    func fail(_ error: Error)
}

struct Station: Codable, Equatable { var url: String, name: String? }

final class StationProxy: NSObject, @unchecked Sendable {
    /// One request on its way. The page may drop it at any time.
    final class Job {
        fileprivate weak var proxy: StationProxy?
        fileprivate var sink: StationSink?
        fileprivate var task: URLSessionTask?
        /// a sign-out reaches the station also when the page no longer waits for it
        fileprivate var finishes = false
        func cancel() { proxy?.queue.async { self.sink = nil; if !self.finishes { self.task?.cancel() } } }
    }
    /// `ends`: the session that this request ends, `said`: the station's answer to it
    private struct Call { var job: Job, visit: Int, crew: Bool, ends: String? = nil, status: Int? = nil, said = Data() }
    /// A session that is over on this phone and not yet at the station: there the phone would stay on the list.
    struct Ending: Codable, Equatable { var station: String, cookie: String, at: Double }
    /// As long as a session lives at the station.
    private static let endingLives: Double = 400 * 24 * 3600

    /// Where something stays: the member's session in the keychain, in the tests a variable. ⚠️ Never in a file.
    struct Vault { var read: () -> Data?, write: (Data?) -> Void }
    fileprivate struct Member: Codable { var station: String, cookie: String, until: Double? }

    enum Refusal: String { case address, unreachable, other }
    enum Found { case station(Station), no(Refusal) }

    private let queue = DispatchQueue(label: "station")
    private let file: URL
    private let vault: Vault, notes: Vault
    private let kind: String
    private let plainHTTP: Bool
    private let protocols: [AnyClass]
    /// So long a station may take to start, as on Android, and the pause between two questions.
    private let wakes: (within: TimeInterval, pause: TimeInterval)
    private var calls: [Int: Call] = [:]
    private var visit = 0
    /// A member signed in or out on this phone. On the proxy's queue.
    var onCrew: () -> Void = {}
    /// A session is still to be ended (`owed`). `answered`: somebody did answer, but not the station. On the proxy's queue.
    var onOwed: (_ answered: Bool) -> Void = { _ in }

    /// `kind`: what a server says in `/api/config` · `app` when it is the right one. `plainHTTP` is for the tests on this
    /// machine, `protocols` for those on the simulator.
    init(folder: URL, vault: Vault, notes: Vault, kind: String, plainHTTP: Bool = false, protocols: [AnyClass] = [], wakes: (within: TimeInterval, pause: TimeInterval) = (45, 3)) {
        self.wakes = wakes
        file = folder.appendingPathComponent("station.json")
        (self.vault, self.notes, self.kind, self.plainHTTP, self.protocols) = (vault, notes, kind, plainHTTP, protocols)
    }

    private lazy var session: URLSession = {
        // it keeps nothing: no cookies, no copies of what belongs to a member
        let setup = URLSessionConfiguration.ephemeral
        setup.httpCookieStorage = nil
        setup.httpCookieAcceptPolicy = .never
        setup.httpShouldSetCookies = false
        setup.urlCache = nil
        setup.timeoutIntervalForRequest = 60
        if !protocols.isEmpty { setup.protocolClasses = protocols }
        let calls = OperationQueue()
        calls.underlyingQueue = queue
        calls.maxConcurrentOperationCount = 1
        return URLSession(configuration: setup, delegate: self, delegateQueue: calls)
    }()

    // MARK: The station

    /// The app's station. Its file opens also before the first unlock of the phone; it goes with the app.
    var station: Station? { queue.sync { chosen } }
    private var chosen: Station? {
        get { (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode(Station.self, from: $0) } }
        set {
            guard let newValue else { try? FileManager.default.removeItem(at: file); return }
            try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            #if os(iOS)
            let how: Data.WritingOptions = [.atomic, .noFileProtection]
            #else
            let how: Data.WritingOptions = .atomic
            #endif
            try? JSONEncoder().encode(newValue).write(to: file, options: how)
        }
    }

    /// Asks whether the right server answers there, without the session; `take` makes it the app's station.
    /// Only without a station (or after `leave`): the page cannot have another server asked beside it.
    func choose(_ text: String, take: Bool, _ done: @escaping (Found) -> Void) {
        queue.async {
            guard self.chosen == nil, let url = StationPath.origin(text, plainHTTP: self.plainHTTP), let config = URL(string: url + "/api/config") else { return done(.no(.address)) }
            self.ask(url, config, take: take, visit: self.visit, until: .now() + self.wakes.within, done)
        }
    }
    /// A station that only just starts answers 5xx for a moment.
    private func ask(_ url: String, _ config: URL, take: Bool, visit asked: Int, until: DispatchTime, _ done: @escaping (Found) -> Void) {
        guard asked == visit, chosen == nil else { return done(.no(.address)) }
        let answer = Collector { status, body in
            // somebody chose meanwhile
            guard asked == self.visit, self.chosen == nil else { return done(.no(.address)) }
            if let status, status >= 500, .now() + self.wakes.pause < until {
                return self.queue.asyncAfter(deadline: .now() + self.wakes.pause) { self.ask(url, config, take: take, visit: asked, until: until, done) }
            }
            guard let status, status < 500 else { return done(.no(.unreachable)) }
            guard status == 200, let said = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any], said["app"] as? String == self.kind else { return done(.no(.other)) }
            let found = Station(url: url, name: said["name"] as? String)
            if take {
                self.visit += 1
                // the keychain outlives a deleted app
                self.vault.write(nil)
                self.chosen = found
            }
            done(.station(found))
        }
        let job = Job()
        job.sink = answer
        self.send(URLRequest(url: config, timeoutInterval: 20), Call(job: job, visit: self.visit, crew: false))
    }

    /// Leaves the station: its session and whatever is still on its way go. The page clears its own data.
    func leave() {
        queue.sync {
            visit += 1
            let open = calls.values
            calls = [:]
            for call in open {
                call.job.task?.cancel()
                fail(call.job)
            }
            if let member { endings.append(Ending(member)) }
            member = nil
            chosen = nil
            if !endings.isEmpty { onOwed(false) }
        }
    }

    // MARK: The member's session

    /// For the phone's own calls to «/api/crew/…».
    var crew: CrewPass? { queue.sync { pass } }
    private var pass: CrewPass? {
        guard let member, (member.until ?? .infinity) > Date().timeIntervalSince1970 else { return nil }
        return CrewPass(station: member.station, cookie: member.cookie)
    }
    /// Read each time: before the first unlock of the phone the keychain gives nothing, and later it does.
    private var member: Member? {
        get { vault.read().flatMap { try? JSONDecoder().decode(Member.self, from: $0) }.flatMap { $0.station == chosen?.url ? $0 : nil } }
        set {
            let before = member?.cookie
            vault.write(newValue.flatMap { try? JSONEncoder().encode($0) })
            if before != newValue?.cookie { onCrew() }
        }
    }

    /// What the station still has to end.
    var owed: [Ending] { queue.sync { endings } }
    private var endings: [Ending] {
        get { (notes.read().flatMap { try? JSONDecoder().decode([Ending].self, from: $0) } ?? []).filter { Date().timeIntervalSince1970 - $0.at < Self.endingLives } }
        set { notes.write(newValue.isEmpty ? nil : try? JSONEncoder().encode(newValue)) }
    }
    /// The answer to a request that should end this session; no `status` = none came.
    func ended(_ cookie: String, _ status: Int?, _ body: Data) { queue.async { self.settle(cookie, status, body) } }
    private func settle(_ cookie: String, _ status: Int?, _ body: Data) {
        guard endings.contains(where: { $0.cookie == cookie }) else { return }
        if CrewCall.ended(status, body) { endings.removeAll { $0.cookie == cookie } } else { onOwed(status != nil) }
    }

    private func nextVisit() {
        visit += 1
        for call in calls.values where call.crew { fail(call.job) }
    }

    /// What an answer brings of the session; nil = nothing, also when it wants to end it.
    private func brought(_ answer: HTTPURLResponse) -> Member? {
        guard let url = answer.url, let station = chosen?.url,
              let line = answer.allHeaderFields.first(where: { String(describing: $0.key).lowercased() == "set-cookie" })?.value as? String,
              let cookie = HTTPCookie.cookies(withResponseHeaderFields: ["Set-Cookie": line], for: url).last(where: { $0.name == CrewCall.cookie }),
              !["", "\"\""].contains(cookie.value), cookie.expiresDate.map({ $0 > Date() }) ?? true else { return nil }
        return Member(station: station, cookie: cookie.value, until: cookie.expiresDate?.timeIntervalSince1970)
    }

    // MARK: The page's requests

    /// The visit that runs now.
    var now: Int { queue.sync { visit } }

    func start(_ request: StationRequest, _ sink: StationSink) -> Job {
        let job = Job()
        job.proxy = self
        job.sink = sink
        job.finishes = StationPath.endsSession(request.method, request.path)
        queue.async { self.route(request, job) }
        return job
    }

    private func route(_ request: StationRequest, _ job: Job) {
        if let asked = request.visit, asked != visit { return fail(job) }
        guard let station = chosen else { return refuse(job, 503) }
        guard StationPath.isApi(request.path), let url = URL(string: station.url + request.path), let own = URL(string: station.url), url.host == own.host, url.port == own.port else { return refuse(job, 404) }
        var out = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        out.httpMethod = request.method
        out.httpBody = request.body
        out.httpShouldHandleCookies = false
        for (name, value) in request.headers where Self.passes(name) { out.setValue(value, forHTTPHeaderField: name) }
        let crew = StationPath.isCrew(request.path)
        var cookie = crew ? pass?.cookie : nil
        // over at once, whatever the station answers; `out` still carries the session it ends. The page asks again after a
        // failure: then it is the session of the note
        if job.finishes {
            if let member { endings.append(Ending(member)) }
            cookie = cookie ?? endings.last { $0.station == station.url }?.cookie
            nextVisit()
            member = nil
        }
        if let cookie { out.setValue("\(CrewCall.cookie)=\(cookie)", forHTTPHeaderField: "Cookie") }
        send(out, Call(job: job, visit: visit, crew: crew, ends: job.finishes ? cookie : nil))
    }

    private func send(_ request: URLRequest, _ call: Call) {
        if call.job.sink == nil, !call.job.finishes { return }
        let task = session.dataTask(with: request)
        call.job.task = task
        calls[task.taskIdentifier] = call
        task.resume()
    }

    private func refuse(_ job: Job, _ status: Int) {
        guard let sink = job.sink else { return }
        job.sink = nil
        sink.head(status, ["Content-Length": "0"])
        sink.end()
    }
    private func fail(_ job: Job, _ error: Error = URLError(.cancelled)) {
        guard let sink = job.sink else { return }
        job.sink = nil
        sink.fail(error)
    }

    /// Request headers that stay in the app: cookies and what tells the page's own address.
    private static func passes(_ name: String) -> Bool {
        let n = name.lowercased()
        return !["cookie", "origin", "referer", "host", "accept-encoding", "content-length", "connection"].contains(n)
            && !n.hasPrefix("sec-") && !n.hasPrefix("access-control-")
    }

    /// Answer headers for the page. The body is already unpacked here, so its packed length goes too. ⚠️ Whatever a
    /// station sends is data for the page, never a page or a script of the app's own address.
    private static func pageHeaders(_ response: HTTPURLResponse) -> [String: String] {
        var out: [String: String] = [:]
        for (name, value) in response.allHeaderFields { out[String(describing: name)] = String(describing: value) }
        let packed = out.keys.contains { $0.lowercased() == "content-encoding" }
        out = out.filter { name, _ in
            let n = name.lowercased()
            return !["set-cookie", "set-cookie2", "content-encoding", "transfer-encoding", "connection", "keep-alive", "strict-transport-security",
                     "content-security-policy", "x-content-type-options"].contains(n) && !(packed && n == "content-length")
        }
        out["X-Content-Type-Options"] = "nosniff"
        out["Content-Security-Policy"] = "sandbox; script-src 'none'"
        for (name, value) in out where name.lowercased() == "content-type" {
            let type = value.lowercased()
            if type.contains("html") || type.contains("script") || (type.contains("xml") && !type.hasPrefix("image/svg+xml")) { out[name] = "text/plain; charset=utf-8" }
        }
        return out
    }

    /// Reads a small answer for the app itself.
    private final class Collector: StationSink {
        private var status: Int?, data = Data()
        private var done: ((Int?, Data) -> Void)?
        init(_ done: @escaping (Int?, Data) -> Void) { self.done = done }
        func head(_ status: Int, _ headers: [String: String]) { self.status = status }
        func body(_ data: Data) { if self.data.count < 1_000_000 { self.data.append(data) } }
        func end() { done?(status, data); done = nil }
        func fail(_ error: Error) { done?(nil, Data()); done = nil }
    }
}

private extension StationProxy.Ending {
    init(_ member: StationProxy.Member) { self.init(station: member.station, cookie: member.cookie, at: Date().timeIntervalSince1970) }
}

extension StationProxy: URLSessionDataDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        guard var call = calls[dataTask.taskIdentifier], let http = response as? HTTPURLResponse else { return completionHandler(.cancel) }
        if call.crew, call.visit == visit, let next = brought(http) {
            if next.cookie != member?.cookie {
                calls[dataTask.taskIdentifier] = nil
                nextVisit()
                call.visit = visit
                calls[dataTask.taskIdentifier] = call
            }
            member = next
        }
        if call.ends != nil { calls[dataTask.taskIdentifier]?.status = http.statusCode }
        call.job.sink?.head(http.statusCode, Self.pageHeaders(http))
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard let call = calls[dataTask.taskIdentifier] else { return }
        if call.ends != nil, call.said.count < 100_000 { calls[dataTask.taskIdentifier]?.said.append(data) }
        call.job.sink?.body(data)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let call = calls.removeValue(forKey: task.taskIdentifier) else { return }
        if let cookie = call.ends { settle(cookie, error == nil ? call.status : nil, call.said) }
        if let error { return fail(call.job, error) }
        call.job.sink?.end()
        call.job.sink = nil
    }
}
