import Foundation

/// A web view click may request a native sheet. Only its live confirmation can
/// start a build, and the private service must report readiness before restart.
struct UpdateFlow {
    enum State: String { case hidden, available, preparing, saving, failed }
    enum Line: Equatable { case status(State), ready }

    enum Preview: Equatable {
        case local(String, String, Int), git(String), current, portable, older, unavailable

        static func parse(_ line: String) -> Preview {
            let parts = line.split(separator: " ").map(String.init)
            if parts == ["current"] { return .current }
            if parts == ["portable"] { return .portable }
            if parts == ["older"] { return .older }
            guard parts.count >= 2, parts[1].allSatisfy({ $0.isASCII && $0.isHexDigit && !$0.isUppercase }) else { return .unavailable }
            if parts.count == 2, parts[0] == "git", [40, 64].contains(parts[1].count) { return .git(parts[1]) }
            guard parts.count == 4, parts[0] == "local", parts[1].count == 64,
                  parts[2].range(of: #"^[0-9]+(\.[0-9]+){0,2}$"#, options: .regularExpression) != nil,
                  let build = Int(parts[3]), build > 0 else { return .unavailable }
            return .local(parts[1], parts[2], build)
        }
    }

    private(set) var state = State.hidden
    private(set) var prepared = false
    private var confirmation: UUID?
    var requested: Bool { state == .preparing || state == .saving }

    static func parse(_ line: String) -> Line? {
        switch line {
        case "update available": return .status(.available)
        case "update hidden": return .status(.hidden)
        case "update failed": return .status(.failed)
        case "update ready": return .ready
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

    func isConfirming(_ token: UUID) -> Bool { confirmation == token }

    mutating func cancelConfirmation() { confirmation = nil }

    /// Return true if a stale sheet must be dismissed.
    @discardableResult mutating func receive(_ status: State) -> Bool {
        guard status != state else { return false }
        prepared = false
        let stale = confirmation != nil
        confirmation = nil
        state = status
        return stale
    }

    mutating func ready() -> Bool {
        guard state == .preparing else { return false }
        prepared = true
        state = .saving
        return true
    }
}
