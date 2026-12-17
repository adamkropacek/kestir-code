import AppKit

// Never show a window, activate the test process or use the user's Spaces.
@MainActor private final class TestWindow: NSWindow {
    var ordered = false
    var key = false
    var requests = 0
    var inFullScreen = false
    override var isVisible: Bool { ordered }
    override var isKeyWindow: Bool { key }
    override var styleMask: NSWindow.StyleMask {
        get { inFullScreen ? super.styleMask.union(.fullScreen) : super.styleMask }
        set { super.styleMask = newValue }
    }
    override func toggleFullScreen(_ sender: Any?) { requests += 1 }
}

@main @MainActor private struct Checks {
    static func main() {
        let suite = "local.kestir.tests." + UUID().uuidString
        let store = UserDefaults(suiteName: suite)!
        defer { store.removePersistentDomain(forName: suite) }
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let window = TestWindow(contentRect: NSRect(x: 0, y: 0, width: 800, height: 600),
                                styleMask: [.titled, .closable, .resizable, .miniaturizable],
                                backing: .buffered, defer: true)
        let first = FullScreenSession(defaults: store)
        first.configure(window)
        precondition(window.collectionBehavior.contains(.fullScreenPrimary))
        precondition(window.collectionBehavior.isDisjoint(with: [.moveToActiveSpace, .canJoinAllSpaces,
                                                                .fullScreenAuxiliary, .fullScreenNone]))
        let view = NSMenu(title: "View")
        first.install(in: view)
        let item = view.items.first!
        precondition(item.action == #selector(NSWindow.toggleFullScreen(_:)))
        precondition(item.keyEquivalent == "f" && item.keyEquivalentModifierMask == [.control, .command])
        window.ordered = true
        window.key = true
        first.restore(on: window, active: true)
        precondition(window.requests == 0)
        first.willTransition()
        first.didTransition(to: true, quitting: false)
        first.willHide()
        first.willTransition()
        first.restore(on: window, active: true)
        precondition(window.requests == 0)
        first.didTransition(to: false, quitting: false)
        first.restore(on: window, active: false)
        window.ordered = false
        first.restore(on: window, active: true)
        window.ordered = true
        window.key = false
        first.restore(on: window, active: true)
        precondition(window.requests == 0)
        window.key = true
        first.restore(on: window, active: true)
        first.restore(on: window, active: true)
        precondition(window.requests == 1)
        first.didTransition(to: true, quitting: false)
        first.didTransition(to: false, quitting: true)
        // Restoring an existing full-screen window must not toggle it out.
        window.inFullScreen = true
        let reopened = FullScreenSession(defaults: store)
        reopened.restore(on: window, active: true)
        precondition(window.requests == 1)
        window.inFullScreen = false
        let restarted = FullScreenSession(defaults: store)
        restarted.restore(on: window, active: true)
        precondition(window.requests == 2)
        restarted.didTransition(to: true, quitting: false)
        restarted.willTransition()
        restarted.didTransition(to: false, quitting: false)
        FullScreenSession(defaults: store).restore(on: window, active: true)
        precondition(window.requests == 2)
        // A failed entry leaves no automatic retry on the next activation.
        restarted.didTransition(to: true, quitting: false)
        let failure = FullScreenSession(defaults: store)
        failure.restore(on: window, active: true)
        failure.willTransition()
        failure.didTransition(to: false, quitting: false)
        failure.restore(on: window, active: true)
        FullScreenSession(defaults: store).restore(on: window, active: true)
        precondition(window.requests == 3)
        print("Full-screen menu, primary Space policy, reopen, restart, manual exit and failure states passed.")
    }
}
