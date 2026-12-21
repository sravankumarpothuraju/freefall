import Testing
@testable import FreefallCore

struct TaskReplyTests {
    private func reply(_ notes: [String]?, title: String = "Open Notes.") -> String {
        TaskReply.text(for: TaskUpdated(taskID: "1", state: "done", title: title, notes: notes, origin: "user"))
    }

    @Test func aFinishedTaskIsReportedInPlainWords() {
        #expect(reply([#"instant: open "Notes" (ok)"#]) == "Opened Notes")
        #expect(reply([#"instant: open "https://www.google.com/search?q=C%2B%2B+jobs+near+me" (ok)"#]) == "Searched Google for C++ jobs near me")
        #expect(reply([#"instant: open "https://example.com/a" (ok)"#]) == "Opened example.com")
        #expect(reply([#"instant: open "https://claude.ai/new?q=hi" (ok)"#]) == "Opened Claude with your question")
        #expect(reply(["Best pizza results are showing."]) == "Best pizza results are showing.")
    }

    @Test func bookkeepingNotesAreNeverShown() {
        let done = "Finished: Open Notes."
        #expect(reply(["verified complete by step_done (p=0.96) without another planner turn"]) == done)
        #expect(reply(["instant: scroll 10 10 0 360 (ok)"]) == done)
        #expect(reply([#"instant: open "Notes" (dry-run)"#]) == done)
        #expect(reply(nil) == done)
    }
}
