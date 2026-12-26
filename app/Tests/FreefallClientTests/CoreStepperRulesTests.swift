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
        #expect(CoreStepper.returnRisk(app: "Editor", focused: "No", standard: "No", dialog: "Save changes?").risk)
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

@Suite struct LongLineTests {
    private let long = String(repeating: "word ", count: 100) + "END"

    @Test func aLongLineIsWholeNearTheCaretAndCutFarAway() {
        let lines = StepLines("a\nb\nc\nd\n\(long)\nf")
        let far = lines.around(caret: 0, selected: NSRange(location: 0, length: 0))
        #expect(far.lines[4].hasSuffix("…") && far.lines[4].count == 241)
        #expect(lines.cut(5...5, caret: far.caret) == 5)
        let near = lines.around(caret: lines.starts[4], selected: NSRange(location: lines.starts[4], length: 0))
        #expect(near.lines[4] == long)
        #expect(lines.cut(4...6, caret: near.caret) == nil)
    }

    @Test func aVeryLongLineIsCutEvenAtTheCaret() {
        let lines = StepLines(String(repeating: "x", count: 5000))
        #expect(lines.cut(1...1, caret: 1) == 1)
        #expect(lines.cut(1...3, caret: 1) == 1)
    }
}

@Suite struct TypedTextTests {
    @Test func theAppsOwnQuotesAndIndentsAreStillTheText() {
        #expect(CoreStepper.holds("I don’t know — yet…", "i don't know -- yet..."))
        #expect(CoreStepper.holds("{\n        a\n    }", "{ a }"))
        #expect(!CoreStepper.holds("something else", "hello"))
        #expect(CoreStepper.holds("", "\n"))
    }
}
