// The app's one screen: the web code inside the app, with its native parts.
import Capacitor
import UIKit
import WebKit

class AppController: CAPBridgeViewController {
    override func capacitorDidLoad() {
        for part in [NoHttp(), NoCookies(), NoWebView(), PageFiles(), PageShare(), StationPlugin(), CrewPhone()] as [CAPPlugin] { bridge?.registerPluginInstance(part) }
        if let webView { SwipeBack.start(on: webView) }
        #if DEBUG
        if let webView { Lab.prepare(webView) }
        #endif
        largeText()
        NotificationCenter.default.addObserver(forName: UIContentSizeCategory.didChangeNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.largeText() }
        }
        // the start screen's ground, until the page paints its own
        let ground = UIColor(named: "Boot")
        view.backgroundColor = ground
        webView?.backgroundColor = ground
        webView?.scrollView.backgroundColor = ground
    }

    /// The page's text goes with the system's text size, up to 130 %: the layout holds that, and the web view does nothing by itself for
    /// sizes in px. For the page that is there and for each new one, where the last script wins.
    private func largeText() {
        let size = min(max(UIFontMetrics.default.scaledValue(for: 100), 100), 130)
        let script = "document.documentElement.style.webkitTextSizeAdjust = '\(Int(size))%'"
        webView?.configuration.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        webView?.evaluateJavaScript(script)
    }

    #if DEBUG
    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        Lab.ask(self)
    }
    #endif

    /// Capacitor's web view with the station's proxy in front of the files. A scheme can only get its handler once, so
    /// this is a new configuration with everything Capacitor set on its own.
    override func webView(with frame: CGRect, configuration given: WKWebViewConfiguration) -> WKWebView {
        guard let files = given.urlSchemeHandler(forURLScheme: InstanceDescriptorDefaults.scheme) else { fatalError("Capacitor has no handler for its files") }
        let own = WKWebViewConfiguration()
        own.websiteDataStore = given.websiteDataStore
        own.userContentController = given.userContentController
        own.preferences = given.preferences
        own.defaultWebpagePreferences = given.defaultWebpagePreferences
        own.applicationNameForUserAgent = given.applicationNameForUserAgent
        own.allowsInlineMediaPlayback = given.allowsInlineMediaPlayback
        own.mediaTypesRequiringUserActionForPlayback = given.mediaTypesRequiringUserActionForPlayback
        own.suppressesIncrementalRendering = given.suppressesIncrementalRendering
        own.setURLSchemeHandler(StationScheme(proxy: .shared, files: files), forURLScheme: InstanceDescriptorDefaults.scheme)
        return PageView(frame: frame, configuration: own)
    }
}

/// Without the bar «‹ › Fertig» over the keyboard: it takes the room of a line, and a tap beside the field puts the keyboard away.
private final class PageView: WKWebView {
    override var inputAccessoryView: UIView? { nil }
}

extension StationProxy {
    static let shared: StationProxy = {
        let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        #if DEBUG
        let protocols = Lab.protocols
        #else
        let protocols: [AnyClass] = []
        #endif
        return StationProxy(folder: folder, vault: .init(read: { CrewSecrets.session }, write: { CrewSecrets.session = $0 }),
                            notes: .init(read: { CrewSecrets.endings }, write: { CrewSecrets.endings = $0 }),
                            kind: Bundle.main.object(forInfoDictionaryKey: "StationKind") as? String ?? "", protocols: protocols)
    }()
}

/// Capacitor always brings a plugin that asks any server, one for the system's cookies and one that opens another folder
/// as the page. The page has the proxy instead, so these take their names and can do nothing.
@objc(NoHttp)
class NoHttp: CAPPlugin, CAPBridgedPlugin {
    let identifier = "CAPHttpPlugin"
    let jsName = "CapacitorHttp"
    let pluginMethods: [CAPPluginMethod] = []
}
@objc(NoCookies)
class NoCookies: CAPPlugin, CAPBridgedPlugin {
    let identifier = "CAPCookiesPlugin"
    let jsName = "CapacitorCookies"
    let pluginMethods: [CAPPluginMethod] = []
}
@objc(NoWebView)
class NoWebView: CAPPlugin, CAPBridgedPlugin {
    let identifier = "CAPWebViewPlugin"
    let jsName = "WebView"
    let pluginMethods: [CAPPluginMethod] = []
}
