import Cocoa
import WebKit
import Darwin

private let workspaceURL = URL(string: "http://127.0.0.1:8770/#weather")!

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var statusView: NSStackView!
    private var statusLabel: NSTextField!
    private var retryButton: NSButton!
    private var navigation: WKNavigation?
    private var committed = false
    private var navigationStarted: Date?
    // Retain canceled objects so their addresses cannot be recycled into valid IDs.
    private var ignoredNavigations: [ObjectIdentifier: WKNavigation] = [:]
    private var errorBanner: NSStackView!
    private var bannerLabel: NSTextField!
    private var launcher: Process?
    private var startupTimeout: DispatchWorkItem?
    private var smokeTimeout: DispatchWorkItem?
    private var attempt = UUID()
    private var closing = false
    private let smokeTest = CommandLine.arguments.contains("--smoke-test")

    func applicationDidFinishLaunching(_ notification: Notification) {
        configureMenu()
        configureWindow()
        if smokeTest {
            let timeout = DispatchWorkItem { self.smokeFailure("WebKit did not finish loading within 20 seconds.") }
            smokeTimeout = timeout
            DispatchQueue.main.asyncAfter(deadline: .now() + 20, execute: timeout)
            webView.isHidden = false
            statusView.isHidden = true
            navigation = webView.loadHTMLString("<html><body><h1>AtlasIQ</h1><p>Offline native window verification.</p></body></html>", baseURL: nil)
        } else {
            startWorkspace()
        }
    }

    private func configureMenu() {
        let menu = NSMenu()
        let appMenu = NSMenu(title: "AtlasIQ")
        appMenu.addItem(withTitle: "Open Workspace in Browser", action: #selector(openBrowser), keyEquivalent: "b")
        appMenu.addItem(withTitle: "Retry Workspace", action: #selector(retry), keyEquivalent: "r")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit AtlasIQ", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let appItem = NSMenuItem()
        appItem.submenu = appMenu
        menu.addItem(appItem)
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let editItem = NSMenuItem()
        editItem.submenu = edit
        menu.addItem(editItem)
        NSApp.mainMenu = menu
    }

    private func configureWindow() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "AtlasIQ"
        window.minSize = NSSize(width: 680, height: 480)
        window.center()
        let content = NSView()
        window.contentView = content
        webView = WKWebView(frame: .zero)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(webView)
        statusLabel = NSTextField(wrappingLabelWithString: "Starting your local workspace…")
        statusLabel.font = .systemFont(ofSize: 17)
        statusLabel.isSelectable = true
        let title = NSTextField(labelWithString: "AtlasIQ")
        title.font = .systemFont(ofSize: 32, weight: .semibold)
        retryButton = NSButton(title: "Try Again", target: self, action: #selector(retry))
        let browserButton = NSButton(title: "Open in Browser", target: self, action: #selector(openBrowser))
        let buttons = NSStackView(views: [retryButton, browserButton])
        buttons.spacing = 12
        statusView = NSStackView(views: [title, statusLabel, buttons])
        statusView.orientation = .vertical
        statusView.alignment = .leading
        statusView.spacing = 20
        statusView.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(statusView)
        NSLayoutConstraint.activate([
            webView.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            webView.topAnchor.constraint(equalTo: content.topAnchor),
            webView.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            statusView.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            statusView.centerYAnchor.constraint(equalTo: content.centerYAnchor),
            statusView.widthAnchor.constraint(lessThanOrEqualToConstant: 600),
            statusView.leadingAnchor.constraint(greaterThanOrEqualTo: content.leadingAnchor, constant: 40),
            statusView.trailingAnchor.constraint(lessThanOrEqualTo: content.trailingAnchor, constant: -40)
        ])
        bannerLabel = NSTextField(wrappingLabelWithString: "")
        bannerLabel.isSelectable = true
        bannerLabel.setContentHuggingPriority(.defaultLow, for: .horizontal)
        let bannerRetry = NSButton(title: "Try Again", target: self, action: #selector(retry))
        let dismiss = NSButton(title: "Dismiss", target: self, action: #selector(dismissBanner))
        errorBanner = NSStackView(views: [bannerLabel, bannerRetry, dismiss])
        errorBanner.spacing = 12
        errorBanner.edgeInsets = NSEdgeInsets(top: 12, left: 16, bottom: 12, right: 16)
        errorBanner.wantsLayer = true
        errorBanner.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        errorBanner.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(errorBanner)
        NSLayoutConstraint.activate([
            errorBanner.topAnchor.constraint(equalTo: content.topAnchor, constant: 12),
            errorBanner.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 12),
            errorBanner.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -12)
        ])
        errorBanner.isHidden = true
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func retry() {
        guard !smokeTest else { return }
        startWorkspace()
    }

    private func startWorkspace() {
        cancelLauncher()
        let currentAttempt = UUID()
        attempt = currentAttempt
        showStatus("Starting your local workspace…", retryEnabled: false)
        guard let root = Bundle.main.object(forInfoDictionaryKey: "AtlasIQProjectPath") as? String,
              FileManager.default.fileExists(atPath: root + "/Start Corridor.command") else {
            showStatus("The AtlasIQ project folder is missing. Rebuild using macos/build.sh from its new location.")
            return
        }
        // A file avoids pipe-buffer deadlocks even if the launcher emits large diagnostics.
        let logURL = FileManager.default.temporaryDirectory.appendingPathComponent("atlasiq-start-\(currentAttempt).log")
        do {
            guard FileManager.default.createFile(atPath: logURL.path, contents: nil,
                                                attributes: [.posixPermissions: 0o600]) else {
                throw NSError(domain: "AtlasIQ", code: 1, userInfo: [NSLocalizedDescriptionKey: "Could not create the startup diagnostic file."])
            }
            let output = try FileHandle(forWritingTo: logURL)
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/bin/zsh")
            process.arguments = [root + "/Start Corridor.command", "--no-open"]
            process.currentDirectoryURL = URL(fileURLWithPath: root)
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = output
            process.standardError = output
            process.terminationHandler = { process in
                try? output.close()
                let reader = try? FileHandle(forReadingFrom: logURL)
                let data = (try? reader?.read(upToCount: 16_384)) ?? nil
                try? reader?.close()
                try? FileManager.default.removeItem(at: logURL)
                let detail = data.flatMap { String(data: $0, encoding: .utf8) } ?? ""
                DispatchQueue.main.async {
                    guard !self.closing, self.attempt == currentAttempt else { return }
                    self.startupTimeout?.cancel()
                    self.startupTimeout = nil
                    self.launcher = nil
                    if process.terminationStatus == 0 {
                        self.showStatus("Opening your local dashboard…", retryEnabled: false)
                        self.navigationStarted = Date()
                        self.logNavigation("request", url: workspaceURL)
                        // Cold macOS/WebKit launches have taken 29–63 seconds on
                        // this machine. Keep that finite allowance separate from
                        // service startup, and reveal content immediately at commit.
                        self.navigation = self.webView.load(URLRequest(url: workspaceURL, timeoutInterval: 90))
                    } else {
                        self.showStatus("The local workspace could not start.\n\n\(detail)\nSee ~/Library/Logs/AtlasIQ/corridor.log")
                    }
                }
            }
            launcher = process
            do { try process.run() }
            catch {
                launcher = nil
                try? output.close()
                try? FileManager.default.removeItem(at: logURL)
                throw error
            }
            let timeout = DispatchWorkItem {
                guard self.attempt == currentAttempt else { return }
                self.cancelLauncher()
                self.showStatus("The local workspace did not start within 75 seconds. See ~/Library/Logs/AtlasIQ/corridor.log, then try again.")
            }
            startupTimeout = timeout
            DispatchQueue.main.asyncAfter(deadline: .now() + 75, execute: timeout)
        } catch {
            showStatus("Could not launch the local workspace: \(error.localizedDescription)")
        }
    }

    private func cancelLauncher() {
        attempt = UUID()
        startupTimeout?.cancel()
        startupTimeout = nil
        if let process = launcher, process.isRunning {
            process.terminate()
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
                if process.isRunning { kill(process.processIdentifier, SIGKILL) }
            }
        }
        launcher = nil
        if let navigation { ignoredNavigations[ObjectIdentifier(navigation)] = navigation }
        if ignoredNavigations.count > 100 { ignoredNavigations.removeAll() }
        navigation = nil
        committed = false
        webView?.stopLoading()
    }

    private func showStatus(_ message: String, retryEnabled: Bool = true) {
        // Keep WebKit drawable while loading; hiding it until didFinish can leave
        // an otherwise loaded document invisible while subresources are pending.
        webView.isHidden = false
        errorBanner.isHidden = true
        statusView.isHidden = false
        statusLabel.stringValue = message
        retryButton.isEnabled = retryEnabled
    }

    @objc private func openBrowser() { NSWorkspace.shared.open(workspaceURL) }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        closing = true
        smokeTimeout?.cancel()
        cancelLauncher()
    }

    private func smokeFailure(_ message: String) {
        fputs("AtlasIQ native WebKit smoke test failed: \(message)\n", stderr)
        exit(1)
    }

    @objc private func dismissBanner() { errorBanner.isHidden = true }

    // Record only origins and paths: no query strings, fragments, headers or data.
    // The file is bounded to approximately 64 KB and contains navigation metadata.
    private func logNavigation(_ event: String, url: URL? = nil, error: NSError? = nil) {
        let directory = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/AtlasIQ", isDirectory: true)
        let logURL = directory.appendingPathComponent("native.log")
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            if let size = try? logURL.resourceValues(forKeys: [.fileSizeKey]).fileSize, size > 65_536 {
                try FileManager.default.removeItem(at: logURL)
            }
            if !FileManager.default.fileExists(atPath: logURL.path) {
                FileManager.default.createFile(atPath: logURL.path, contents: nil,
                                              attributes: [.posixPermissions: 0o600])
            }
            let handle = try FileHandle(forWritingTo: logURL)
            defer { try? handle.close() }
            try handle.seekToEnd()
            let location = url.map { "\($0.scheme ?? "")://\($0.host ?? "")\($0.port.map { ":\($0)" } ?? "")\($0.path)" } ?? "unknown"
            let elapsed = navigationStarted.map { String(format: "%.2f", Date().timeIntervalSince($0)) } ?? "unknown"
            let identity = navigation.map { String(describing: ObjectIdentifier($0)) } ?? "none"
            let line = "\(ISO8601DateFormatter().string(from: Date())) \(event) attempt=\(attempt) navigation=\(identity) committed=\(committed) elapsed=\(elapsed)s url=\(location) error=\(error?.domain ?? "none"):\(error?.code ?? 0)\n"
            try handle.write(contentsOf: Data(line.utf8))
        } catch { /* Diagnostics must never prevent the workspace opening. */ }
    }

    private func current(_ candidate: WKNavigation?) -> Bool {
        guard !closing, let candidate, let navigation else { return false }
        return candidate === navigation && ignoredNavigations[ObjectIdentifier(candidate)] == nil
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation candidate: WKNavigation!) {
        guard !closing, let candidate,
              ignoredNavigations[ObjectIdentifier(candidate)] == nil else { return }
        // This delegate callback represents a new top-level navigation, including
        // a normal in-app link. Subframe requests never replace this identity.
        navigation = candidate
        committed = false
        navigationStarted = Date()
        errorBanner.isHidden = true
        logNavigation("started", url: webView.url)
    }

    func webView(_ webView: WKWebView, didCommit candidate: WKNavigation!) {
        guard current(candidate) else { return }
        committed = true
        statusView.isHidden = true
        webView.isHidden = false
        logNavigation("committed", url: webView.url)
    }

    func webView(_ webView: WKWebView, didFinish candidate: WKNavigation!) {
        guard current(candidate) else { return }
        logNavigation("finished", url: webView.url)
        if smokeTest {
            smokeTimeout?.cancel()
            print("AtlasIQ native WebKit smoke test passed")
            NSApp.terminate(nil)
        } else {
            statusView.isHidden = true
            webView.isHidden = false
        }
    }

    private func navigationFailed(_ error: Error, navigation candidate: WKNavigation?) {
        let detail = error as NSError
        let failingURL = (detail.userInfo[NSURLErrorFailingURLErrorKey] as? URL)
            ?? (detail.userInfo[NSURLErrorFailingURLStringErrorKey] as? String).flatMap(URL.init(string:))
        guard current(candidate) else {
            logNavigation("ignored-stale-failure", url: failingURL, error: detail)
            return
        }
        if detail.domain == NSURLErrorDomain && detail.code == NSURLErrorCancelled { return }
        logNavigation("failed", url: failingURL, error: detail)
        if smokeTest { smokeFailure(error.localizedDescription) }
        if committed {
            // Preserve a document that already rendered when a later load fails.
            bannerLabel.stringValue = "Part of the workspace could not finish loading. \(error.localizedDescription)"
            errorBanner.isHidden = false
        } else {
            showStatus("The local workspace could not load.\n\n\(error.localizedDescription)\n\nTry again or open it in your browser. Diagnostics: ~/Library/Logs/AtlasIQ/native.log")
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        navigationFailed(error, navigation: navigation)
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        navigationFailed(error, navigation: navigation)
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        logNavigation("content-process-terminated", url: webView.url)
        if smokeTest { smokeFailure("The WebKit content process terminated.") }
        showStatus("The web content process stopped. Try again to reload your workspace.")
    }

    private func isLocal(_ url: URL) -> Bool {
        url.scheme == "http" && url.host == "127.0.0.1" && url.port == 8770
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        let allowed = isLocal(url) || url.scheme == "blob" || url.absoluteString == "about:blank"
        if allowed {
            decisionHandler(navigationAction.shouldPerformDownload ? .download : .allow)
        } else {
            if ["http", "https"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(navigationResponse.canShowMIMEType ? .allow : .download)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            if isLocal(url) { navigation = webView.load(URLRequest(url: url)) }
            else if ["http", "https"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
        }
        return nil
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.url : nil) }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let alert = NSAlert()
        alert.messageText = "Download could not finish"
        alert.informativeText = error.localizedDescription
        alert.beginSheetModal(for: window)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.setActivationPolicy(.regular)
app.delegate = delegate
app.run()
