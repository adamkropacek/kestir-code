import AppKit
import Carbon.HIToolbox
import WebKit
import UniformTypeIdentifiers

@main @MainActor
final class KestirLocal: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private let title = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "KESTIR CODE"
    private let server = Process()
    private let commands = Pipe()
    private let events = Pipe()
    private var window: NSWindow!
    private let fullScreen = FullScreenSession()
    private var browser: WKWebView!
    private let forwardedEscapes = NSHashTable<NSEvent>(options: [.weakMemory, .objectPointerPersonality])
    private var origin: URL?
    private var quitting = false
    private var applyingUpdate = false
    private var update = UpdateFlow()
    private var updateAlert: NSAlert?
    private var updateAttempt: UUID?
    private var previewRequest: UUID?
    private var installedVersion: String {
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?"
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "?"
        return "\(version) (\(build))"
    }

    private static let updateWorld = WKContentWorld.world(name: "KestirUpdate")
    private static let updateConfirmation = (
        message: "Updating requires restarting the app.",
        detail: "The app will restart as soon as the update is ready. Running tasks will be interrupted. Review their progress before continuing. Unsent queued text messages may start after the restart.",
        confirm: "Update and Restart",
        cancel: "Cancel")

    // The page only renders the native state. It cannot start or advance an update.
    private func publishUpdateState() {
        guard let origin, browser.url == origin, server.isRunning else { return }
        browser.callAsyncJavaScript("window.kestir?.updateState?.(state)", arguments: ["state": update.state.rawValue],
                                    in: nil, in: .page, completionHandler: nil)
    }

    private func receiveUpdate(_ line: UpdateFlow.Line) {
        switch line {
        case .status(let status):
            if update.receive(status) { dismissUpdateConfirmation() }
            if !update.requested { updateAttempt = nil }
            if status == .failed && applyingUpdate {
                applyingUpdate = false
                quitting = false
                NSApp.reply(toApplicationShouldTerminate: false)
            }
        case .ready:
            if update.ready() { saveAndRestart() }
        }
        publishUpdateState()
    }

    // Accessible from the native application menu even without a sidebar badge.
    @objc private func checkUpdate() {
        guard !quitting, !update.requested, previewRequest == nil,
              window.attachedSheet == nil, NSApp.modalWindow == nil else { return }
        let request = UUID()
        previewRequest = request
        do { try commands.fileHandleForWriting.write(contentsOf: Data("check-update\n".utf8)) }
        catch { presentPreview(.unavailable); return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak self] in
            if self?.previewRequest == request { self?.presentPreview(.unavailable) }
        }
    }

    private func presentPreview(_ preview: UpdateFlow.Preview) {
        guard previewRequest != nil else { return }
        previewRequest = nil
        guard !quitting, !update.requested, window.attachedSheet == nil, NSApp.modalWindow == nil else { return }
        let detail: String
        switch preview {
        case .local(let digest, let version, let build):
            confirmUpdate(digest, target: "\(version) (\(build))")
            return
        case .git(let sha):
            confirmUpdate("git " + sha, target: "Git \(sha.prefix(8))")
            return
        case .portable: detail = "This installation is not linked to an update source. Install a newer release manually."
        case .current: detail = "No verified update is pending. Linked installations check the public repository every 15 minutes."
        case .older: detail = "The source is older than this installation."
        case .unavailable: detail = "Cannot verify the update source. Check your connection and try again."
        }
        let alert = NSAlert()
        alert.messageText = title + " " + installedVersion
        alert.informativeText = detail
        alert.addButton(withTitle: "OK")
        alert.beginSheetModal(for: window, completionHandler: nil)
    }

    private func confirmUpdate(_ digest: String, target: String) {
        receiveUpdate(.status(.available))
        guard !quitting, server.isRunning, window.attachedSheet == nil, NSApp.modalWindow == nil,
              let token = update.beginConfirmation() else { return }
        // Surface unsaved attachments before asking for consent.
        browser.callAsyncJavaScript("return await window.kestir?.readyForUpdate?.(true)",
                                    arguments: [:], in: nil, in: .page) { [weak self] result in
            guard let self, self.update.isConfirming(token) else { return }
            guard case .success(let ready) = result, ready as? Bool == true,
                  !self.quitting, self.server.isRunning, self.origin != nil, self.browser.url == self.origin,
                  self.window.attachedSheet == nil, NSApp.modalWindow == nil else {
                self.update.cancelConfirmation()
                return
            }
            self.showUpdateConfirmation(token, digest: digest, target: target)
        }
    }

    private func showUpdateConfirmation(_ token: UUID, digest: String, target: String) {
        let text = Self.updateConfirmation
        let alert = NSAlert()
        alert.messageText = text.message
        alert.informativeText = "Installed \(installedVersion)\nAvailable \(target)\n\n" + text.detail
        // Cancel is the safe default and answers Escape. Return confirms nothing.
        alert.addButton(withTitle: text.cancel).keyEquivalent = "\u{1b}"
        let restart = alert.addButton(withTitle: text.confirm)
        restart.keyEquivalent = ""
        restart.hasDestructiveAction = true
        updateAlert = alert
        alert.beginSheetModal(for: window) { [weak self] answer in
            guard let self else { return }
            if self.updateAlert === alert { self.updateAlert = nil }
            let accepted = answer == .alertSecondButtonReturn && !self.quitting && self.server.isRunning
                && self.origin != nil && self.browser.url == self.origin
            guard self.update.finishConfirmation(token, accepted: accepted) else { return }
            do { try self.commands.fileHandleForWriting.write(contentsOf: Data("prepare-update \(digest)\n".utf8)) }
            catch { self.update.receive(.failed) }
            self.publishUpdateState()
        }
    }

    private func dismissUpdateConfirmation() {
        previewRequest = nil
        update.cancelConfirmation()
        guard let alert = updateAlert else { return }
        updateAlert = nil
        if alert.window.sheetParent != nil { window.endSheet(alert.window, returnCode: .cancel) }
    }

    private func saveAndRestart() {
        updateAttempt = nil
        guard !quitting, server.isRunning, update.prepared else { return }
        let attempt = UUID()
        updateAttempt = attempt
        browser.callAsyncJavaScript("return await window.kestir?.readyForUpdate?.()",
                                    arguments: [:], in: nil, in: .page) { [weak self] result in
            guard let self, self.updateAttempt == attempt, self.update.requested,
                  !self.quitting, self.server.isRunning else { return }
            self.updateAttempt = nil
            // Restart only with drafts saved, no sheet or picker and no live dictation.
            if case .success(let ready) = result, ready as? Bool == true, self.origin != nil,
               self.browser.url == self.origin, self.window.attachedSheet == nil, NSApp.modalWindow == nil,
               !self.choosing, !self.opening, !self.dictation.isActive {
                self.applyingUpdate = true
                NSApp.terminate(self)
                // Consent covers only this terminate request, never a later ordinary quit.
                if !self.quitting {
                    self.applyingUpdate = false
                    self.retryUpdate()
                }
            } else {
                self.retryUpdate()
            }
        }
    }

    private func retryUpdate() {
        guard update.prepared, !quitting, server.isRunning else {
            updateAttempt = nil
            return
        }
        let attempt = UUID()
        updateAttempt = attempt
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) { [weak self] in
            guard let self, self.updateAttempt == attempt else { return }
            self.saveAndRestart()
        }
    }

    private var choosing = false
    private var opening = false
    private var viewing: String?
    private var awaitingFlush: UUID?
    private lazy var dictation = Dictation(mayRecord: { [weak self] in
        guard let self, let origin = self.origin else { return false }
        return self.browser.url == origin && self.server.isRunning && !self.quitting
            && self.window.isKeyWindow && self.window.attachedSheet == nil
    }, report: { [weak self] payload in
        guard let self, let origin = self.origin, self.browser.url == origin,
              self.server.isRunning, !self.quitting else { return }
        self.browser.callAsyncJavaScript("window.kestirDictation?.(payload)",
                                         arguments: ["payload": payload], in: nil, in: .page,
                                         completionHandler: nil)
    })

    static func main() {
        signal(SIGPIPE, SIG_IGN)
        let app = NSApplication.shared
        let delegate = KestirLocal()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        makeMenu()
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.addUserScript(Self.clicks)
        config.userContentController.addUserScript(Self.microphoneClicks)
        config.userContentController.addUserScript(Self.linkClicks)
        config.userContentController.addUserScript(Self.updateClicks)
        config.userContentController.add(self, contentWorld: Self.updateWorld, name: "appUpdate")
        config.userContentController.add(self, name: "openLink")
        config.userContentController.add(self, name: "revealLink")
        config.userContentController.add(self, name: "fileAction")
        config.userContentController.add(self, name: "dictate")
        config.userContentController.add(self, name: "chooseFolder")
        config.userContentController.add(self, name: "openDocument")
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.preferences.isElementFullscreenEnabled = true
        let screen = NSScreen.main?.visibleFrame.size ?? NSSize(width: 1280, height: 860)
        let size = NSSize(width: min(1280, screen.width), height: min(820, screen.height - 40))
        let frame = NSRect(origin: .zero, size: size)
        browser = WKWebView(frame: frame, configuration: config)
        browser.navigationDelegate = self
        browser.uiDelegate = self
        window = NSWindow(contentRect: frame, styleMask: [.titled, .closable, .resizable, .miniaturizable],
                          backing: .buffered, defer: false)
        fullScreen.configure(window)
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String
        window.title = title + (version.map { " " + $0 } ?? "") + (build.map { " (" + $0 + ")" } ?? "")
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.contentMinSize = NSSize(width: 460, height: 520)
        window.contentView = browser
        installEscapeHandler()
        window.center()
        window.setFrameAutosaveName("KestirLocal")
        window.makeKeyAndOrderFront(nil)
        if #available(macOS 14, *) { NSApp.activate() } else { NSApp.activate(ignoringOtherApps: true) }
        launch()
    }

    private func installEscapeHandler() {
        // Consume Escape before NSWindow can treat it as cancelOperation or leave full screen.
        NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            guard let self, event.keyCode == kVK_Escape || event.charactersIgnoringModifiers == "\u{1b}"
            else { return event }
            // WebKit sends unhandled key downs back through NSApplication.
            if self.forwardedEscapes.contains(event) { return nil }
            // WebKit moves the view into its own window for element fullscreen.
            guard let target = event.window ?? NSApp.keyWindow,
                  target === self.window || (target === self.browser.window && self.browser.fullscreenState != .notInFullscreen),
                  self.window.attachedSheet == nil, NSApp.modalWindow == nil else { return event }
            guard !event.isARepeat, let origin = self.origin, self.browser.url == origin,
                  self.server.isRunning, !self.quitting else { return nil }
            if !self.dictation.isActive, self.window.firstResponder === self.browser,
               self.browser.inputContext?.client.hasMarkedText() == true {
                // Only an actual marked-text composition has priority over the visible layer.
                self.forwardedEscapes.add(event)
                self.browser.keyDown(with: event)
            } else {
                // The main frame owns the panels even if focus is in a sandboxed preview.
                self.browser.callAsyncJavaScript("return window.kestir?.escape?.()", arguments: [:],
                                                 in: nil, in: .page, completionHandler: nil)
            }
            return nil
        }
    }

    private func makeMenu() {
        let bar = NSMenu()
        func menu(_ name: String) -> NSMenu {
            let item = bar.addItem(withTitle: name, action: nil, keyEquivalent: "")
            let sub = NSMenu(title: name)
            item.submenu = sub
            return sub
        }
        let app = menu(title)
        app.addItem(withTitle: "Update Status…", action: #selector(checkUpdate), keyEquivalent: "").target = self
        app.addItem(withTitle: "About \(title)", action: #selector(NSApp.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Hide \(title)", action: #selector(NSApp.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Quit \(title)", action: #selector(NSApp.terminate(_:)), keyEquivalent: "q")
        let edit = menu("Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        fullScreen.install(in: menu("View"))
        let windows = menu("Window")
        windows.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windows.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.windowsMenu = windows
        NSApp.mainMenu = bar
    }

    // AppKit runs a modal event loop while a quit decision is pending. A regular
    // main-queue callback can be starved there, including the final exit notification.
    private nonisolated static func deliver(_ action: @MainActor @Sendable @escaping () -> Void) {
        RunLoop.main.perform(inModes: [.default, .modalPanel]) { MainActor.assumeIsolated(action) }
    }

    private func launch() {
        let home = FileManager.default.homeDirectoryForCurrentUser
        guard let runtime = Bundle.main.url(forResource: "python", withExtension: "sh"),
              let script = Bundle.main.url(forResource: "serve", withExtension: "py") else {
            fail("App resources are missing. Rebuild and reinstall KESTIR CODE.")
            return
        }
        server.executableURL = URL(fileURLWithPath: "/bin/bash")
        server.arguments = [runtime.path, script.path]
        server.currentDirectoryURL = home
        server.environment = ["HOME": home.path, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"]
        server.standardInput = commands
        server.standardOutput = events
        server.standardError = FileHandle.nullDevice
        server.terminationHandler = { [weak self] child in
            Self.deliver { [weak self] in self?.serverExited(child.terminationStatus) }
        }
        do { try server.run() } catch {
            fail("Could not start the local chat service.")
            return
        }
        Task.detached { [weak self, reader = events.fileHandleForReading] in
            do {
                for try await line in reader.bytes.lines {
                    Self.deliver { [weak self] in self?.receive(line) }
                }
            } catch {
                Self.deliver { [weak self] in
                    guard let self, self.server.isRunning, !self.quitting else { return }
                    self.fail("Lost the connection to the local chat service.")
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 15) { [weak self] in
            guard let self, self.origin == nil, !self.quitting, self.server.isRunning else { return }
            self.fail("The local chat service did not start in time.")
        }
    }

    private func receive(_ line: String) {
        if line.hasPrefix("update preview ") {
            presentPreview(.parse(String(line.dropFirst("update preview ".count))))
            return
        }
        if let parsed = UpdateFlow.parse(line) {
            receiveUpdate(parsed)
            return
        }
        if line.hasPrefix("view "), let target = viewing {
            viewing = nil
            let bytes = Data(line.dropFirst("view ".count).utf8)
            let item = try? JSONSerialization.jsonObject(with: bytes) as? [String: String]
            guard origin != nil, browser.url == origin, !quitting else { return }
            if let item, item["reveal"] == "1" {
                if !openChecked(item) { showView(nil, target) }
                return
            }
            if let item, item["native"] == "1" {
                if !openChecked(item) { showView(item, target) }
                return
            }
            // Only the answer to this clicked link can open a page, and only the file checked here.
            if let item, item["page"] == "1",
               openChecked(item.filter { ["root", "path", "dev", "inode"].contains($0.key) }, types: ["html", "htm"],
                           open: { self.openPage($0, in: self.pageBrowsers, item: item, target: target) }) {
                return
            }
            showView(item, target)
            return
        }
        if opening && line.hasPrefix("document ") {
            let bytes = Data(line.dropFirst("document ".count).utf8)
            let result = try? JSONSerialization.jsonObject(with: bytes) as? [String: String]
            finishOpening(openChecked(result))
            return
        }
        if choosing && line.hasPrefix("workspace ") {
            let bytes = Data(line.dropFirst("workspace ".count).utf8)
            let result = try? JSONSerialization.jsonObject(with: bytes) as? [String: String]
            finishChoosing(result)
            return
        }
        if line == "busy", quitting {
            let alert = NSAlert()
            let pending = update.requested
            alert.messageText = pending ? "Interrupt tasks and cancel the update?" : "Stop work and quit?"
            alert.informativeText = pending
                ? "Quitting cancels installation and interrupts running tasks. Continue updating to restart with the new version."
                : "Some messages are running or queued. Quitting will interrupt them."
            alert.addButton(withTitle: pending ? "Continue Update" : "Keep Working")
            alert.addButton(withTitle: pending ? "Stop and Quit" : "Stop and Quit").hasDestructiveAction = true
            if alert.runModal() == .alertFirstButtonReturn {
                quitting = false
                applyingUpdate = false
                NSApp.reply(toApplicationShouldTerminate: false)
                // A requested update resumes once quitting is cancelled.
                retryUpdate()
            } else {
                try? commands.fileHandleForWriting.close()
            }
            return
        }
        let fields = line.split(separator: " ")
        guard origin == nil, fields.count == 3, fields[0] == "ready",
              let port = UInt16(fields[1]), port > 0, server.isRunning,
              fields[2].count == 64, fields[2].allSatisfy({ $0.isHexDigit && $0.isASCII }),
              let url = URL(string: "http://127.0.0.1:\(port)/") else { return }
        let header = "kestir=\(fields[2])"
        let attributes = ["Set-Cookie": "\(header); Path=/; HttpOnly; SameSite=Strict"]
        guard let cookie = HTTPCookie.cookies(withResponseHeaderFields: attributes, for: url).first,
              cookie.isHTTPOnly else {
            fail("Unable to initialize the private chat session.")
            return
        }
        origin = url
        browser.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) { [weak self] in
            guard let self, self.server.isRunning, !self.quitting else { return }
            var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
            request.setValue(header, forHTTPHeaderField: "Cookie")
            self.browser.load(request)
        }
    }

    private func localBlob(_ url: URL?) -> Bool {
        guard let origin, let url, browser.url == origin, server.isRunning else { return false }
        return url.scheme == "blob" && url.absoluteString.hasPrefix("blob:" + origin.absoluteString)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard server.isRunning, let origin, action.request.httpMethod == "GET",
              let frame = action.targetFrame, let url = action.request.url else {
            decisionHandler(.cancel)
            return
        }
        if frame.isMainFrame {
            decisionHandler(action.sourceFrame.isMainFrame && url == origin ? .allow : .cancel)
        } else if localBlob(url) {
            // A file preview gets a sandbox with no permissions, including no scripts.
            webView.callAsyncJavaScript("""
                const locked = () => Array.from(document.querySelectorAll('iframe[sandbox]')).some(
                  frame => frame.sandbox.length === 0 && frame.src === src
                );
                if (!locked()) return false;
                const response = await fetch(src);
                const type = (response.headers.get('Content-Type') || '').split(';')[0].trim().toLowerCase();
                response.body?.cancel();
                return locked() && (type === 'text/html' || type === 'application/pdf');
                """, arguments: ["src": url.absoluteString], in: nil, in: .defaultClient) { result in
                let allowed = (try? result.get()) as? Bool == true
                decisionHandler(allowed ? .allow : .cancel)
            }
        } else {
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if !response.isForMainFrame {
            let allow = localBlob(response.response.url)
                && ["text/html", "application/pdf"].contains(response.response.mimeType ?? "")
            decisionHandler(allow ? .allow : .cancel)
            return
        }
        let allow = server.isRunning && response.response.url == origin
            && (response.response as? HTTPURLResponse)?.statusCode == 200 && response.response.mimeType == "text/html"
        decisionHandler(allow ? .allow : .cancel)
        if !allow && !quitting && server.isRunning { fail("Could not load the private chat session.") }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if server.isRunning && !quitting && (error as NSError).code != NSURLErrorCancelled {
            fail("Could not connect to the local chat service.")
        }
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        dictation.reset()
        // A confirmation belongs to the document that was clicked.
        dismissUpdateConfirmation()
    }

    // Replays the current state after every main page load, including reloads.
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === browser else { return }
        publishUpdateState()
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        dictation.reset()
        dismissUpdateConfirmation()
        if server.isRunning && !quitting { webView.reload() }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard trustedFrame(frame), window.attachedSheet == nil else {
            completionHandler(nil)
            return
        }
        let picker = NSOpenPanel()
        picker.allowedContentTypes = parameters.allowsMultipleSelection ? [.png, .jpeg, .webP, .heic, .heif] : [.json]
        picker.canChooseDirectories = false
        picker.allowsMultipleSelection = parameters.allowsMultipleSelection
        picker.beginSheetModal(for: window) { answer in completionHandler(answer == .OK ? picker.urls : nil) }
    }

    private func trustedFrame(_ frame: WKFrameInfo) -> Bool {
        guard let origin, frame.isMainFrame, browser.url == origin, frame.request.url == origin,
              server.isRunning, !quitting else { return false }
        let source = frame.securityOrigin
        return source.protocol == origin.scheme && source.host == origin.host && source.port == origin.port
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        guard trustedFrame(frame), window.attachedSheet == nil else { completionHandler(false); return }
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = String(message.prefix(1500))
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Confirm")
        alert.beginSheetModal(for: window) { answer in completionHandler(answer == .alertSecondButtonReturn) }
    }

    // Isolated-world state is not writable by the page. A real click authorizes
    // only the document named by the clicked control, for a single request.
    private static let clicks = WKUserScript(source: """
        (() => {
          let pending;
          addEventListener('click', event => {
            pending = null;
            const item = event.target?.closest?.('[data-workspace-id][data-path]');
            if (!item || !event.isTrusted || event.button !== 0) return;
            pending = { id: item.dataset.workspaceId, path: item.dataset.path, at: performance.now() };
          }, true);
          globalThis.consumeDocumentClick = (id, path) => {
            const click = pending;
            pending = null;
            return !!click && click.id === id && click.path === path && performance.now() - click.at < 1500;
          };
        })();
        """, injectionTime: .atDocumentStart, forMainFrameOnly: true, in: .defaultClient)

    // Reply text is untrusted. A link opens only after a real click on that exact target.
    private static let linkClicks = WKUserScript(source: """
        (() => {
          let click = null;
          addEventListener('click', event => {
            click = null;
            const item = event.target?.closest?.('a[data-open],button[data-reveal],button[data-file-action]');
            if (!item || !event.isTrusted || event.button !== 0) return;
            click = {target:item.dataset.reveal || item.dataset.open, reveal:!!item.dataset.reveal,
                     action:item.dataset.fileAction || '', folder:item.closest('[data-folder]')?.dataset.folder,
                     at:performance.now()};
          }, true);
          globalThis.consumeLinkClick = (target, reveal, action = '', folder) => {
            const last = click;
            click = null;
            return !!last && last.target === target && last.reveal === reveal && last.action === action &&
              (folder === undefined || !last.folder || last.folder === folder) && performance.now() - last.at < 1500;
          };
        })();
        """, injectionTime: .atDocumentStart, forMainFrameOnly: true, in: .defaultClient)

    private static let microphoneClicks = WKUserScript(source: """
        (() => {
          let click = null;
          addEventListener('click', event => {
            click = null;
            const button = event.target?.closest?.('button#dictate');
            if (event.isTrusted && event.button === 0 && button && !button.disabled &&
                button.type === 'button' && button === document.getElementById('dictate')) {
              click = performance.now();
            }
          }, true);
          globalThis.consumeDictationClick = () => {
            const at = click;
            click = null;
            return at !== null && performance.now() - at < 1500;
          };
        })();
        """, injectionTime: .atDocumentStart, forMainFrameOnly: true, in: .defaultClient)

    // A separate content world: the page can neither replace this listener nor reach its
    // handler, and synthetic or programmatic clicks are not trusted events.
    private static let updateClicks = WKUserScript(source: """
        (() => {
          const handler = window.webkit?.messageHandlers?.appUpdate;
          if (!handler || window !== window.top) return;
          addEventListener('click', event => {
            const button = document.getElementById('app-update');
            if (!event.isTrusted || event.button !== 0 || !button || button.tagName !== 'BUTTON' ||
                button.type !== 'button' || button.hidden || button.disabled || !(event.target instanceof Node) ||
                !button.contains(event.target)) return;
            handler.postMessage({});
          }, true);
        })();
        """, injectionTime: .atDocumentStart, forMainFrameOnly: true, in: updateWorld)

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.webView === browser, trustedFrame(message.frameInfo),
              window.isKeyWindow, window.attachedSheet == nil, !choosing, !opening else { return }
        if message.name == "appUpdate" {
            guard message.world.name == Self.updateWorld.name, message.frameInfo.isMainFrame,
                  (message.body as? [String: Any])?.isEmpty == true else { return }
            checkUpdate()
            return
        }
        if message.name == "dictate" {
            guard (message.body as? [String: Any])?.isEmpty == true else { return }
            browser.callAsyncJavaScript("return globalThis.consumeDictationClick()",
                                        arguments: [:], in: nil, in: .defaultClient) { [weak self] result in
                guard let self, case .success(let granted) = result, granted as? Bool == true,
                      self.trustedFrame(message.frameInfo), self.window.isKeyWindow,
                      self.window.attachedSheet == nil else { return }
                self.dictation.toggle()
            }
            return
        }
        if message.name == "openLink" || message.name == "revealLink" || message.name == "fileAction" {
            let reveal = message.name == "revealLink"
            let explicit = message.name == "fileAction"
            guard let body = message.body as? [String: String], body.count == (explicit ? 3 : 2), let id = body["workspace_id"],
                  let target = body["target"], !target.isEmpty, target.utf8.count <= 4096 else { return }
            let action = body["action"] ?? ""
            guard explicit ? ["preview", "native"].contains(action) : action.isEmpty else { return }
            browser.callAsyncJavaScript("return globalThis.consumeLinkClick(target, reveal, action, folder)",
                                        arguments: ["target": target, "reveal": reveal, "action": action, "folder": id],
                                        in: nil, in: .defaultClient) { [weak self] result in
                guard let self, case .success(let granted) = result, granted as? Bool == true,
                      self.trustedFrame(message.frameInfo), self.window.isKeyWindow else { return }
                if target.lowercased().hasPrefix("http://") || target.lowercased().hasPrefix("https://") {
                    if reveal || explicit || !self.openWeb(target) { NSSound.beep() }
                } else if self.viewing == nil {
                    self.viewing = target
                    var command = ["view": target, "workspace_id": id]
                    if reveal { command["action"] = "reveal" }
                    if explicit { command["action"] = action }
                    do { try self.send(command) } catch { self.viewing = nil; self.showView(nil, target) }
                }
            }
            return
        }
        if message.name == "openDocument" {
            guard let body = message.body as? [String: String],
                  body.count == 2 || (body.count == 3 && body["action"] == "reveal"),
                  let id = body["workspace_id"], !id.isEmpty, id.utf8.count <= 100,
                  let path = body["path"], !path.isEmpty, path.utf8.count <= 4096 else { return }
            opening = true
            browser.callAsyncJavaScript("return globalThis.consumeDocumentClick(workspace_id, path)",
                                        arguments: body, in: nil, in: .defaultClient) { [weak self] result in
                guard let self else { return }
                guard case .success(let granted) = result, granted as? Bool == true,
                      self.trustedFrame(message.frameInfo), self.window.isKeyWindow else {
                    self.finishOpening(false)
                    return
                }
                do { try self.send(body) } catch { self.finishOpening(false) }
            }
            return
        }
        guard message.name == "chooseFolder", (message.body as? [String: Any])?.isEmpty == true else { return }
        choosing = true
        let picker = NSOpenPanel()
        picker.canChooseFiles = false
        picker.canChooseDirectories = true
        picker.allowsMultipleSelection = false
        picker.prompt = "Choose Folder"
        picker.beginSheetModal(for: window) { [weak self] answer in
            guard let self else { return }
            guard answer == .OK, let url = picker.url, url.isFileURL, self.server.isRunning, !self.quitting else {
                self.finishChoosing(nil)
                return
            }
            do {
                let path = url.resolvingSymlinksInPath().standardizedFileURL.path
                try self.send(["folder": path])
            } catch { self.finishChoosing(nil) }
        }
    }

    private func send(_ body: [String: String]) throws {
        var command = try JSONSerialization.data(withJSONObject: body)
        command.append(10)
        try commands.fileHandleForWriting.write(contentsOf: command)
    }

    private func showView(_ item: [String: String]?, _ target: String) {
        guard origin != nil, browser.url == origin, !quitting else { return }
        let shown = item?.filter { !["page", "dev", "inode"].contains($0.key) }
        browser.callAsyncJavaScript("window.kestirView?.(item, target)",
                                    arguments: ["item": shown.map { $0 as Any } ?? NSNull(), "target": target],
                                    in: nil, in: .page, completionHandler: nil)
    }

    // The sandboxed preview drops a page's styles, images and scripts. Chrome first, then the default browser.
    private var pageBrowsers: [URL] {
        let workspace = NSWorkspace.shared
        let apps = [workspace.urlForApplication(withBundleIdentifier: "com.google.Chrome"),
                    URL(string: "https://localhost/").flatMap { workspace.urlForApplication(toOpen: $0) }].compactMap { $0 }
        return apps.first == apps.last ? Array(apps.prefix(1)) : apps
    }

    // Build the URL only after checking the actual file. A section never changes its path.
    static func pageURL(_ file: URL, fragment: String?) -> URL? {
        guard let fragment, !fragment.isEmpty else { return file }
        guard file.isFileURL, var parts = URLComponents(url: file, resolvingAgainstBaseURL: false) else { return nil }
        parts.fragment = fragment
        guard let url = parts.url, url.isFileURL, url.path == file.path else { return nil }
        return url
    }

    // Launch Services delivers file URLs as paths, dropping #sections.
    // Only the browser follows this local, script-free handoff. No server
    // and no copy of the user's document, even for an interactive report.
    static func browserFile(_ url: URL) throws -> URL {
        guard url.fragment != nil else { return url }
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent("kestir-link-" + UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        let link = folder.appendingPathComponent("section.html")
        let href = url.absoluteString.replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "\"", with: "&quot;").replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
        let html = """
            <!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">
            <meta http-equiv="refresh" content="0;url=\(href)"><a href="\(href)">Open section</a>
            """
        DispatchQueue.main.asyncAfter(deadline: .now() + 120) {
            _ = unlink(link.path)
            _ = rmdir(folder.path)
        }
        try Data(html.utf8).write(to: link, options: .withoutOverwriting)
        return link
    }

    // If no browser takes the page, the clicked link falls back to the usual read-only preview.
    private func openPage(_ page: URL, in browsers: [URL], item: [String: String], target: String) -> Bool {
        guard let app = browsers.first, let url = Self.pageURL(page, fragment: item["fragment"]),
              let destination = try? Self.browserFile(url) else {
            showView(item, target)
            return true
        }
        let configuration = NSWorkspace.OpenConfiguration()
        if destination != page { configuration.addsToRecentItems = false }
        NSWorkspace.shared.open([destination], withApplicationAt: app, configuration: configuration) { _, error in
            guard error != nil else { return }
            Self.deliver { [weak self] in
                _ = self?.openPage(page, in: Array(browsers.dropFirst()), item: item, target: target)
            }
        }
        return true
    }

    private func openChecked(_ result: [String: String]?, types: [String]? = nil,
                             open: (URL) -> Bool = { NSWorkspace.shared.open($0) }) -> Bool {
        guard let result, let root = result["root"], root.hasPrefix("/"),
              let path = result["path"], !path.hasPrefix("/"), !path.contains(":"), !path.contains("\\"),
              server.isRunning, !quitting, window.isKeyWindow, browser.url == origin else { return false }
        let reveal = result["reveal"] == "1"
        var url = URL(fileURLWithPath: root, isDirectory: true)
        for part in reveal && path == "." ? [] : path.components(separatedBy: "/") {
            guard !part.isEmpty, !part.hasPrefix(".") else { return false }
            url.appendPathComponent(part)
            guard let meta = try? url.resourceValues(forKeys: [.isSymbolicLinkKey, .isHiddenKey, .isAliasFileKey]),
                  meta.isSymbolicLink == false, meta.isHidden == false, meta.isAliasFile == false else { return false }
        }
        if reveal {
            var folder: ObjCBool = false
            guard url.resolvingSymlinksInPath().path == url.path,
                  FileManager.default.fileExists(atPath: url.path, isDirectory: &folder) else { return false }
            // A package such as an app is a folder too. Select it instead of launching it.
            if folder.boolValue, !NSWorkspace.shared.isFilePackage(atPath: url.path) { return NSWorkspace.shared.open(url) }
            NSWorkspace.shared.activateFileViewerSelecting([url])
            return true
        }
        let types = types ?? ["csv", "doc", "docx", "gif", "heic", "html", "ics", "jpeg", "jpg", "json", "key", "log", "m4a",
                     "m4v", "md", "mov", "mp3", "mp4", "numbers", "odp", "ods", "odt", "pages", "pdf", "png", "ppt",
                     "pptx", "rtf", "sql", "tsv", "txt", "wav", "webp", "xls", "xlsx", "xml", "yaml", "yml"]
        guard types.contains(url.pathExtension.lowercased()), url.resolvingSymlinksInPath().path == url.path,
              let info = try? FileManager.default.attributesOfItem(atPath: url.path),
              info[.type] as? FileAttributeType == .typeRegular,
              let mode = info[.posixPermissions] as? NSNumber, mode.intValue & 0o111 == 0,
              (info[.systemNumber] as? NSNumber)?.stringValue == result["dev"],
              (info[.systemFileNumber] as? NSNumber)?.stringValue == result["inode"] else { return false }
        return open(url)
    }

    private func openWeb(_ target: String) -> Bool {
        guard let parts = URLComponents(string: target), ["https", "http"].contains(parts.scheme?.lowercased()),
              parts.host?.isEmpty == false, parts.user == nil, parts.password == nil, let url = parts.url else { return false }
        return NSWorkspace.shared.open(url)
    }

    private func finishOpening(_ success: Bool) {
        opening = false
        guard !quitting, server.isRunning, browser.url == origin else { return }
        browser.callAsyncJavaScript("window.kestirDocumentOpened?.(ok)",
                                    arguments: ["ok": success], in: nil, in: .page, completionHandler: nil)
    }

    private func finishChoosing(_ workspace: [String: String]?) {
        choosing = false
        guard server.isRunning, origin != nil, browser.url == origin, !quitting else { return }
        let result: Any = workspace.map { $0 as Any } ?? NSNull()
        browser.callAsyncJavaScript("window.kestirFolderChosen?.(workspace)",
                                    arguments: ["workspace": result], in: nil, in: .page, completionHandler: nil)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        dictation.reset(notify: true)
        // Closing the window keeps the queue, paired phone and maintenance alive.
        browser.callAsyncJavaScript("await window.kestir?.flushDrafts?.()", arguments: [:], in: nil, in: .page, completionHandler: nil)
        fullScreen.willHide()
        sender.orderOut(nil)
        return false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        guard !quitting else { return false }
        window.makeKeyAndOrderFront(nil)
        return true
    }

    // Activation can precede ordering the window front or follow it. Waiting one
    // run-loop turn lets AppKit finish both before creating a full-screen Space.
    private func restoreFullScreenIfNeeded() {
        DispatchQueue.main.async { [weak self] in
            guard let self, !self.quitting, let window = self.window else { return }
            self.fullScreen.restore(on: window, active: NSApp.isActive)
        }
    }

    func applicationDidBecomeActive(_ notification: Notification) { restoreFullScreenIfNeeded() }
    func windowDidBecomeKey(_ notification: Notification) { restoreFullScreenIfNeeded() }
    func windowWillEnterFullScreen(_ notification: Notification) { fullScreen.willTransition() }
    func windowWillExitFullScreen(_ notification: Notification) { fullScreen.willTransition() }
    func windowDidEnterFullScreen(_ notification: Notification) {
        fullScreen.didTransition(to: true, quitting: quitting)
    }
    func windowDidExitFullScreen(_ notification: Notification) {
        fullScreen.didTransition(to: false, quitting: quitting)
        restoreFullScreenIfNeeded()
    }
    func windowDidFailToEnterFullScreen(_ window: NSWindow) {
        fullScreen.didTransition(to: window.styleMask.contains(.fullScreen), quitting: quitting)
    }
    func windowDidFailToExitFullScreen(_ window: NSWindow) {
        fullScreen.didTransition(to: window.styleMask.contains(.fullScreen), quitting: quitting)
    }

    func windowDidResignKey(_ notification: Notification) {
        // AppKit briefly transfers focus to an attached picker or confirmation sheet.
        DispatchQueue.main.async { [weak self] in
            guard let self, !self.window.isKeyWindow, self.window.attachedSheet == nil,
                  self.browser.fullscreenState == .notInFullscreen else { return }
            self.dictation.finishIfRecording()
        }
    }

    func applicationWillResignActive(_ notification: Notification) {
        // Leaving the app must still stop the microphone, even with a sheet open.
        dictation.finishIfRecording()
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        dictation.reset(notify: true)
        // Quitting is never consent: an open confirmation is cancelled, not accepted.
        dismissUpdateConfirmation()
        guard server.isRunning else { return .terminateNow }
        if !quitting {
            quitting = true
            let request = UUID()
            awaitingFlush = request
            if origin != nil && browser.url == origin {
                browser.callAsyncJavaScript("await window.kestir?.flushDrafts?.()", arguments: [:],
                                            in: nil, in: .page) { [weak self] _ in self?.requestStop(request) }
                DispatchQueue.global().asyncAfter(deadline: .now() + 2) { [weak self] in
                    Self.deliver { [weak self] in self?.requestStop(request) }
                }
            } else {
                requestStop(request)
            }
        }
        return .terminateLater
    }

    private func requestStop(_ request: UUID) {
        guard awaitingFlush == request, quitting, server.isRunning else { return }
        awaitingFlush = nil
        // restart-after-update only for the terminate started by saveAndRestart after an explicit confirmation.
        let apply = applyingUpdate && update.prepared
        do { try commands.fileHandleForWriting.write(contentsOf: Data((apply ? "restart-after-update\n" : "quit\n").utf8)) }
        catch { try? commands.fileHandleForWriting.close() }
    }

    private func serverExited(_ code: Int32) {
        dictation.reset()
        dismissUpdateConfirmation()
        update = UpdateFlow()
        updateAttempt = nil
        origin = nil
        browser.stopLoading()
        window.orderOut(nil)
        if quitting {
            NSApp.reply(toApplicationShouldTerminate: true)
        } else {
            if code == 69 {
                fail("Reinstall the Mac download with Python included. For a source build, install Python 3.11 or later, then reopen KESTIR CODE.")
                return
            }
            fail(code == 73 ? "The local chat database is already in use." : "The local chat service stopped unexpectedly.")
        }
    }

    private func fail(_ message: String) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "Quit")
        alert.runModal()
        NSApp.terminate(self)
    }
}
