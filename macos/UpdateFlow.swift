import Foundation

/// A web view click may request a native sheet. Only its live confirmation can
/// start a build, and the private service must report readiness before restart.
struct UpdateFlow {
    enum State: String { case hidden, available, preparing, waiting, saving, failed }
    enum Line: Equatable { case status(State), ready, busy }

    private(set) var state = State.hidden
    private(set) var prepared = false
    private var confirmation: UUID?
    var requested: Bool { state == .preparing || state == .waiting || state == .saving }

    static func parse(_ line: String) -> Line? {
        switch line {
        case "update available": return .status(.available)
        case "update hidden": return .status(.hidden)
        case "update failed": return .status(.failed)
        case "update waiting": return .status(.waiting)
        case "update ready": return .ready
        case "update busy": return .busy
        default: return nil
        }
    }

    mutating func beginConfirmation() -> UUID? {
        guard confirmation == nil, state == .available || state == .failed else { return nil }
        let token = UUID()
        confirmation = token
        return token
    }

    mutating func finishConfirmation(_ token: UUID, accepted: Bool) -> Bool {
        guard confirmation == token else { return false }
        confirmation = nil
        guard accepted else { return false }
        state = .preparing
        return true
    }

    mutating func cancelConfirmation() { confirmation = nil }

    /// Return true if a stale sheet must be dismissed.
    @discardableResult mutating func receive(_ status: State) -> Bool {
        guard status != state else { return false }
        if status == .waiting {
            guard requested else { return false }
        } else {
            prepared = false
        }
        let stale = confirmation != nil
        confirmation = nil
        state = status
        return stale
    }

    mutating func ready() -> Bool {
        guard requested else { return false }
        prepared = true
        state = .saving
        return true
    }

    mutating func busy() -> Bool {
        guard prepared else { return false }
        state = .waiting
        return true
    }
}
