import Foundation

@main
struct UpdateFlowTests {
    static func main() {
        let digest = String(repeating: "a", count: 64)
        precondition(UpdateFlow.Preview.parse("local \(digest) 1.0.73 83") == .local(digest, "1.0.73", 83))
        precondition(UpdateFlow.Preview.parse("git \(digest)") == .git(digest))
        precondition(UpdateFlow.Preview.parse("current") == .current)
        precondition(UpdateFlow.Preview.parse("older") == .older)
        for bad in ["local bad 1.0 5", "local \(digest) x 9", "git abc", "local \(digest) 1.0 0"] {
            precondition(UpdateFlow.Preview.parse(bad) == .unavailable)
        }
        var flow = UpdateFlow()
        precondition(flow.beginConfirmation() == nil)
        precondition(!flow.ready() && !flow.requested)
        for stale in [UpdateFlow.State.failed, .hidden] {
            flow.receive(.available)
            let token = flow.beginConfirmation()!
            precondition(flow.beginConfirmation() == nil)
            precondition(flow.receive(stale))
            precondition(!flow.finishConfirmation(token, accepted: true))
            precondition(!flow.ready())
        }
        flow.receive(.available)
        let cancel = flow.beginConfirmation()!
        precondition(!flow.finishConfirmation(cancel, accepted: false))
        precondition(!flow.finishConfirmation(cancel, accepted: true))
        precondition(!flow.requested && !flow.prepared)
        let dismissed = flow.beginConfirmation()!
        precondition(flow.isConfirming(dismissed))
        flow.cancelConfirmation()
        precondition(!flow.isConfirming(dismissed))
        precondition(!flow.finishConfirmation(dismissed, accepted: true))
        let first = flow.beginConfirmation()!
        precondition(flow.finishConfirmation(first, accepted: true))
        flow.receive(.failed)
        precondition(!flow.ready() && !flow.prepared)
        let retry = flow.beginConfirmation()!
        precondition(flow.finishConfirmation(retry, accepted: true))
        precondition(!flow.finishConfirmation(retry, accepted: true))
        precondition(!flow.prepared)
        precondition(flow.ready() && flow.prepared && flow.state == .saving)
        precondition(!flow.ready() && flow.prepared)
        precondition(UpdateFlow.parse("update waiting") == nil)
        precondition(UpdateFlow.parse("update busy") == nil)
        flow.receive(.hidden)
        precondition(!flow.prepared && !flow.ready())
        precondition(UpdateFlow.parse("update ready") == .ready)
        precondition(UpdateFlow.parse("update ready!") == nil)
    }
}
