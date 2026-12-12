import AppKit
import WebKit

private let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.3.0"
private let repositoryURL = URL(string: "https://github.com/pmoj1/atlasiq-corridor-lifeline")!
private let releasesURL = repositoryURL.appendingPathComponent("releases")

struct CloudOrigin: Equatable {
    let url: URL
    static func parse(_ input: String) -> CloudOrigin? {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, text.count <= 2048,
              !text.contains("%"), !text.contains("\\"),
              !text.unicodeScalars.contains(where: { CharacterSet.whitespacesAndNewlines.contains($0) || CharacterSet.controlCharacters.contains($0) }),
              var parts = URLComponents(string: text), parts.scheme?.lowercased() == "https",
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/", parts.port == nil || parts.port == 443,
              let rawHost = parts.host, !rawHost.isEmpty else { return nil }
        let host = rawHost.lowercased()
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        guard host.count <= 253, labels.count >= 2,
              !host.contains(":"), !host.hasSuffix("."),
              !host.allSatisfy({ $0.isNumber || $0 == "." }),
              labels.last?.allSatisfy({ (97...122).contains($0.asciiValue ?? 0) }) == true,
              !["localhost", "local", "internal", "invalid", "test"].contains(String(labels.last!)),
              host != "github.com", !host.hasSuffix(".github.com"),
              host != "github.io", !host.hasSuffix(".github.io"),
              labels.allSatisfy({ label in
                  !label.isEmpty && label.count <= 63 && label.first != "-" && label.last != "-" &&
                  label.utf8.allSatisfy { (48...57).contains($0) || (97...122).contains($0) || $0 == 45 }
              }), let url = parts.url else { return nil }
        parts.scheme = "https"; parts.host = host; parts.port = nil; parts.path = ""
        guard let canonical = parts.url, url.host != nil else { return nil }
        return CloudOrigin(url: canonical)
    }
    func contains(_ target: URL) -> Bool {
        guard let parts = URLComponents(url: target, resolvingAgainstBaseURL: false) else { return false }
        return parts.scheme?.lowercased() == "https" && parts.host?.lowercased() == url.host?.lowercased()
            && (parts.port == nil || parts.port == 443) && parts.user == nil && parts.password == nil
    }
}

func runSelfTests() {
    let accepted = ["https://atlasiq.onrender.com", "https://atlas.example.com/", " HTTPS://ATLAS.EXAMPLE.COM:443/ "]
    let rejected = ["", "http://atlas.example.com", "https://user:secret@atlas.example.com", "https://atlas.example.com/path", "https://atlas.example.com?token=secret", "https://atlas.example.com#office", "https://localhost", "https://127.0.0.1", "https://[::1]", "https://10.0.0.1", "https://2130706433", "https://atlas.local", "https://atlas.internal", "https://pmoj1.github.io", "https://github.com", "https://atlas.example.com:8080", "https://bad_host.example.com", "https://bad-.example.com", "https://atlas.example.com\\@evil.com", "https://atlas.example.com%2f.evil.com", "https://atlas.example.com\n.evil.com", "https://0x7f.0.0.1", "https://0177.0.0.1"]
    for input in accepted { precondition(CloudOrigin.parse(input) != nil, "Rejected valid origin") }
    for input in rejected { precondition(CloudOrigin.parse(input) == nil, "Accepted unsafe origin") }
    let origin = CloudOrigin.parse("https://atlas.example.com")!
    precondition(origin.contains(URL(string: "https://atlas.example.com/office/?view=agents")!))
    precondition(!origin.contains(URL(string: "https://atlas.example.com.evil.com/office/")!))
    precondition(!origin.contains(URL(string: "http://atlas.example.com/office/")!))
    precondition(!origin.contains(URL(string: "https://atlas.example.com:444/office/")!))
    precondition(!origin.contains(URL(string: "https://user@atlas.example.com/office/")!))
    precondition(origin.url.absoluteString == "https://atlas.example.com")
    print("AtlasIQ cloud-origin and navigation self-tests passed (33 assertions)")
}

if CommandLine.arguments.contains("--self-test") { runSelfTests(); exit(0) }
if CommandLine.arguments.contains("--version") { print("AtlasIQ \(appVersion)"); exit(0) }

final class AtlasApp: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, NSWindowDelegate {
    private var window: NSWindow!
    private var content: NSView!
    private var webView: WKWebView!
    private var status = NSTextField(labelWithString: "Cloud server not configured")
    private var serverField = NSTextField(string: "")
    private var setupMessage = NSTextField(wrappingLabelWithString: "")
    private var origin: CloudOrigin?
    private var healthTask: URLSessionDataTask?
    private var checkingGeneration = 0
    private let savedOriginKey = "AtlasIQCloudOrigin"

    func applicationDidFinishLaunching(_ notification: Notification) {
        installMenus()
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 900), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "AtlasIQ — Cloud Command Centre"
        window.appearance = NSAppearance(named: .darkAqua)
        window.minSize = NSSize(width: 800, height: 600)
        window.center(); window.delegate = self
        content = NSView(); window.contentView = content
        showSetup()
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        if let saved = UserDefaults.standard.string(forKey: savedOriginKey), let parsed = CloudOrigin.parse(saved) {
            serverField.stringValue = parsed.url.absoluteString
            connect(nil)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) { healthTask?.cancel(); webView?.stopLoading() }

    private func installMenus() {
        let menu = NSMenu(); NSApp.mainMenu = menu
        let appItem = NSMenuItem(); menu.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        let aboutItem = appMenu.addItem(withTitle: "About AtlasIQ", action: #selector(about), keyEquivalent: ""); aboutItem.target = self
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit AtlasIQ", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let editItem = NSMenuItem(); menu.addItem(editItem); let edit = NSMenu(title: "Edit"); editItem.submenu = edit
        for (name, selector, key) in [("Cut", #selector(NSText.cut(_:)), "x"), ("Copy", #selector(NSText.copy(_:)), "c"), ("Paste", #selector(NSText.paste(_:)), "v"), ("Select All", #selector(NSText.selectAll(_:)), "a")] { edit.addItem(withTitle: name, action: selector, keyEquivalent: key) }
        let workspaceItem = NSMenuItem(); menu.addItem(workspaceItem); let workspace = NSMenu(title: "Workspace"); workspaceItem.submenu = workspace
        for (name, action, key) in [("Reload", #selector(reloadPage), "r"), ("Open Agent Office", #selector(openOffice), "1"), ("Change Cloud Server…", #selector(changeServer), ","), ("Open in Browser", #selector(openBrowser), "b"), ("GitHub Downloads", #selector(openReleases), "")] {
            let item = workspace.addItem(withTitle: name, action: action, keyEquivalent: key); item.target = self
        }
    }

    @objc private func about() {
        let alert = NSAlert(); alert.messageText = "AtlasIQ \(appVersion)"
        alert.informativeText = "Cloud operational intelligence command centre. This app displays your configured AtlasIQ server. Monitoring and model execution run on that server, independently of this Mac."
        alert.runModal()
    }
    private func clearContent() {
        webView?.stopLoading(); webView = nil
        for view in content.subviews { view.removeFromSuperview() }
    }
    private func label(_ text: String, size: CGFloat = 15, weight: NSFont.Weight = .regular) -> NSTextField {
        let field = NSTextField(wrappingLabelWithString: text); field.font = .systemFont(ofSize: size, weight: weight); field.textColor = .labelColor; return field
    }
    private func button(_ title: String, _ action: Selector) -> NSButton {
        let result = NSButton(title: title, target: self, action: action); result.bezelStyle = .rounded; return result
    }
    private func showSetup(_ error: String? = nil) {
        clearContent()
        let title = label("AtlasIQ", size: 42, weight: .bold)
        title.textColor = NSColor(calibratedRed: 0.84, green: 0.64, blue: 0.30, alpha: 1)
        let subtitle = label("Cloud command centre", size: 23, weight: .semibold)
        let explanation = label("Connect this desktop app to your deployed AtlasIQ backend. The cloud server runs the intelligence feeds, Chief of Staff and agents while your Mac is off.")
        let prompt = label("AtlasIQ HTTPS server address", weight: .semibold)
        serverField = NSTextField(string: origin?.url.absoluteString ?? UserDefaults.standard.string(forKey: savedOriginKey) ?? "")
        serverField.placeholderString = "https://your-atlasiq-server.onrender.com"
        serverField.setAccessibilityLabel("AtlasIQ HTTPS cloud server address")
        serverField.target = self; serverField.action = #selector(connect)
        let note = label("Enter the backend origin only. GitHub hosts the code and app download; GitHub Pages cannot run AtlasIQ’s Python backend. Do not enter an API key or access token here.", size: 13)
        setupMessage = label(error ?? "Cloud server not configured. No connection or monitoring has been verified by this app.", size: 13)
        setupMessage.textColor = error == nil ? .secondaryLabelColor : .systemRed
        let buttons = NSStackView(views: [button("Connect to cloud server", #selector(connect)), button("GitHub downloads", #selector(openReleases))]); buttons.spacing = 10
        let stack = NSStackView(views: [title, subtitle, explanation, prompt, serverField, note, buttons, setupMessage])
        stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 19
        stack.translatesAutoresizingMaskIntoConstraints = false; content.addSubview(stack)
        NSLayoutConstraint.activate([stack.centerXAnchor.constraint(equalTo: content.centerXAnchor), stack.centerYAnchor.constraint(equalTo: content.centerYAnchor), stack.widthAnchor.constraint(equalToConstant: 620), serverField.widthAnchor.constraint(equalTo: stack.widthAnchor)])
    }

    @objc private func connect(_ sender: Any?) {
        guard let parsed = CloudOrigin.parse(serverField.stringValue) else {
            setupMessage.stringValue = "Use an HTTPS cloud origin such as https://atlas.example.com, without a path, credentials or query. Local addresses and GitHub Pages are not cloud backends."
            setupMessage.textColor = .systemRed; return
        }
        checkingGeneration += 1; let generation = checkingGeneration
        healthTask?.cancel()
        setupMessage.stringValue = "Checking the configured server’s AtlasIQ health endpoint…"
        setupMessage.textColor = .secondaryLabelColor
        var request = URLRequest(url: parsed.url.appendingPathComponent("api/health")); request.timeoutInterval = 15; request.cachePolicy = .reloadIgnoringLocalCacheData
        let health = HealthRedirectPolicy(origin: parsed)
        healthTask = health.start(request: request) { [weak self] verified in
            DispatchQueue.main.async {
                guard let self = self, generation == self.checkingGeneration else { return }
                guard verified else {
                    self.setupMessage.stringValue = "Could not verify an AtlasIQ server at that address. Check the deployment, internet connection and HTTPS certificate. No certificate warning was bypassed."
                    self.setupMessage.textColor = .systemRed; return
                }
                self.origin = parsed; UserDefaults.standard.set(parsed.url.absoluteString, forKey: self.savedOriginKey)
                self.showWorkspace()
            }
        }
        healthTask?.resume()
    }

    private func showWorkspace() {
        clearContent()
        let configuration = WKWebViewConfiguration(); configuration.websiteDataStore = .default()
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        webView = WKWebView(frame: .zero, configuration: configuration)
        webView.navigationDelegate = self; webView.uiDelegate = self
        webView.setAccessibilityLabel("AtlasIQ cloud workspace")
        let toolbar = NSStackView(views: [button("Back", #selector(goBack)), button("Reload", #selector(reloadPage)), button("Agent Office", #selector(openOffice)), button("Cloud server…", #selector(changeServer))])
        toolbar.spacing = 8; toolbar.edgeInsets = NSEdgeInsets(top: 9, left: 12, bottom: 9, right: 12)
        status = label("Server verified: \(origin!.url.host!) · Sign in through the workspace if prompted.", size: 12)
        toolbar.addArrangedSubview(status)
        let stack = NSStackView(views: [toolbar, webView]); stack.orientation = .vertical; stack.spacing = 0; stack.alignment = .width
        stack.translatesAutoresizingMaskIntoConstraints = false; content.addSubview(stack)
        NSLayoutConstraint.activate([stack.topAnchor.constraint(equalTo: content.topAnchor), stack.bottomAnchor.constraint(equalTo: content.bottomAnchor), stack.leadingAnchor.constraint(equalTo: content.leadingAnchor), stack.trailingAnchor.constraint(equalTo: content.trailingAnchor), webView.widthAnchor.constraint(equalTo: stack.widthAnchor)])
        // The root serves AtlasIQ's existing sign-in UI; /office/ requires its cookie.
        webView.load(URLRequest(url: origin!.url.appendingPathComponent("")))
    }
    @objc private func goBack() { if webView?.canGoBack == true { webView.goBack() } }
    @objc private func reloadPage() { webView?.reload() }
    @objc private func openOffice() { guard let origin = origin, webView != nil else { return }; webView.load(URLRequest(url: origin.url.appendingPathComponent("office/"))) }
    @objc private func changeServer() { checkingGeneration += 1; healthTask?.cancel(); showSetup() }
    @objc private func openBrowser() { if let url = webView?.url ?? origin?.url, url.scheme == "https" { NSWorkspace.shared.open(url) } }
    @objc private func openReleases() { NSWorkspace.shared.open(releasesURL) }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url, let origin = origin else { decisionHandler(.cancel); return }
        if action.shouldPerformDownload || url.scheme == "blob" {
            status.stringValue = "Use Open in Browser from the Workspace menu for exports and downloads."
            decisionHandler(.cancel); return
        }
        if origin.contains(url) { decisionHandler(.allow); return }
        if action.navigationType == .linkActivated && url.scheme?.lowercased() == "https" && url.user == nil && url.password == nil { NSWorkspace.shared.open(url) }
        decisionHandler(.cancel)
    }
    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard response.canShowMIMEType else { decisionHandler(.cancel); status.stringValue = "Download not opened in the app. Use Open in Browser for exports."; return }
        if response.isForMainFrame, let http = response.response as? HTTPURLResponse, http.statusCode >= 400 {
            status.stringValue = http.statusCode == 403 ? "Workspace sign-in required. Return to the server’s sign-in page." : "Server returned HTTP \(http.statusCode). Check the server before retrying."
            if http.statusCode == 403, response.response.url?.path.hasPrefix("/office") == true, let origin = origin {
                decisionHandler(.cancel); webView.load(URLRequest(url: origin.url)); return
            }
        }
        decisionHandler(.allow)
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { status.stringValue = "\(origin?.url.host ?? "Cloud server") · Page loaded. Agent and feed state is shown by the server." }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { showLoadError(error) }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { showLoadError(error) }
    private func showLoadError(_ error: Error) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        status.stringValue = "Cloud page unavailable. Check the connection or server; Reload or Change Cloud Server to retry."
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, url.scheme == "https", url.user == nil, url.password == nil {
            if origin?.contains(url) == true { webView.load(action.request) } else { NSWorkspace.shared.open(url) }
        }
        return nil
    }
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) { decisionHandler(.deny) }
}

final class HealthRedirectPolicy: NSObject, URLSessionDataDelegate {
    let origin: CloudOrigin
    private var buffer = Data()
    private var completion: ((Bool) -> Void)?
    private var session: URLSession?
    private let maximumBytes = 65536
    init(origin: CloudOrigin) { self.origin = origin }
    func start(request: URLRequest, completion: @escaping (Bool) -> Void) -> URLSessionDataTask {
        self.completion = completion
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 15
        configuration.timeoutIntervalForResource = 20
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
        self.session = session
        return session.dataTask(with: request)
    }
    private func finish(_ verified: Bool) {
        guard let callback = completion else { return }
        completion = nil
        session?.finishTasksAndInvalidate(); session = nil
        callback(verified)
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(request.url.flatMap { origin.contains($0) ? request : nil })
    }
    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse, completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              response.expectedContentLength <= Int64(maximumBytes),
              response.mimeType?.lowercased() == "application/json",
              response.url.map({ origin.contains($0) }) == true else {
            completionHandler(.cancel); finish(false); return
        }
        completionHandler(.allow)
    }
    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard completion != nil else { return }
        guard buffer.count + data.count <= maximumBytes else { dataTask.cancel(); finish(false); return }
        buffer.append(data)
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard error == nil,
              let object = (try? JSONSerialization.jsonObject(with: buffer)) as? [String: Any],
              object["status"] as? String == "ok", (object["service"] as? String)?.hasPrefix("AtlasIQ") == true else { finish(false); return }
        finish(true)
    }
}

let application = NSApplication.shared
let delegate = AtlasApp()
application.delegate = delegate
application.setActivationPolicy(.regular)
application.run()
