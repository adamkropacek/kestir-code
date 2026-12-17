import AppKit

/// AppKit saves window geometry separately. Only a completed transition
/// records a full-screen preference, never a zoom or a screen-sized frame.
@MainActor
final class FullScreenSession {
    private static let key = "KestirLocal.restoreFullScreen"
    private let defaults: UserDefaults
    private var restorePending: Bool
    private var transitioning = false

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        restorePending = defaults.bool(forKey: Self.key)
    }

    func configure(_ window: NSWindow) {
        // A primary window in its own Space. Keep the system's normal Split View policy.
        window.collectionBehavior = [.primary, .fullScreenPrimary]
    }

    func install(in view: NSMenu) {
        let item = view.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)),
                                keyEquivalent: "f")
        item.keyEquivalentModifierMask = [.control, .command]
    }

    func willHide() {
        // orderOut may dismantle the Space. That is not an explicit exit.
        restorePending = defaults.bool(forKey: Self.key)
    }

    func willTransition() { transitioning = true }

    func didTransition(to fullScreen: Bool, quitting: Bool) {
        transitioning = false
        guard !quitting, fullScreen || !restorePending else { return }
        restorePending = false
        defaults.set(fullScreen, forKey: Self.key)
    }

    func restore(on window: NSWindow, active: Bool) {
        guard restorePending, !transitioning, active, window.isVisible, window.isKeyWindow,
              window.attachedSheet == nil else { return }
        restorePending = false
        if !window.styleMask.contains(.fullScreen) {
            window.toggleFullScreen(nil)
        }
    }
}
