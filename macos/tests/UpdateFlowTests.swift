import Foundation

@main
struct UpdateFlowTests {
    static func main() {
        var flow = UpdateFlow()
        precondition(flow.beginConfirmation() == nil)
        flow.receive(.waiting)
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
        flow.cancelConfirmation()
        precondition(!flow.finishConfirmation(dismissed, accepted: true))
        let first = flow.beginConfirmation()!
        precondition(flow.finishConfirmation(first, accepted: true))
        flow.receive(.failed)
        precondition(!flow.ready() && !flow.prepared)
        let retry = flow.beginConfirmation()!
        precondition(flow.finishConfirmation(retry, accepted: true))
        precondition(!flow.finishConfirmation(retry, accepted: true))
        flow.receive(.waiting)
        precondition(!flow.prepared && !flow.busy())
        precondition(flow.ready() && flow.prepared && flow.state == .saving)
        precondition(flow.busy() && flow.state == .waiting)
        precondition(flow.ready() && flow.prepared)
        flow.receive(.hidden)
        precondition(!flow.prepared && !flow.ready())
        precondition(UpdateFlow.parse("update ready") == .ready)
        precondition(UpdateFlow.parse("update ready!") == nil)
    }
}
