// The page's «Station» (web: native/station): which station the app belongs to, the way in and the way out.
import Capacitor

@objc(StationPlugin)
class StationPlugin: CAPPlugin, CAPBridgedPlugin {
    let identifier = "StationPlugin"
    let jsName = "Station"
    let pluginMethods: [CAPPluginMethod] = ["current", "choose", "leave"].map { CAPPluginMethod(name: $0, returnType: CAPPluginReturnPromise) }

    private static func words(_ station: Station?) -> [String: Any] { ["url": station?.url as Any? ?? NSNull(), "name": station?.name as Any? ?? NSNull()] }

    @objc func current(_ call: CAPPluginCall) { call.resolve(Self.words(StationProxy.shared.station)) }

    @objc func choose(_ call: CAPPluginCall) {
        let take = call.getBool("take") ?? false, path = StationPath.start(call.getString("path"))
        StationProxy.shared.choose(call.getString("url") ?? "", take: take) { found in
            switch found {
            case .no(let reason): call.resolve(["ok": false, "reason": reason.rawValue])
            case .station(let station):
                call.resolve(Self.words(station).merging(["ok": true]) { $1 })
                if take { self.open(path) }
            }
        }
    }

    /// The end of the session also ends the alarms on this phone (CrewPhone · signInChanged); without one they end here.
    @objc func leave(_ call: CAPPluginCall) {
        StationProxy.shared.leave()
        DispatchQueue.main.async {
            MainActor.assumeIsolated { CrewPhone.stop() }
            call.resolve()
            self.open("/")
        }
    }

    private func open(_ path: String) {
        DispatchQueue.main.async {
            guard let own = self.bridge?.config.serverURL, let url = URL(string: path, relativeTo: own) else { return }
            self.webView?.load(URLRequest(url: url))
        }
    }
}
