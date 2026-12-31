// Usage: StationCheck <port> <data folder>
// StationProxy behind a small web server, as StationScheme and StationPlugin use it in the app. `/lab/…` is the plugin.
import Foundation
#if canImport(Glibc)
import Glibc
#else
import Darwin
#endif

setvbuf(stdout, nil, _IOLBF, 0)
signal(SIGPIPE, SIG_IGN)
let port = UInt16(CommandLine.arguments[1])!
var session: Data?, notes: Data?
var owes: [Bool] = []
var changes = 0
let proxy = StationProxy(folder: URL(fileURLWithPath: CommandLine.arguments[2]), vault: .init(read: { session }, write: { session = $0 }), notes: .init(read: { notes }, write: { notes = $0 }), kind: "right", plainHTTP: true, wakes: (0.6, 0.1))
proxy.onCrew = { changes += 1 }
proxy.onOwed = { owes.append($0) }

func send(_ fd: Int32, _ data: Data) -> Bool {
    data.withUnsafeBytes { raw in
        var sent = 0
        while sent < raw.count {
            let n = write(fd, raw.baseAddress! + sent, raw.count - sent)
            if n <= 0 { return false }
            sent += n
        }
        return true
    }
}

final class Client: StationSink {
    let fd: Int32, done = DispatchSemaphore(value: 0)
    var job: StationProxy.Job?
    init(_ fd: Int32) { self.fd = fd }
    func head(_ status: Int, _ headers: [String: String]) {
        let lines = headers.filter { $0.key.lowercased() != "connection" }.map { "\($0): \($1)\r\n" }.joined()
        _ = send(fd, Data("HTTP/1.1 \(status) X\r\n\(lines)Connection: close\r\n\r\n".utf8))
    }
    func body(_ data: Data) { _ = send(fd, data) }
    func end() { done.signal() }
    /// The page sees a broken connection, as from didFailWithError.
    func fail(_ error: Error) { done.signal() }
}

func serve(_ fd: Int32) {
    defer { shutdown(fd, Int32(SHUT_RDWR)); close(fd) }
    var data = Data(), part = [UInt8](repeating: 0, count: 65_536), split: Range<Data.Index>?
    while split == nil {
        let n = read(fd, &part, part.count)
        if n <= 0 { return }
        data.append(part, count: n)
        split = data.range(of: Data("\r\n\r\n".utf8))
    }
    let lines = String(decoding: data[..<split!.lowerBound], as: UTF8.self).components(separatedBy: "\r\n")
    let first = lines[0].split(separator: " ")
    var headers: [String: String] = [:]
    for line in lines.dropFirst() { if let c = line.firstIndex(of: ":") { headers[String(line[..<c])] = line[line.index(after: c)...].trimmingCharacters(in: .whitespaces) } }
    var body = Data(data[split!.upperBound...])
    let length = headers.first { $0.key.lowercased() == "content-length" }.flatMap { Int($0.value) } ?? 0
    while body.count < length { let n = read(fd, &part, part.count); if n <= 0 { return }; body.append(part, count: n) }

    let path = String(first[1]), client = Client(fd)
    func answer(_ json: [String: Any]) {
        client.head(200, [:])
        client.body(try! JSONSerialization.data(withJSONObject: json))
    }
    func words(_ station: Station?) -> [String: Any] { ["url": station?.url ?? "", "name": station?.name ?? ""] }
    switch path {
    case "/lab/current": return answer(words(proxy.station).merging(["signedIn": proxy.crew != nil, "changes": changes, "owed": proxy.owed.map(\.cookie), "owes": owes]) { $1 })
    case "/lab/leave":
        proxy.leave()
        return answer([:])
    case "/lab/choose":
        let sent = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] ?? [:]
        let done = DispatchSemaphore(value: 0)
        proxy.choose(sent["url"] as? String ?? "", take: sent["take"] as? Bool ?? false) { found in
            switch found {
            case .no(let reason): answer(["ok": false, "reason": reason.rawValue])
            case .station(let station): answer(words(station).merging(["ok": true]) { $1 })
            }
            done.signal()
        }
        return done.wait()
    default: break
    }
    client.job = proxy.start(StationRequest(method: String(first[0]), path: path, headers: headers, body: length > 0 ? body : nil), client)
    // a page that gives up closes its connection, as WebKit stops the task
    var byte: UInt8 = 0
    while client.done.wait(timeout: .now() + 0.05) == .timedOut {
        if recv(fd, &byte, 1, Int32(MSG_PEEK) | Int32(MSG_DONTWAIT)) == 0 { client.job?.cancel(); return }
    }
}

#if canImport(Glibc)
let server = socket(AF_INET, Int32(SOCK_STREAM.rawValue), 0)
#else
let server = socket(AF_INET, SOCK_STREAM, 0)
#endif
var yes: Int32 = 1
setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
var here = sockaddr_in()
here.sin_family = sa_family_t(AF_INET)
here.sin_port = port.bigEndian
here.sin_addr.s_addr = in_addr_t(0x7f00_0001).bigEndian
let bound = withUnsafePointer(to: &here) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(server, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } }
guard bound == 0, listen(server, 128) == 0 else { fatalError("port \(port) is taken") }
while true {
    let fd = accept(server, nil, nil)
    if fd >= 0 { Thread { serve(fd) }.start() }
}
