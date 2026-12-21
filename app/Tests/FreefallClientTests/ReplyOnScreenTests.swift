import Foundation
import Testing
@testable import FreefallClient
import FreefallCore

/// What the companion writes next to the pointer around a task: the request,
/// then how it ended.
@MainActor
struct ReplyOnScreenTests {
    private func session() -> (ClientSession, BuddyModel) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        let overlay = OverlayController()  // never shown
        return (ClientSession(config: cfg, overlay: overlay), overlay.model)
    }

    private func task(_ s: ClientSession, _ state: String, id: String = "1", note: String? = nil, origin: String = "user") {
        var data: [String: JSONValue] = ["task_id": .string(id), "state": .string(state), "title": "Open Notes.", "origin": .string(origin)]
        if let note { data["notes"] = .array([.string(note)]) }
        s.handle(Envelope(type: EventType.taskUpdated, ts: 1, data: .object(data)))
    }

    private func event(_ s: ClientSession, _ type: String, _ data: [String: JSONValue]) {
        s.handle(Envelope(type: type, ts: 1, data: .object(data)))
    }

    @Test func theRequestIsShownThenTheResult() {
        let (s, m) = session()
        var card: [String] = []
        s.events.reply = { card.append($0) }
        task(s, "active")
        #expect(m.bubble?.text == "Open Notes." && m.bubble?.style == .transcript)
        task(s, "done", note: #"instant: open "Notes" (ok)"#)
        #expect(m.bubble?.text == "Opened Notes" && m.bubble?.style == .say)
        #expect(m.state == .done)
        #expect(card == ["Opened Notes"])
        task(s, "done", note: "sent again")  // the same task: nothing new to say
        #expect(card == ["Opened Notes"])
    }

    @Test func aTaskThatEndsOnASayLineIsNotShownAsASuccess() {
        let (s, m) = session()
        task(s, "active")
        event(s, EventType.say, ["text": "The remote PC is offline."])
        let shown = m.bubble
        task(s, "done", note: "The remote PC is offline.")
        #expect(m.bubble == shown)
        #expect(m.state != .done)
    }

    @Test func aStopKeepsItsReasonAndAStopByTheUserClearsTheRequest() {
        let (s, m) = session()
        task(s, "active")
        let why = "Stopped after 10 turns without finishing. The remote PC is offline or not accepting connections."
        event(s, EventType.error, ["code": "max_turns", "message": .string(why)])
        task(s, "stopped")
        #expect(m.bubble?.text.contains("The remote PC is offline") == true)
        task(s, "active", id: "2")
        #expect(m.bubble?.style == .transcript)
        task(s, "stopped", id: "2")
        #expect(m.bubble == nil)
    }

    @Test func tasksTheModelAddedAreNotAnnounced() {
        let (s, m) = session()
        task(s, "active", origin: "model")
        task(s, "done", note: "x", origin: "model")
        #expect(m.bubble == nil)
    }

    @Test func aLongReplyStaysLongEnoughToRead() {
        let b = BuddyModel.Bubble(text: Array(repeating: "word", count: 24).joined(separator: " "), style: .say, start: 0)
        #expect(b.opacity(at: 9) == 1)
        #expect(b.expired(at: 14))
    }
}
