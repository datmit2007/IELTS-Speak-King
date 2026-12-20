import AppKit
import Darwin
import UniformTypeIdentifiers
import WebKit

@MainActor
final class Launcher: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate,
                      WKScriptMessageHandler, WKDownloadDelegate {
    private let files = FileManager.default
    private let token = UUID().uuidString
    private let arguments = ProcessInfo.processInfo.arguments
    private var backend: Process?
    private var log: FileHandle?
    private var origin: URL?
    private var window: NSWindow?
    private var web: WKWebView?
    private var selected: (url: URL, textOnly: Bool)?
    private var downloads: [WKDownload: (temp: URL, destination: URL)] = [:]
    private var smoke: Bool { arguments.contains("--smoke-test") || arguments.contains("--smoke-ui") }

    func applicationDidFinishLaunching(_ notification: Notification) {
        Task {
            do {
                let support = try dataDirectory()
                let url = try await startBackend(in: support)
                origin = url
                if arguments.contains("--smoke-test") {
                    let (data, response) = try await URLSession.shared.data(from: url.appendingPathComponent("api/resources"))
                    guard (response as? HTTPURLResponse)?.statusCode == 200,
                          let status = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                          let packs = status["packs"] as? [[String: Any]], !packs.isEmpty else {
                        throw failure("The local server did not return its resource packs.")
                    }
                    print("macOS backend smoke check passed (\(packs.count) resource packs).")
                    stopBackend()
                    NSApp.terminate(nil)
                } else {
                    openWindow(at: url)
                }
            } catch {
                reportStartup(error)
            }
        }
    }

    private func dataDirectory() throws -> URL {
        let home: URL
        if let custom = ProcessInfo.processInfo.environment["SPEAK_KING_HOME"], !custom.isEmpty {
            home = URL(fileURLWithPath: custom, isDirectory: true)
        } else {
            home = try files.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                 appropriateFor: nil, create: true)
                .appendingPathComponent("IELTS Speak King", isDirectory: true)
        }
        let resolved = home.resolvingSymlinksInPath()
        try files.createDirectory(at: resolved, withIntermediateDirectories: true)
        return resolved
    }

    private func startBackend(in home: URL) async throws -> URL {
        guard let source = Bundle.main.resourceURL else { throw failure("Missing application resources.") }
        let runtime = source.appendingPathComponent("runtime")
        let ready = home.appendingPathComponent(".ready-" + UUID().uuidString)
        defer { try? files.removeItem(at: ready) }
        let logfile = home.appendingPathComponent("desktop.log")
        if !files.fileExists(atPath: logfile.path) {
            files.createFile(atPath: logfile.path, contents: nil)
        }
        let output = try FileHandle(forWritingTo: logfile)
        try output.truncate(atOffset: 0)
        log = output

        var environment = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("PYTHON") }
        environment["SPEAK_KING_HOME"] = home.path
        environment["SPEAK_KING_RUNTIME"] = runtime.path
        environment["SPEAK_KING_IMPORT_TOKEN"] = token
        environment["SPEAK_KING_MAC_LAUNCHER"] = String(getpid())
        environment["PYTHONNOUSERSITE"] = "1"
        let launcher = "import os,runpy,sys; os.setpgrp() if os.getpgrp()!=os.getpid() else None; "
            + "script=sys.argv.pop(1); sys.path.insert(0,os.path.dirname(script)); "
            + "runpy.run_path(script,run_name='__main__')"
        let process = Process()
        process.executableURL = runtime.appendingPathComponent("core/bin/python3")
        process.arguments = ["-B", "-u", "-c", launcher, source.appendingPathComponent("app/server.py").path,
                             "--no-open", "--ready-file", ready.path]
        process.environment = environment
        process.currentDirectoryURL = source
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = output
        try process.run()
        backend = process

        let deadline = ProcessInfo.processInfo.systemUptime + 15
        while process.isRunning && ProcessInfo.processInfo.systemUptime < deadline {
            if let address = try? String(contentsOf: ready, encoding: .ascii),
               let url = URL(string: address), url.scheme == "http", url.host == "127.0.0.1", url.port != nil {
                return url
            }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        throw failure("The local server could not start. See \(logfile.path).")
    }

    private func openWindow(at url: URL) {
        let config = WKWebViewConfiguration()
        config.mediaTypesRequiringUserActionForPlayback = []
        let controller = config.userContentController
        for name in ["speakKingVideo", "speakKingWindow", "speakKingSaveText"] {
            controller.add(self, name: name)
        }
        controller.addUserScript(WKUserScript(source: "window.speakKingDesktop = true;",
                                              injectionTime: .atDocumentStart, forMainFrameOnly: true))
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 800),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "IELTS Speak King"
        window.minSize = NSSize(width: 760, height: 500)
        window.contentView = view
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        self.window = window
        web = view
        view.load(URLRequest(url: url))
    }

    private func local(_ url: URL?) -> Bool {
        guard let url, let origin else { return false }
        return url.scheme == origin.scheme && url.host == origin.host && url.port == origin.port
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if local(action.request.url) || action.request.url?.absoluteString == "about:blank" {
            decisionHandler(action.shouldPerformDownload ? .download : .allow)
        } else {
            if action.navigationType == .linkActivated, let url = action.request.url,
               ["http", "https"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let attachment = (response.response as? HTTPURLResponse)?
            .value(forHTTPHeaderField: "Content-Disposition")?.lowercased().hasPrefix("attachment") == true
        decisionHandler(attachment || !response.canShowMIMEType ? .download : .allow)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if local(action.request.url) { webView.load(action.request) }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard local(frame.request.url), let window else { completionHandler(nil); return }
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.beginSheetModal(for: window) { result in
            completionHandler(result == .OK ? panel.urls : nil)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard arguments.contains("--smoke-ui") else { return }
        let check = """
            (() => {
                const logo = document.querySelector('#library-home .library-heading h1 img');
                return Boolean(window.speakKingDesktop && logo?.complete && logo.naturalWidth > 0);
            })()
            """
        webView.evaluateJavaScript(check) {
            value, error in
            if value as? Bool == true, error == nil {
                print("macOS WebKit library and logo smoke check passed.")
                self.stopBackend()
                NSApp.terminate(nil)
            } else {
                self.reportStartup(error ?? self.failure("The library page or its logo did not load."))
            }
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        if smoke { reportStartup(error) }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, local(message.frameInfo.request.url), let window else { return }
        if message.name == "speakKingWindow", let enabled = message.body as? Bool {
            if window.styleMask.contains(.fullScreen) != enabled { window.toggleFullScreen(nil) }
            return
        }
        guard let values = message.body as? [String: Any] else { return }
        if message.name == "speakKingSaveText" {
            saveTranscript(values, in: window)
        } else if values["action"] as? String == "select", let textOnly = values["textOnly"] as? Bool {
            selectMedia(textOnly: textOnly, extensions: values["extensions"] as? [String] ?? [], in: window)
        } else if values["action"] as? String == "import" {
            Task { await importMedia(values) }
        }
    }

    private func selectMedia(textOnly: Bool, extensions: [String], in window: NSWindow) {
        let picker = NSOpenPanel()
        let types: [UTType] = textOnly ? [.movie, .audio] : [.movie]
        picker.allowedContentTypes = types + extensions.compactMap { UTType(filenameExtension: $0) }
        picker.beginSheetModal(for: window) { [weak self] result in
            guard let self, result == .OK, let url = picker.url else { return }
            do {
                let info = try url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey])
                guard info.isRegularFile == true else { throw self.failure("Select a media file.") }
                self.selected = (url, textOnly)
                self.call("speakKingSelectedVideo", ["native": true, "name": url.lastPathComponent,
                                                     "size": info.fileSize ?? 0])
            } catch {
                self.call("speakKingSelectedVideo", ["error": error.localizedDescription])
            }
        }
    }

    private func importMedia(_ values: [String: Any]) async {
        guard let origin, let selection = selected, let textOnly = values["textOnly"] as? Bool,
              selection.textOnly == textOnly else {
            call("speakKingImportResult", ["error": "Select the original file again."])
            return
        }
        let route = textOnly ? "api/create/read" : "api/create/move"
        var request = URLRequest(url: origin.appendingPathComponent(route), timeoutInterval: 8)
        request.httpMethod = "POST"
        request.setValue(token, forHTTPHeaderField: "X-Speak-King-Import")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        do {
            let body = ["path": selection.url.path, "asr_mode": values["mode"] as? String ?? "",
                        "language": values["language"] as? String ?? "",
                        "speaker_count": values["speakerCount"] as? String ?? "",
                        "webm_codecs": values["webmCodecs"] as? String ?? "",
                        "hevc_tags": values["hevcTags"] as? String ?? ""]
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            let (data, response) = try await URLSession.shared.data(for: request)
            guard let reply = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let status = (response as? HTTPURLResponse)?.statusCode else {
                throw failure("The local server returned an invalid response.")
            }
            if status == 202 || reply["error"] is String {
                call("speakKingImportResult", reply)
            } else {
                throw failure("The local server could not import this file.")
            }
        } catch {
            call("speakKingImportResult", ["error": error.localizedDescription])
        }
    }

    private func saveTranscript(_ values: [String: Any], in window: NSWindow) {
        guard let id = values["id"] as? String, let name = values["name"] as? String,
              let text = values["text"] as? String else { return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.plainText]
        panel.nameFieldStringValue = name
        panel.beginSheetModal(for: window) { [weak self] result in
            guard let self else { return }
            var status = "cancel"
            if result == .OK, let url = panel.url {
                do {
                    try text.write(to: url, atomically: true, encoding: .utf8)
                    status = "ok"
                } catch { status = "error" }
            }
            self.call("speakKingSavedText", id, status)
        }
    }

    private func call(_ callback: String, _ arguments: Any...) {
        guard let payload = try? JSONSerialization.data(withJSONObject: arguments),
              let json = String(data: payload, encoding: .utf8) else { return }
        web?.evaluateJavaScript("window.\(callback)?.(...\(json));")
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        guard let window else { completionHandler(nil); return }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
        panel.beginSheetModal(for: window) { [weak self] result in
            guard let self, result == .OK, let destination = panel.url else { completionHandler(nil); return }
            let temp = destination.deletingLastPathComponent().appendingPathComponent(".speak-king-" + UUID().uuidString)
            self.downloads[download] = (temp, destination)
            completionHandler(temp)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let file = downloads.removeValue(forKey: download) else { return }
        defer { try? files.removeItem(at: file.temp) }
        do {
            if files.fileExists(atPath: file.destination.path) {
                _ = try files.replaceItemAt(file.destination, withItemAt: file.temp)
            } else {
                try files.moveItem(at: file.temp, to: file.destination)
            }
        } catch {
            NSAlert(error: error).runModal()
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if let file = downloads.removeValue(forKey: download) { try? files.removeItem(at: file.temp) }
        if (error as NSError).code != NSURLErrorCancelled { NSAlert(error: error).runModal() }
    }

    private func failure(_ message: String) -> NSError {
        NSError(domain: "IELTS Speak King", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
    }

    private func reportStartup(_ error: Error) {
        stopBackend()
        if smoke {
            FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
            exit(1)
        }
        NSAlert(error: error).runModal()
        NSApp.terminate(nil)
    }

    private func stopBackend() {
        if let backend, backend.isRunning {
            let pid = backend.processIdentifier
            if getpgid(pid) == pid { _ = kill(-pid, SIGTERM) }
            else { backend.terminate() }
        }
        try? log?.close()
    }
    func applicationWillTerminate(_ notification: Notification) { stopBackend() }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@MainActor
func runApplication() {
    let app = NSApplication.shared
    let launcher = Launcher()
    if CommandLine.arguments.contains("--smoke-test") {
        app.setActivationPolicy(.prohibited)
    } else {
        app.setActivationPolicy(.regular)
        let menu = NSMenu()
        let apple = NSMenuItem()
        let edit = NSMenuItem()
        apple.submenu = NSMenu()
        apple.submenu?.addItem(withTitle: "Quit IELTS Speak King", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        edit.submenu = NSMenu(title: "Edit")
        for (title, action, key) in [("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                                     ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
            edit.submenu?.addItem(withTitle: title, action: Selector(action), keyEquivalent: key)
        }
        menu.addItem(apple)
        menu.addItem(edit)
        app.mainMenu = menu
    }
    app.delegate = launcher
    app.run()
}

MainActor.assumeIsolated { runApplication() }
