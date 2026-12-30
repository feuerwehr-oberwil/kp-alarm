// Answers, receipts and the area's status on their way to the station. What waits is in CrewBox and
// survives everything; this only empties it. First the app asks the station itself, some seconds long.
// What is left then goes to iOS, which sends it when there is a network, also with the app closed, and
// starts the app again to look at the answer.
import UIKit

@MainActor
final class CrewSender: NSObject {
    static let shared = CrewSender()
    private let box = CrewBox.shared
    private var running: Task<Void, Never>?
    private var again = false

    /// No cookies of the system, no redirects.
    private lazy var straight: URLSession = {
        let setup = URLSessionConfiguration.ephemeral
        setup.httpCookieStorage = nil
        setup.httpShouldSetCookies = false
        setup.urlCache = nil
        #if DEBUG
        if !Lab.protocols.isEmpty { setup.protocolClasses = Lab.protocols }
        #endif
        return URLSession(configuration: setup, delegate: NoRedirect(), delegateQueue: nil)
    }()
    private final class NoRedirect: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                        completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
    }

    /// One call of the phone itself; nil = no answer.
    func call(_ pass: CrewPass, _ method: String, _ path: String, _ body: Data?) async -> (status: Int, body: Data)? {
        let box = self.box.mine
        guard var ask = CrewCall.request(pass, method, path) else { return nil }
        ask.httpBody = body
        guard let (data, answer) = try? await straight.data(for: ask), let http = answer as? HTTPURLResponse else { return nil }
        // an answer from before a new sign-in can be another station's
        if box.active, let station = CrewClock.date(http.value(forHTTPHeaderField: "Date")) { box.clock = CrewClock(station: station) }
        if CrewCall.signedOut(http.statusCode, data) {
            // «who am I» must say it too: a wrong end makes the phone silent
            if path != CrewCall.me { await over(box) } else if box.active, CrewSecrets.of(box.member)?.pass == pass { CrewPhone.ended() }
        }
        return (http.statusCode, data)
    }
    /// The station said that this sign-in is over.
    private func over(_ box: CrewBox) async {
        guard box.active, let pass = CrewSecrets.of(box.member)?.pass else { return }
        _ = await call(pass, "GET", CrewCall.me, nil)
    }

    /// Sends what waits. Comes back when all is there or iOS has the rest, within about 25 seconds.
    func flush() async {
        if let running {
            again = true
            return await running.value
        }
        let task = Task {
            let time = UIApplication.shared.beginBackgroundTask(withName: "crew.send")
            repeat {
                again = false
                for pause in [0, 2, 6] as [UInt64] {
                    try? await Task.sleep(nanoseconds: pause * 1_000_000_000)
                    if await round() { break }
                }
                await handOver()
            } while again
            running = nil
            UIApplication.shared.endBackgroundTask(time)
        }
        running = task
        await task.value
    }

    /// One try of everything; true when nothing is left. Item and session are of one sign-in.
    private func round() async -> Bool {
        let box = self.box.mine
        guard box.active, let pass = CrewSecrets.of(box.member)?.pass, !box.waiting().isEmpty else { return true }
        if box.clock?.now() == nil, box.unsent().contains(where: { !$0.exact }) { _ = await call(pass, "GET", CrewCall.me, nil) }
        box.correct(box.clock)
        // one press after the other: none that iOS still holds may follow the newer one
        await dropStale()
        await withTaskGroup(of: Void.self) { group in
            for item in box.waiting() {
                group.addTask {
                    guard box.active else { return }
                    let answer = await self.call(pass, item.method, item.path, item.body)
                    await self.settle(item.member, item.press, item.name, answer?.status, answer?.body ?? Data())
                }
            }
        }
        return box.waiting().isEmpty
    }

    private func settle(_ member: String, _ press: String, _ name: String, _ status: Int?, _ body: Data) {
        let box = CrewBox(self.box.folder, member: member), outcome = CrewCall.outcome(status, body, press: name.hasPrefix("answers/"))
        guard box.active, outcome != .later, !(name.hasPrefix("receipts/") && CrewCall.unknown(body)) else { return }
        let before = box.unsent().count
        box.settle(name, press: press, refused: outcome == .never, holds: CrewCall.holds(body))
        guard name.hasPrefix("answers/"), box.unsent().count < before else { return }
        if let alarm = box.alarms().first(where: { "answers/\(CrewBox.name($0.id)).json" == name }), let answer = box.answer(alarm.id) {
            CrewNotices.sayAgain(alarm.id, box)
            CrewPhone.tell("answer", ["alarmId": alarm.id, "answer": answer.answer, "sent": answer.sent, "refused": answer.refused])
        }
        CrewPhone.tell("state")
    }

    // MARK: iOS sends

    private static let id = "\(AppGroup.id).crew"
    private(set) lazy var later = URLSession(configuration: CrewCall.transfers(Self.id), delegate: self, delegateQueue: nil)
    /// sessions the notification extension began; iOS hands their end to the app
    private var receipts: [String: URLSession] = [:]
    private var finished: [String: () -> Void] = [:]
    private var bodies: [String: Data] = [:]

    private func dropStale() async {
        let tasks = await later.allTasks, items = box.mine.waiting()
        for task in tasks where CrewBox.Waiting.stale(task.taskDescription, items) { task.cancel() }
    }

    /// What waits goes to iOS, unless iOS has it already.
    func handOver() async {
        await dropStale()
        let box = self.box.mine
        guard !box.waiting().isEmpty else { return }
        let there = Set(await later.allTasks.compactMap(\.taskDescription))
        // read after the pause: somebody may have signed out meanwhile
        let items = box.waiting()
        guard box.active, !items.isEmpty, let pass = CrewSecrets.of(box.member)?.pass else { return }
        let folder = box.home.appendingPathComponent("out", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        // a task that nobody starts would stay with iOS and stand in the way of the next try
        for item in items where !there.contains(item.mark) {
            let file = folder.appendingPathComponent(CrewBox.name(item.mark))
            guard (try? item.body.write(to: file, options: .completeFileProtectionUntilFirstUserAuthentication)) != nil,
                  let task = CrewCall.transfer(item, file, in: later, pass) else { continue }
            task.earliestBeginDate = Date().addingTimeInterval(CrewCall.pause(Date().timeIntervalSince(item.at)))
            task.resume()
        }
        let used = Set(items.map { CrewBox.name($0.mark) })
        for old in (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? [] where !used.contains(old) { try? FileManager.default.removeItem(at: folder.appendingPathComponent(old)) }
    }

    /// Wakes the app when there is a network again, also after it was left: the station then hears of this phone
    /// (CrewPhone · tellAgain), in a call of its own.
    func wakeWhenBack(_ pass: CrewPass, after pause: TimeInterval) async {
        let box = self.box.mine
        guard !(await later.allTasks.contains { $0.taskDescription == Self.back }), box.active, let ask = CrewCall.nudge(pass) else { return }
        let task = later.downloadTask(with: ask)
        task.taskDescription = Self.back
        task.earliestBeginDate = Date().addingTimeInterval(pause)
        task.resume()
    }
    private static let back = "back"

    /// iOS started or woke the app because transfers ended (AppDelegate).
    func woken(_ id: String, _ done: @escaping () -> Void) {
        finished[id] = done
        if id == Self.id { _ = later } else if id.hasPrefix(CrewCall.receiptTransfers), receipts[id] == nil {
            receipts[id] = URLSession(configuration: CrewCall.transfers(id), delegate: self, delegateQueue: nil)
        } else if receipts[id] == nil { finished.removeValue(forKey: id)?() }
    }

    /// Signed out: nothing of the member goes out any more, but the word that ends the session (`handEndings`).
    func clear() {
        let old = box.member
        later.getAllTasks { [box] tasks in
            let own = box.active && box.member != old ? "\(box.member)|" : nil
            for task in tasks {
                let mark = task.taskDescription ?? ""
                if !mark.hasPrefix(Self.end), own.map({ !mark.hasPrefix($0) }) ?? true { task.cancel() }
            }
        }
    }

    /// Takes back the receipts of a sign-in that is over. ⚠️ More than once: iOS lets nobody else at a session of
    /// transfers while the extension that made it still runs, and does not say so.
    func cancelStrays() async {
        guard !box.strays().isEmpty else { return }
        let time = UIApplication.shared.beginBackgroundTask(withName: "crew.strays")
        for pause in [0, 3, 15] as [UInt64] {
            try? await Task.sleep(nanoseconds: pause * 1_000_000_000)
            for name in box.strays() {
                let id = CrewCall.receiptTransfers + name
                let session = receipts.removeValue(forKey: id) ?? URLSession(configuration: CrewCall.transfers(id), delegate: self, delegateQueue: nil)
                for task in await session.allTasks { task.cancel() }
                session.invalidateAndCancel()
            }
        }
        UIApplication.shared.endBackgroundTask(time)
    }

    // MARK: Sessions that the station still has to end (StationProxy · Ending)

    nonisolated private static let end = "end|"
    /// Its name with iOS, without the session itself.
    nonisolated private static func mark(_ ending: StationProxy.Ending) -> String { end + CrewBox.name(ending.cookie) }

    /// iOS asks the station as soon as there is a network, also with the app closed. `answered`: somebody else answered
    /// before, so the next try waits.
    func handEndings(answered: Bool = false) async {
        guard !StationProxy.shared.owed.isEmpty else { return }
        let there = Set(await later.allTasks.filter { $0.state != .completed }.compactMap(\.taskDescription))
        for ending in StationProxy.shared.owed where !there.contains(Self.mark(ending)) {
            guard var ask = CrewCall.request(CrewPass(station: ending.station, cookie: ending.cookie), "DELETE", CrewCall.session) else { continue }
            ask.timeoutInterval = 60
            let task = later.downloadTask(with: ask)
            task.taskDescription = Self.mark(ending)
            if answered { task.earliestBeginDate = Date().addingTimeInterval(min(max(Date().timeIntervalSince1970 - ending.at, 15), 24 * 3600)) }
            task.resume()
        }
    }
}

extension CrewSender: URLSessionDataDelegate, URLSessionDownloadDelegate {
    /// Of `wakeWhenBack` it only counts that it came; the end of a session has an answer. The file is gone after this call.
    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        guard downloadTask.taskDescription?.hasPrefix(Self.end) == true, let data = try? Data(contentsOf: location) else { return }
        let key = "\(session.configuration.identifier ?? "") \(downloadTask.taskIdentifier)"
        DispatchQueue.main.async { MainActor.assumeIsolated { self.bodies[key] = data } }
    }

    nonisolated func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        let key = "\(session.configuration.identifier ?? "") \(dataTask.taskIdentifier)"
        DispatchQueue.main.async { MainActor.assumeIsolated { self.bodies[key, default: Data()].append(data) } }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let key = "\(session.configuration.identifier ?? "") \(task.taskIdentifier)"
        let mark = task.taskDescription ?? "", parts = mark.split(separator: "|", maxSplits: 2).map(String.init)
        let status = error == nil ? (task.response as? HTTPURLResponse)?.statusCode : nil
        // iOS follows redirects in its own transfers: only the station's own word counts
        let same = task.response?.url?.host == task.originalRequest?.url?.host
        DispatchQueue.main.async {
            MainActor.assumeIsolated {
                let body = self.bodies.removeValue(forKey: key) ?? Data()
                if mark == Self.back { Task { await CrewPhone.tellAgain() } }
                // a proxy's answer or none: `onOwed` plans the next try
                if let ending = StationProxy.shared.owed.first(where: { Self.mark($0) == mark }) { StationProxy.shared.ended(ending.cookie, same ? status : nil, body) }
                guard parts.count == 3 else { return }
                self.settle(parts[0], parts[1], parts[2], same ? status : nil, body)
                if same, CrewCall.signedOut(status, body) { Task { await self.over(CrewBox(self.box.folder, member: parts[0])) } }
            }
        }
    }

    nonisolated func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        let id = session.configuration.identifier ?? ""
        DispatchQueue.main.async {
            MainActor.assumeIsolated {
                self.receipts.removeValue(forKey: id)?.finishTasksAndInvalidate()
                if id.hasPrefix(CrewCall.receiptTransfers) { self.box.arrived(String(id.dropFirst(CrewCall.receiptTransfers.count))) }
                Task {
                    await CrewPhone.tellAgain()
                    // what the station did not take is planned again before the app goes back to sleep
                    await self.handOver()
                    await self.handEndings()
                    self.finished.removeValue(forKey: id)?()
                }
            }
        }
    }
}
