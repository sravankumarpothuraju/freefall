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
