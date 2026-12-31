// For the tests on the simulator (AppTests, UITests). No part of it is in a Release build.
#if DEBUG
import Capacitor
import CryptoKit
import UserNotifications
import WebKit

@MainActor
enum Lab {
    nonisolated private static func said(_ name: String) -> String? { ProcessInfo.processInfo.environment[name] }

    // MARK: LAB_STATION – answers of an invented station, `{"GET /api/config": {"status": 200, "headers": {}, "body": {}}}`

    nonisolated static let protocols: [AnyClass] = said("LAB_STATION") == nil ? [] : [Answers.self]

    final class Answers: URLProtocol {
        private struct Reply { var status = 404, headers: [String: String] = [:], body = Data(#"{"detail":"Nicht gefunden"}"#.utf8) }
        nonisolated(unsafe) private static let all = said("LAB_STATION").flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) } as? [String: [String: Any]] ?? [:]
        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}
        override func startLoading() {
            var reply = Reply()
            // «*» stands for one part of a path
            let asked = "\(request.httpMethod ?? "GET") \(request.url?.path ?? "")".split(separator: "/")
            if let found = Self.all.first(where: { let parts = $0.key.split(separator: "/"); return parts.count == asked.count && zip(parts, asked).allSatisfy { $0 == "*" || $0 == $1 } })?.value {
                reply = Reply(status: found["status"] as? Int ?? 200, headers: found["headers"] as? [String: String] ?? [:],
                              body: found["body"].flatMap { try? JSONSerialization.data(withJSONObject: $0) } ?? Data())
            }
            // like a real one, it knows nobody without the session
            if request.url?.path.hasPrefix("/api/crew/") == true, asked != ["POST ", "api", "crew", "session"], request.value(forHTTPHeaderField: "Cookie") == nil {
                reply = Reply(status: 401, body: Data(#"{"detail":{"code":"signed_out"}}"#.utf8))
            }
            let head = HTTPURLResponse(url: request.url!, statusCode: reply.status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"].merging(reply.headers) { $1 })!
            client?.urlProtocol(self, didReceive: head, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: reply.body)
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    // MARK: LAB_NOTICE – an alarm of this id, twelve seconds after the start (or LAB_NOTICE_IN, in an app that stays open), for the member who is signed in

    static func launched() {
        guard let id = said("LAB_NOTICE"), let secret = CrewSecrets.of(CrewBox.shared.member) else { return }
        let wait = said("LAB_NOTICE_IN").flatMap(UInt64.init)
        Task {
            // the phone holds the alarm from the moment its words are opened: not before it comes
            if let wait { try? await Task.sleep(nanoseconds: wait * 1_000_000_000) }
            let notice = await shown(push("alarm", id, rev: 1, key: secret.key))
            try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: notice, trigger: UNTimeIntervalNotificationTrigger(timeInterval: wait == nil ? 12 : 1, repeats: false)))
        }
    }

    /// The same words as the server's (server/app/sending/fcm.py). iOS shows it like this if Notify fails.
    static func push(_ kind: String, _ id: String, rev: Int, r: String? = "1", age: TimeInterval = 0, title: String = "Brand mittel", page: String = "", key: Data) -> UNNotificationContent {
        let ts = Int(Date().timeIntervalSince1970 - age)
        let text = try! JSONSerialization.data(withJSONObject: ["title": title, "address": "Musterdorf, Teststrasse 37", "text": "Rauch", "group": "Alarmgruppe 1", "lat": 47.514, "lng": 7.555, "page": page])
        let sealed = try! AES.GCM.seal(text, using: SymmetricKey(data: key), authenticating: Data(([id, "\(rev)", kind, "\(ts)"] + (r.map { [$0] } ?? [])).joined(separator: "|").utf8))
        let out = UNMutableNotificationContent()
        out.title = "Alarm"
        out.sound = .default
        out.userInfo = ["v": "1", "id": id, "rev": "\(rev)", "k": kind, "ts": "\(ts)", "n": Data(sealed.nonce).base64EncodedString(), "c": (sealed.ciphertext + sealed.tag).base64EncodedString()]
        if let r { out.userInfo["r"] = r }
        return out
    }

    private static var running: [NotifyService] = []
    /// What the notification extension makes of it. ⚠️ `simctl push` does not start an extension, so its code runs here.
    static func shown(_ content: UNNotificationContent) async -> UNNotificationContent {
        let service = NotifyService()
        running.append(service)
        return await withCheckedContinuation { go in service.didReceive(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)) { go.resume(returning: $0) } }
    }

    // MARK: LAB_NO_MAP – no WebGL. ⚠️ On GitHub's simulator a map ends the whole page (its own WebKit process), on an iPhone it does not

    static func prepare(_ page: WKWebView) {
        guard said("LAB_NO_MAP") != nil else { return }
        let script = "{ const get = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (kind, ...rest) { return /webgl/.test(kind) ? null : get.call(this, kind, ...rest) } }"
        page.configuration.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }

    // MARK: LAB_ASK – a question to the page in JavaScript, which knows the `notices` of this moment; its answer is a text on the screen

    static func ask(_ screen: CAPBridgeViewController) {
        guard let question = said("LAB_ASK") else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 8) {
            // a slow simulator still loads: the question would end with the empty page before
            guard let webView = screen.webView, !webView.isLoading, webView.url != nil else { return ask(screen) }
            Task {
                let notices = await UNUserNotificationCenter.current().deliveredNotifications().map(\.request.content.title)
                put(question, notices, webView, screen)
            }
        }
    }
    private static func put(_ question: String, _ notices: [String], _ webView: WKWebView, _ screen: CAPBridgeViewController) {
        webView.callAsyncJavaScript(question, arguments: ["notices": notices], in: nil, in: .page) { answer in
            // the page loaded anew meanwhile
            if case .failure(let error as WKError) = answer, error.code == .javaScriptResultTypeIsUnsupported { return ask(screen) }
            let label = UILabel(frame: CGRect(x: 0, y: 60, width: 200, height: 20))
            switch answer {
            case .success(let value): label.text = value as? String
            case .failure(let error): label.text = String(describing: error)
            }
            label.accessibilityIdentifier = "answer"
            label.accessibilityLabel = label.text
            screen.view.addSubview(label)
        }
    }
}
#endif
