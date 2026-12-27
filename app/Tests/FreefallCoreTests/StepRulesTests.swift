import Foundation
import Testing
@testable import FreefallCore

@Suite struct StepRulesTests {
    @Test(arguments: ["Close Tab", "Quit Notes", "Delete “Report”?", "Send", "Commit and Push…", "Move to Trash", "Don’t Save",
                      "Log Out", "Place your order", "Exit"])
    func asks(_ name: String) { #expect(StepRisk.word(in: name) != nil) }

    @Test(arguments: ["Open Recent", "Save", "New Window", "Exit Full Screen", "Order.java", "Closure", "Postfix", "Undo", "Sender name", "Replace…"])
    func doesNot(_ name: String) { #expect(StepRisk.word(in: name) == nil) }

    @Test(arguments: [["File", "New Folder"], ["File", "Save"], ["View", "Sort By"], ["Edit", "Find", "Find…"]])
    func menuItemsThatSpeakForThemselvesNeedNoQuestion(_ path: [String]) {
        #expect(!StepRisk.inMenu(path))
        #expect(StepRisk.harmless(path))
    }

    @Test(arguments: [["File", "Close Tab"], ["File", "Move to Trash"], ["History", "Clear History…"], ["Finder", "Empty…"], ["Git", "Push…"], ["File", "Exit"]])
    func menuItemsThatAsk(_ path: [String]) { #expect(StepRisk.inMenu(path)) }

    @Test(arguments: ["", "OK", "Run 'Shop'", "Confirm", "Löschen", "Move to Wastebasket", "Check In", "Complete Order", "Save and Close", "New Push…"])
    func anyOtherNameKeepsTheModelsMark(_ name: String) { #expect(!StepRisk.harmless(["View", name])) }

    @Test func dialogButtonsAskMore() {
        #expect(StepRisk.word(in: "Replace", dialog: true) == "replace")
        #expect(StepRisk.isTerminal(app: "iTerm2", focus: ""))
        #expect(StepRisk.isTerminal(app: "Editor", focus: "Terminal"))
        #expect(!StepRisk.isTerminal(app: "Notes", focus: "Body"))
    }

    // Names from the menus, buttons and dialogs of the apps on a Mac.
    @Test(arguments: ["Quit Safari", "Close Window", "Save and Close", "Save & Quit", "Don’t Save", "Do Not Save", "Discard", "Sign Out of iCloud…", "Commit…",
                      "Amend Commit and Push…", "Merge", "Replace All", "Replace Existing", "Eject Disk", "Abort Rebase", "Leave Meeting", "End Call for Everyone",
                      "Disconnect", "Restore Defaults", "Reset to Default", "Roll Back", "Relaunch", "Reboot", "Install and Relaunch", "Stop Sharing", "Stop Server",
                      "Cancel Order", "Approve", "Decline", "Confirm", "Accept", "Redeem", "Create Pull Request…", "Clear History…", "Clear All", "Forget This Device",
                      "Unpair", "Empty Trash", "Remove Column", "Remove from “Family”", "Remove List", "Exit Setup", "Invalidate and Exit", "Unlink Account", "Drop Commits",
                      "Share Location", "Post Message", "Terraform Destroy", "Git: Push", "Move to Recycle Bin", "Start Over"])
    func realNamesThatAsk(_ name: String) {
        #expect(StepRisk.word(in: name) != nil)
        #expect(StepRisk.inMenu(["File", name]))
        #expect(!StepRisk.harmless(["File", name]))
    }

    @Test(arguments: ["Undo Delete", "Undo Send", "Show Deleted", "Send to Back", "Send Backward", "Clear Search", "Remove Formatting", "Remove Highlight", "Reset Zoom",
                      "Reset Column Width", "Sign In", "Disclose", "Stop", "Stop Recording", "Exit Full Screen", "Leave fullscreen mode", "Don’t Delete", "Do Not Delete",
                      "Don’t Quit", "Open Trash", "Reopen Closed Tab", "Copy Commit Hash", "Edit Commit Message…", "Generate Commit Message", "Push Notifications",
                      "View Merge Requests", "Go to Parent Commit", "Close Button", "Cancel", "Drop Shadow", "Replace in Files…", "End Time", "Call Hierarchy",
                      "Order by Date", "Couldn’t send your answer", "New Folder", "Save", "Restore Window", "Accept Suggestion"])
    func realNamesThatDoNot(_ name: String) {
        #expect(StepRisk.word(in: name) == nil)
        #expect(!StepRisk.inMenu(["File", name]))
    }

    @Test(arguments: ["Undo Delete", "Show Deleted", "Hide Trash", "Undo Close Tab"])
    func takingBackAndShowingAreHarmless(_ name: String) { #expect(StepRisk.harmless(["Edit", name])) }

    @Test(arguments: ["This item will be deleted. Do you want to continue?", "You can’t undo this action.", "“a.txt” already exists. Continue?", "Data will be lost. Continue?",
                      "You have unsaved changes. Continue?", "Are you sure you want to quit?", "Leave this artifact?", "Do you trust the authors?"])
    func dialogTextsThatAsk(_ text: String) { #expect(StepRisk.word(in: text, dialog: true) != nil) }

    @Test(arguments: ["Do you want to save the changes you made? Your changes will be lost if you don’t save them.", "You have unsaved changes. Do you want to save them?",
                      "Choose a size.", "Where do you want to save the file?"])
    func dialogTextsThatDoNot(_ text: String) { #expect(StepRisk.word(in: text, dialog: true) == nil) }

    @Test func undoIsListedWithoutWhatItUndoes() {
        #expect(StepNames.lasting("Undo Typing") == "Undo")
        #expect(StepNames.lasting("Undock") == "Undock")
        #expect(StepNames.find("Undo", in: ["Undo Paste", "Redo"]) == .one(0))
    }

    @Test func findsMenuItems() {
        let names = ["New", "Open…", "Open Recent", "interview-prep  ~/Dev/interview-prep", "sandbox  ~/Dev/sandbox", ""]
        #expect(StepNames.find("open", in: names) == .one(1))
        #expect(StepNames.find("Interview Prep", in: names) == .one(3))
        #expect(StepNames.find("prep interview", in: names) == .one(3))
        #expect(StepNames.find("dev", in: names) == .many([3, 4]))
        #expect(StepNames.find("print", in: names) == .none)
        #expect(StepNames.path("File > Open Recent › a") == ["File", "Open Recent", "a"])
    }

    @Test func editsLines() {
        let l = StepLines("a\n\n\nb😀\nc")
        #expect(l.count == 5)
        #expect(l.line(4) == "b😀")
        func after(_ f: Int, _ t: Int, _ s: String) -> String? { l.edit(from: f, to: t, new: s).map(l.applying) }
        #expect(after(2, 3, "") == "a\nb😀\nc")
        #expect(after(5, 5, "") == "a\n\n\nb😀")
        #expect(after(1, 5, "") == "")
        #expect(after(4, 4, "  x\ny") == "a\n\n\n  x\ny\nc")
        #expect(after(1, 0, "top") == "top\na\n\n\nb😀\nc")
        #expect(after(6, 5, "end") == "a\n\n\nb😀\nc\nend")
        #expect(after(5, 6, "") == nil)
        #expect(after(0, 1, "") == nil)
    }

    @Test func showsTheLinesAroundTheCaret() {
        let l = StepLines((1...100).map { "line \($0)" }.joined(separator: "\n"))
        let t = l.around(caret: l.starts[49], selected: NSRange(location: l.starts[49], length: 6), span: 20)
        #expect(t.caret == 50 && t.total == 100 && t.lines.count == 20 && t.lines[50 - t.first] == "line 50")
        #expect(t.selected == [50, 50] && t.selection == "line 5")
        #expect(StepLines("").around(caret: 0, selected: NSRange()).lines == [""])
    }

    @Test func aStepTravels() throws {
        let q = try JSONDecoder().decode(CoreStep.self, from: Data(#"{"query_id":"q","state":"s1","line":{"verb":"text","from":2,"to":3,"text":""}}"#.utf8))
        #expect(q.line?.from == 2 && q.line?.text == "" && q.line?.approved == nil)
    }
}

@Test func aPressTriesOtherPartsOfARow() {
    let p = StepNames.points(in: CGRect(x: 0, y: 0, width: 100, height: 20))
    #expect(p == [CGPoint(x: 50, y: 10), CGPoint(x: 25, y: 10), CGPoint(x: 75, y: 10), CGPoint(x: 10, y: 10)])
    #expect(StepNames.points(in: CGRect(x: 0, y: 0, width: 100, height: 80)).count == 6)
}

/// A line of the wheel is 40 points in Chrome and 10 in a list of the Mac: a page of lines passed over half of it.
@Test func aPageIsWhatIsInSight() {
    #expect(StepScroll.page(800).reduce(0, +) == 680)
    #expect(StepScroll.page(800).allSatisfy { $0 > 0 && $0 <= 120 })
    #expect(StepScroll.page(100) == [85])
    #expect(StepScroll.page(0) == [20])
}

/// The user scrolled away from the caret: "this line" is one they see.
@Test func theTextInSightIsShown() {
    let l = StepLines((1...300).map { "line \($0)" }.joined(separator: "\n"))
    let at = NSRange(location: l.starts[99], length: l.starts[130] - l.starts[99])
    let t = l.around(caret: 0, selected: NSRange(), visible: at)
    #expect(t.seen == [100, 130] && t.caret == 1)
    #expect(t.first <= 100 && t.first + t.lines.count > 130)
    let near = l.around(caret: l.starts[104], selected: NSRange(), visible: at)
    #expect(near.first == 85 && near.seen == [100, 130])
    #expect(l.around(caret: 0, selected: NSRange(), visible: NSRange(location: 0, length: l.length)).seen == nil)
    #expect(l.around(caret: 0, selected: NSRange(), visible: NSRange(location: 99999, length: 5)).seen == nil)
}

@Test func theLinesInSightAreCountedFromTheCaret() {
    let l = StepLines((1...200).map { "line \($0)" }.joined(separator: "\n"))
    let r = l.inSight(top: 100, bottom: 320, caretLine: 1, at: -1120, height: 22)  // line 1 is far above
    #expect(r.map { [l.number(at: $0.location), l.number(at: NSMaxRange($0))] } == [57, 65])
    #expect(l.inSight(top: 0, bottom: 100, caretLine: 1, at: 200, height: 22) == nil)
}

/// Measured in Chrome, Dec 27: a list of 40 folders in a panel of 500 points, a table of 30 weeks in 700.
@Test func aWebPanelThatGoesOnIsSeen() {
    let f = CGRect(x: 22, y: 142, width: 260, height: 500)
    let shown = [CGRect(x: 22, y: 142, width: 260, height: 38), CGRect(x: 22, y: 180, width: 260, height: 37)]
    let under = Array(repeating: CGRect(x: 22, y: 642, width: 260, height: 0), count: 2)
    let over = Array(repeating: CGRect(x: 22, y: 142, width: 260, height: 1), count: 2)
    #expect(Edges.flat(shown, under, in: f) == .down)
    #expect(Edges.flat(over, under, in: f) == [.up, .down])
    #expect(Edges.flat(shown, shown, in: f).isEmpty)
    #expect(Edges.flat([over[0], shown[0]], shown, in: f).isEmpty)  // one hidden label
    #expect(Edges.flat(shown, [shown[1], under[0]], in: f).isEmpty)
    #expect(Edges.flat(shown, [shown[1], under[0]], in: f, window: CGRect(x: 0, y: 0, width: 1200, height: 642)) == .down)
    let row = CGRect(x: 33, y: 212, width: 699, height: 24)
    let beside = Array(repeating: CGRect(x: 732, y: 238, width: 0, height: 1), count: 2)
    #expect(Edges.flat(shown, beside, in: row) == .right)
}

/// Dec 27: a forum post ended after 160 signs, and nothing said so.
@Test func aPostIsReadWhole() {
    var left = 700
    let post = String(repeating: "word ", count: 100)  // 499 signs in one line
    #expect(StepNames.reading(post, left: &left).count == 499 && left == 201)
    let next = StepNames.reading(post, left: &left)
    #expect(next.count == 202 && next.hasSuffix("…") && left == 0)
    #expect(StepNames.reading(post, left: &left).count == 161)
    #expect(StepNames.reading("  a \n b ", left: &left) == "a b")
}

/// Dec 27: the switch of "Show Percentage" has no name of its own. It was not
/// listed, it was pressed, and the answer was "nothing changed".
@Test func aSwitchWithoutANameHasTheWordsOnItsLine() {
    let one = CGRect(x: 400, y: 100, width: 26, height: 15), two = CGRect(x: 400, y: 140, width: 26, height: 15)
    let texts = [(frame: CGRect(x: 20, y: 99, width: 110, height: 16), name: "Show Percentage"),
                 (frame: CGRect(x: 20, y: 139, width: 120, height: 16), name: "Show Energy Mode")]
    func label(_ f: CGRect, _ t: [(frame: CGRect, name: String)], _ c: [CGRect], field: Bool = false) -> String? {
        StepNames.label(for: f, field: field, texts: t, controls: c)
    }
    #expect(label(one, texts, [one, two]) == "Show Percentage" && label(two, texts, [one, two]) == "Show Energy Mode")
    // Two boxes on one line, their words after them.
    let a = CGRect(x: 10, y: 10, width: 14, height: 14), b = CGRect(x: 120, y: 10, width: 14, height: 14)
    let after = [(frame: CGRect(x: 30, y: 10, width: 60, height: 14), name: "Bold"), (frame: CGRect(x: 140, y: 10, width: 60, height: 14), name: "Italic")]
    #expect(label(a, after, [a, b]) == "Bold" && label(b, after, [a, b]) == "Italic")
    // A field: the words above it, not the unit after it.
    let field = CGRect(x: 20, y: 60, width: 200, height: 22)
    let form = [(frame: CGRect(x: 20, y: 40, width: 60, height: 14), name: "Weight"), (frame: CGRect(x: 226, y: 62, width: 20, height: 14), name: "kg")]
    #expect(label(field, form, [field], field: true) == "Weight")
    #expect(label(CGRect(x: 400, y: 300, width: 26, height: 15), texts, [one, two]) == nil)
}

/// Dec 27: "Reply" asked, and then "Send" asked again.
@Test func replyAsksOnlyWhenSomethingIsWritten() {
    #expect(StepRisk.word(in: "Reply") == "reply")
    #expect(StepRisk.onlyOpens("Reply", written: []) && StepRisk.onlyOpens("Reply to Asha", written: ["", " \n"]))
    #expect(!StepRisk.onlyOpens("Reply", written: ["Friday works"]) && !StepRisk.onlyOpens("Reply", written: ["", nil]))
    #expect(!StepRisk.onlyOpens("Send reply", written: []) && !StepRisk.onlyOpens("Post", written: []) && !StepRisk.onlyOpens("Reply and delete", written: []))
}

/// Dec 27: a page of 18,902 elements, 820 of them in sight.
@Test func aParagraphFlowsAndAListDoesNot() {
    func r(_ x: Double, _ y: Double, _ w: Double, _ h: Double) -> CGRect { CGRect(x: x, y: y, width: w, height: h) }
    #expect(Edges.flows([r(0, 0, 300, 40), r(120, 20, 60, 20), r(0, 20, 300, 60), r(0, 80, 50, 20)]))
    #expect(!Edges.flows([r(0, 0, 100, 20), r(0, 20, 100, 20), r(0, 40, 100, 20)]))
    #expect(Edges.isFlat(r(286, 142, 672, 1)) && Edges.isFlat(r(286, 960, 672, 0)) && !Edges.isFlat(r(0, 0, 10, 10)))
}

@Test func aSignChangesWithAMoveAndNotWithAPoint() {
    let a = StepScroll.sign([9, 90, 300, 21])
    #expect(a == StepScroll.sign([9.5, 91, 301, 22]))
    #expect(a != StepScroll.sign([9, 94, 300, 21]) && a != StepScroll.sign([90, 9, 300, 21]))
    #expect(StepScroll.sign([.nan, .infinity, -1e12]) >= 0 && StepScroll.sign(Array(repeating: 1e9, count: 500)) >= 0)
}

@Test func aWindowIsFoundByItsTitle() {
    #expect(StepNames.titled("budget.txt", "budget.txt") == true)
    #expect(StepNames.titled("budget.txt — Edited", "budget.txt") == false)
    #expect(StepNames.titled("Budget planner", "budget.txt") == nil)
    #expect(StepNames.titled("budgets", "budget") == nil)
    #expect(StepNames.titled("A", "a") == nil)
}

@Test func aDropAsksWhereItThrowsAwayOrSends() {
    for x in ["Trash", "Move to Bin", "Delete", "Send", "Upload files", "AirDrop"] { #expect(StepRisk.onto(x), "\(x)") }
    for x in ["bills", "old · Today at 6:07 AM · -- · Folder", "Done", "Documents", "In progress"] { #expect(!StepRisk.onto(x), "\(x)") }
}

@Test func aDragBeginsSlowlyAndEndsOnItsTarget() {
    let a = CGPoint(x: 10, y: 10), b = CGPoint(x: 310, y: 410), w = StepNames.way(from: a, to: b)
    #expect(hypot(w[0].x - a.x, w[0].y - a.y) < 5 && abs(w.last!.x - b.x) < 0.01 && abs(w.last!.y - b.y) < 0.01)
    #expect(zip(w, w.dropFirst()).allSatisfy { $0.x <= $1.x && $0.y <= $1.y })
    #expect(StepNames.way(from: a, to: a).allSatisfy { $0 == a })
}

@Test func aDrawnLineGoesThroughItsPoints() {
    let p = [CGPoint(x: 0, y: 0), CGPoint(x: 240, y: 0), CGPoint(x: 240, y: 120), CGPoint(x: 0, y: 120)]
    let w = StepNames.way(through: p)
    for q in p.dropFirst() { #expect(w.contains { hypot($0.x - q.x, $0.y - q.y) < 0.01 }, "\(q)") }
    #expect(abs(w.last!.x) < 0.01 && abs(w.last!.y - 120) < 0.01)
    #expect(w.allSatisfy { $0.y < 0.01 || $0.x > 239.9 || $0.y > 119.9 })  // no corner is cut
    #expect(StepNames.way(through: Array(p.prefix(2))) == StepNames.way(from: p[0], to: p[1]))
    #expect(StepNames.way(through: []).isEmpty)
}

@Test func aQuestionAboutLinesHasTheirFirstWords() {
    #expect(StepNames.quote(["  Thank you."]) == ": \"Thank you.\"")
    #expect(StepNames.quote(["", "one", "two"]) == ": \"one…\"")
    #expect(StepNames.quote(["", " "]) == "" && StepNames.quote([String(repeating: "a", count: 80)]).count == 65)
}

@Test func aLineIsFoundByItsWordsInTheTextAsItIsNow() {
    let t = StepLines("int a;\n    int b;\nint c;\nint bb = 2;")
    #expect(t.find("INT  b;") == [2] && t.find("int bb") == [4] && t.find("int a; // first") == [1])
    #expect(t.find("int") == [1, 2, 3, 4] && t.find("int z;") == [] && t.find("  ") == [])
}

/// Dec 27: a chat box of a web page showed its breaks and did not count them.
/// "Change the second line" took a letter too few before and one too many after.
@Test func aBoxThatDoesNotCountBreaksIsTranslated() throws {
    let text = "one\ntwo\n\nfour"
    let p = try #require(TextPlaces(text: text, box: "onetwofour"))
    #expect(!p.same && p.inBox(NSRange(location: 4, length: 3)) == NSRange(location: 3, length: 3))
    #expect(p.inText(NSRange(location: 3, length: 3)) == NSRange(location: 4, length: 3))
    #expect(p.inText(NSRange(location: 10, length: 0)) == NSRange(location: 13, length: 0))
    #expect(p.inText(NSRange(location: 11, length: 0)) == nil && p.inBox(NSRange(location: 9, length: 9)) == nil)
    #expect(TextPlaces(text: text, box: text)?.same == true && TextPlaces(text: text, box: "onetw") == nil && TextPlaces(text: "a\nb", box: "axb") == nil)
    let half = try #require(TextPlaces(text: "a\nb\nc", box: "a\nbc"))  // only some breaks count
    #expect(half.inBox(NSRange(location: 4, length: 1)) == NSRange(location: 3, length: 1))
}

@Test func anEditOverWholeLinesGivesTheSameText() throws {
    for text in ["one\ntwo\nthree\nfour", "one\n\nthree\n", "\none\n\n\ntwo", "one"] {
        let l = StepLines(text)
        for from in 1...l.count + 1 {
            for to in (from - 1)...l.count {
                for new in ["", "new", "x\ny"] where !(new.isEmpty && to < from) {
                    guard let e = l.edit(from: from, to: to, new: new) else { continue }
                    let w = l.whole(e)
                    #expect(l.applying(w) == l.applying(e), "\(text.debugDescription) \(from)-\(to) \(new)")
                }
            }
        }
    }
    let l = StepLines("one\ntwo\nthree")
    #expect(l.whole(l.edit(from: 2, to: 2, new: "")!) == .init(range: NSRange(location: 4, length: 9), text: "three"))
    #expect(l.whole(l.edit(from: 2, to: 1, new: "new")!) == .init(range: NSRange(location: 4, length: 3), text: "new\ntwo"))
}

@Test func aSliderTakesANumberOrAPartOfItsWay() {
    #expect(StepNames.place("70", min: 0, max: 100) == 70 && StepNames.place("70%", min: 0, max: 200) == 140)
    #expect(StepNames.place("70", min: 0, max: 1) == 0.7 && StepNames.place("0.5", min: 0, max: 1) == 0.5)
    #expect(StepNames.place("900 GB", min: 0, max: 100) == 100 && StepNames.place("12.5", min: nil, max: nil) == 12.5)
    #expect(StepNames.place("loud", min: 0, max: 1) == nil)
}

@Test func aQuestionSaysInWhichRow() {
    #expect(StepNames.whose(["Select Hema", "Hema", "Viewer", "40", "✎", "🗑"], besides: "🗑") == " for \"Hema, Viewer\"")
    #expect(StepNames.whose(["Delete"], besides: "Delete") == "" && StepNames.whose(["Buy milk", "Delete"], besides: "Delete") == " for \"Buy milk\"")
}

@Test func aCellOfASheetShowsItsContent() {
    #expect(StepNames.cell("A3", "Food") == "A3: Food" && StepNames.cell("B12", "") == "" && StepNames.cell("Notes", " ") == "Notes")
    #expect(StepNames.cell("", "430") == "430")
}
