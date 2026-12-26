import ApplicationServices
import FreefallCore
import Testing
@testable import FreefallClient

@Suite struct CoreStepperRulesTests {
    @Test func returnOnAWayOutStillAsksWhenTheDefaultButtonConfirmsADelete() {
        let r = CoreStepper.returnRisk(app: "Editor", focused: "Cancel", standard: "OK", dialog: "Delete this item?")
        #expect(r.risk && r.text.contains("Delete this item?"))
        #expect(CoreStepper.returnRisk(app: "Editor", focused: "Cancel", standard: "Delete", dialog: "Are you sure?").risk)
        #expect(CoreStepper.returnRisk(app: "Editor", focused: "Cancel", standard: "", dialog: "").risk)
        #expect(!CoreStepper.returnRisk(app: "Editor", focused: "Cancel", standard: "No", dialog: "Delete this item?").risk)
        #expect(!CoreStepper.returnRisk(app: "Editor", focused: "Help", standard: "OK", dialog: "Choose a size").risk)
    }

    @Test func aPressThatTimedOutIsNotSentAgain() {
        #expect(AXNode.wasSent(.success) && AXNode.wasSent(.cannotComplete))
        #expect(!AXNode.wasSent(.actionUnsupported) && !AXNode.wasSent(.invalidUIElement))
    }

    @Test func theCaretColumnShows() {
        #expect(StepLines("one\ntwo").around(caret: 6, selected: NSRange(location: 6, length: 0)).column == 3)
    }
}
