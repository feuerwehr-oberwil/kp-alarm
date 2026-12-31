// The page's «Filesystem» and «Share» (web: lib/native/share), under the names of Capacitor's plugins. Those read and
// hand over every file of the app; these know only what the page itself writes to hand it over.
import Capacitor

@objc(PageFiles)
class PageFiles: CAPPlugin, CAPBridgedPlugin {
    let identifier = "PageFiles"
    let jsName = "Filesystem"
    let pluginMethods: [CAPPluginMethod] = [CAPPluginMethod(name: "writeFile", returnType: CAPPluginReturnPromise)]
    static let folder = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("shared", isDirectory: true)

    /// Handed over by then: none waits for the next start.
    override func load() { Self.clear() }
    /// Also with the sign-out: an attachment is the member's.
    static func clear() { try? FileManager.default.removeItem(at: folder) }

    @objc func writeFile(_ call: CAPPluginCall) {
        guard let name = call.getString("path"), !name.isEmpty, !name.hasPrefix("."), !name.contains("/"), let data = call.getString("data").flatMap({ Data(base64Encoded: $0) }) else { return call.reject("No file") }
        let file = Self.folder.appendingPathComponent(name)
        do {
            try FileManager.default.createDirectory(at: Self.folder, withIntermediateDirectories: true)
            try data.write(to: file, options: .atomic)
            call.resolve(["uri": file.absoluteString])
        } catch { call.reject("File failed") }
    }
}

/// What the system shows over the page for the member: the calendar's form, the sheet of a file. ⚠️ An alarm that waits for
/// an answer closes it, also while it still comes up: the page and its answer lie under it.
@MainActor
enum Cover {
    private static weak var shown: UIViewController?
    private static var closed: (() -> Void)?
    private static var tooLate = false
    /// The page says so: it also learns of an alarm whose push never came.
    static var alarmAsks = false { didSet { if alarmAsks { alarm() } } }

    /// `closed`: an alarm took it away. False when something else is up already, or an alarm asks.
    static func show(_ cover: UIViewController, over host: UIViewController?, done: (() -> Void)? = nil, closed: (() -> Void)? = nil) -> Bool {
        guard !alarmAsks, let host, host.presentedViewController == nil else { return false }
        (shown, Self.closed, tooLate) = (cover, closed, false)
        host.present(cover, animated: true) {
            done?()
            if tooLate || alarmAsks { alarm() }
        }
        return true
    }
    static func alarm() {
        guard let shown else { return }
        // UIKit ignores it until the cover stands
        if shown.isBeingPresented { return tooLate = true }
        // a swipe takes it away already: only if the member lets go early it is still there
        if shown.isBeingDismissed, let swipe = shown.transitionCoordinator {
            swipe.animate(alongsideTransition: nil, completion: { if $0.isCancelled { alarm() } })
            return
        }
        let closed = Self.closed
        (Self.shown, Self.closed) = (nil, nil)
        // through the page's own screen: the cover may have one over itself
        (shown.presentingViewController ?? shown).dismiss(animated: false) { closed?() }
    }
}

@objc(PageShare)
class PageShare: CAPPlugin, CAPBridgedPlugin {
    let identifier = "PageShare"
    let jsName = "Share"
    let pluginMethods: [CAPPluginMethod] = [CAPPluginMethod(name: "share", returnType: CAPPluginReturnPromise)]

    @objc func share(_ call: CAPPluginCall) {
        let files = (call.getArray("files", String.self) ?? []).compactMap { URL(string: $0)?.lastPathComponent }.map(PageFiles.folder.appendingPathComponent)
        guard !files.isEmpty else { return call.reject("No file") }
        DispatchQueue.main.async {
            let sheet = UIActivityViewController(activityItems: files, applicationActivities: nil)
            sheet.completionWithItemsHandler = { _, done, _, _ in done ? call.resolve() : call.reject("Closed") }
            if !Cover.show(sheet, over: self.bridge?.viewController, closed: { call.reject("Closed") }) { call.reject("Busy") }
        }
    }
}
