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

@Suite struct CoreSettlementTests {
    typealias Glance = CoreStepper.Glance
    typealias Settlement = CoreStepper.Settlement

    @Test(arguments: [0.2, 0.35, 0.7, 2.5])
    func nothingSeenKeepsTheFullWait(first: Double) {
        let before = Glance()
        var wait = Settlement(before, first: first)
        for time in [0.0, 0.05, 0.10, first - 0.001] {
            #expect(wait.ready(before, elapsed: time) == false)
        }
        #expect(wait.ready(before, elapsed: first) == true)
    }

    @Test func lateDialogAndAnimationNeedTwoQuietIntervals() {
        var wait = Settlement(Glance(), first: 0.7)
        var now = Glance()
        #expect(wait.ready(now, elapsed: 0.65) == false)
        now.layer = "sheet"
        #expect(wait.ready(now, elapsed: 0.71) == false)
        #expect(wait.ready(now, elapsed: 0.76) == false)
        now.layer = "sheet expanded"
        #expect(wait.ready(now, elapsed: 0.81) == false)
        #expect(wait.ready(now, elapsed: 0.86) == false)
        #expect(wait.ready(now, elapsed: 0.91) == true)
    }

    @Test func aLabelToggleOrRowCanBeTheOnlyChange() {
        let old = Glance.Sample(name: "Total", value: 0, position: .zero)
        let before = Glance(content: [1: old])
        for sample in [Glance.Sample(name: "Result", value: 0, position: .zero),
                       Glance.Sample(name: "Total", value: 1, position: .zero),
                       Glance.Sample(name: "Total", value: 0, position: CGPoint(x: 0, y: 40))] {
            var wait = Settlement(before, first: 0.7)
            let now = Glance(content: [1: sample])
            #expect(wait.ready(now, elapsed: 0) == false)
            #expect(wait.ready(now, elapsed: 0.05) == false)
            #expect(wait.ready(now, elapsed: 0.10) == true)
        }
    }

    @Test func lostReadAndRevertedHighlightAreNotProof() {
        let before = Glance(content: [1: .init(name: "Switch", value: 0)])
        var wait = Settlement(before, first: 0.7)
        let highlight = Glance(content: [1: .init(name: "Switch", value: 1)])
        #expect(wait.ready(highlight, elapsed: 0) == false)
        for time in [0.05, 0.10, 0.15] { #expect(wait.ready(before, elapsed: time) == false) }
        let missing = Glance(content: [1: .init(name: "Switch")])
        #expect(!missing.changed(from: before))
        #expect(!before.changed(from: missing))
        #expect(!Glance().changed(from: before))
        #expect(!before.changed(from: Glance()))
        #expect(wait.ready(before, elapsed: 0.7) == true)
    }

    @Test func continuousMotionHasABound() {
        var wait = Settlement(Glance(), first: 0.7)
        #expect(wait.ready(Glance(windows: 1), elapsed: 3.19) == false)
        #expect(wait.ready(Glance(windows: 2), elapsed: 3.21) == true)
    }

    @Test func aClockOrPlayingSliderDoesNotMakeItLonger() {
        func at(_ v: Int) -> Glance { Glance(content: [1: .init(name: "Time", value: v)]) }
        var wait = Settlement(at(0), first: 0.7)
        for i in 1...13 { #expect(wait.ready(at(i), elapsed: Double(i) * 0.05) == false) }
        #expect(wait.ready(at(14), elapsed: 0.70) == false)
        #expect(wait.ready(at(15), elapsed: 0.75) == true)
    }

    @Test func aTitleCountsOnlyInTheAppInFront() {
        let r = CGRect(x: 0, y: 0, width: 500, height: 400)
        func h(_ mine: String, _ behind: String, _ f: CGRect? = nil) -> Int {
            CoreStepper.hash([(1, mine, r), (2, behind, f ?? r)], front: 1)
        }
        #expect(h("a", "make 1") == h("a", "make 2"))
        #expect(h("a", "x") != h("b", "x"))
        #expect(h("a", "x") != h("a", "x", r.offsetBy(dx: 9, dy: 0)))
        #expect(CoreStepper.hash([(1, "a", r)], front: 1) != h("a", "x"))
    }

    @Test func neverProbeTextInputOrUnidentifiedNodes() {
        for role in AXNode.textRoles.union(["", "AXSecureTextField", "AXButton"]) {
            #expect(!CoreStepper.watches(role))
        }
        for role in ["AXStaticText", "AXCheckBox", "AXRow"] { #expect(CoreStepper.watches(role)) }
    }

    @Test func excerptsClipByCharacterAndKeepUTF16Selections() {
        let long = String(repeating: "😀", count: 241)
        let lines = StepLines("a😀\na😀b\n\n\n" + long)
        let text = lines.around(caret: 3, selected: NSRange(location: 1, length: 2))
        #expect(text.lines == ["a😀", "a😀b", "", "", String(long.prefix(240)) + "…"])
        #expect(lines.cut(1...5, caret: 1) == 5)
        #expect(lines.cut(1...5, caret: 3) == nil)
        #expect(text.column == 4)
        #expect(text.selection == "😀")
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

    @Test func onlySearchFieldsTakeReturnWithoutAQuestion() {
        for name in ["Search", "Address and search bar", "Search or enter address", "Find in page"] { #expect(CoreStepper.isSearch(name: name)) }
        for name in ["", "Message", "Search or send a message", "Email address", "Reply", "Shipping address", "Chat with ChatGPT", "Search and delete"] {
            #expect(!CoreStepper.isSearch(name: name))
        }
    }
}

@Test func aYesIsForOneFolderEvenWhenTheQuestionShowsOnlyTheName() {
    #expect(CoreStepper.folders(in: "shop \u{2013} /work/A/Foo.java") != CoreStepper.folders(in: "shop \u{2013} /work/B/Foo.java"))
    #expect(CoreStepper.folders(in: "TCP/IP notes").isEmpty)
}
