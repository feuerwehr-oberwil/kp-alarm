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

@objc(PageShare)
class PageShare: CAPPlugin, CAPBridgedPlugin {
    let identifier = "PageShare"
    let jsName = "Share"
    let pluginMethods: [CAPPluginMethod] = [CAPPluginMethod(name: "share", returnType: CAPPluginReturnPromise)]

    @objc func share(_ call: CAPPluginCall) {
        let files = (call.getArray("files", String.self) ?? []).compactMap { URL(string: $0)?.lastPathComponent }.map(PageFiles.folder.appendingPathComponent)
        guard !files.isEmpty else { return call.reject("No file") }
        DispatchQueue.main.async {
            guard let host = self.bridge?.viewController, host.presentedViewController == nil else { return call.reject("Busy") }
            let sheet = UIActivityViewController(activityItems: files, applicationActivities: nil)
            sheet.completionWithItemsHandler = { _, done, _, _ in done ? call.resolve() : call.reject("Closed") }
            host.present(sheet, animated: true)
        }
    }
}
