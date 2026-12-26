import AppKit
import CoreGraphics
import Foundation
import Testing

@testable import FreefallClient
import FreefallCore

/// The confirmation pill never says yes on its own: Now has no Return shortcut,
/// ignores the first 0.5 s, ignores input Freefall posted (tagged, or while
/// the executor acts), and every approval is logged with its source. No
/// event is posted: CGEvents are built only to read their fields.
@Suite struct ConfirmPillTests {
    final class Box: @unchecked Sendable {
        var t = 100.0
        var injected: String?
        var answers: [(String, Bool)] = []
        var log: [String] = []
    }

    func model() -> (BuddyModel, Box) {
        let m = BuddyModel()
        let b = Box()
        m.clock = { b.t }
        m.injectedReason = { _ in b.injected }
        m.onConfirm = { id, ok in b.answers.append((id, ok)) }
        m.onLog = { b.log.append($0) }
        m.requestConfirm(id: "c1", summary: "Press Send", countdown: 10)
        return (m, b)
    }

    @Test func nowIgnoresTheFirstHalfSecond() {
        let (m, b) = model()
        b.t = 100.4
        m.answerConfirm(true, source: .click)
        #expect(m.confirm != nil && b.answers.isEmpty)  // still waiting for the user
        #expect(b.log == ["confirmation c1: approval by click ignored: it came less than 0.5 s after the pill appeared"])
        b.t = 100.6
        m.answerConfirm(true, source: .click)
        #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("c1", true))
    }

    /// "Was that you?": only a click says yes; the brain can take it back.
    @Test func whoPillTakesAClickAndCanBeWithdrawn() throws {
        func ask() -> (BuddyModel, Box) {
            let (m, b) = model()
            b.answers = []
            m.requestConfirm(id: "w", summary: "save", countdown: 15, who: true)
            b.answers = []
            b.t += 1
            return (m, b)
        }
        func heard(_ id: String, _ verdict: String) throws -> ConfirmHeard {
            try JSONDecoder().decode(ConfirmHeard.self, from: JSONEncoder().encode(["confirm_id": id, "verdict": verdict]))
        }
        let (m, b) = ask()
        #expect(m.confirm?.who == true && m.confirm?.voice == false)
        m.heard(try heard("w", "yes"))
        m.heard(try heard("other", "no"))
        #expect(m.confirm != nil && b.answers.isEmpty)
        m.answerConfirm(true, source: .click)
        #expect(b.answers.count == 1 && b.answers[0] == ("w", true))
        let (n, c) = ask()
        n.heard(try heard("w", "no"))
        #expect(n.confirm == nil && c.answers.count == 1 && c.answers[0] == ("w", false))
        // An approval is never withdrawn that way.
        let (a, d) = model()
        a.heard(try heard("c1", "no"))
        #expect(a.confirm != nil && d.answers.isEmpty)
    }

    @Test func inputFreefallPostedNeverApproves() {
        for reason in ["the event was posted by Freefall", "Freefall was posting input"] {
            let (m, b) = model()
            b.t = 105
            b.injected = reason
            for source in [BuddyModel.ConfirmSource.click, .key, .accessibility, .program] {
                m.answerConfirm(true, source: source)
            }
            #expect(m.confirm != nil && b.answers.isEmpty)
            #expect(b.log.count == 4 && b.log.allSatisfy { $0.hasSuffix("ignored: \(reason)") })
            // A "no" always counts, whatever sent it.
            m.answerConfirm(false, source: .key)
            #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("c1", false))
        }
    }

    @Test func everyApprovalIsLoggedWithItsSource() {
        for (source, words) in [(BuddyModel.ConfirmSource.click, "click"), (.key, "key"),
                                (.accessibility, "accessibility action")] {
            let (m, b) = model()
            b.t = 101
            m.answerConfirm(true, source: source)
            #expect(b.log == ["confirmation c1 approved (\(words))"])
            #expect(b.answers.count == 1 && b.answers[0].1)
        }
        // A cancel is not an approval: nothing to log.
        let (m, b) = model()
        m.answerConfirm(false)
        #expect(b.log.isEmpty)
    }

    /// Return still on its way from the agent's typed line must not press Now:
    /// the pill has Esc for Cancel and no default action. (Read from the
    /// source: SwiftUI does not expose a view's shortcuts.)
    @Test func nowHasNoReturnShortcut() throws {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appendingPathComponent("Sources/FreefallClient/UI/BuddyViews.swift")
        let source = try String(contentsOf: file, encoding: .utf8)
        let start = try #require(source.range(of: "public struct ConfirmPill: View {"))
        let end = try #require(source.range(of: "struct PillTextButton", range: start.upperBound..<source.endIndex))
        let pill = String(source[start.lowerBound..<end.lowerBound])
        #expect(!pill.contains(".defaultAction"))
        #expect(pill.contains(".keyboardShortcut(.cancelAction)"))
    }

    // MARK: Freefall's own input

    @Test func theExecutorMarksTheTimeItActs() {
        let tracker = InjectedInput()
        var t = 50.0
        tracker.clock = { t }
        #expect(!tracker.posting)
        tracker.begin()
        #expect(tracker.posting)
        tracker.begin()
        tracker.end()
        #expect(tracker.posting)  // the outer one still runs
        tracker.end()
        t += InjectedInput.grace / 2
        #expect(tracker.posting)  // events still in flight
        t += InjectedInput.grace
        #expect(!tracker.posting)
    }

    @Test func anExecutedLineCountsAsPosting() {
        let tracker = InjectedInput()
        var t = 50.0
        tracker.clock = { t }
        let e = Executor(mode: .drive, poster: RecordingPoster())
        e.injected = tracker
        _ = e.execute(.press(keys: ["return"]), mapping: nil)
        #expect(tracker.posting)
        t += 1
        #expect(!tracker.posting)
    }

    @Test func ourTagIsRecognised() throws {
        let tagged = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        tagged.setIntegerValueField(.eventSourceUserData, value: Freefall.eventTag)
        let plain = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        #expect(InjectedInput.isOurs(tagged))
        #expect(!InjectedInput.isOurs(plain))
        #expect(!InjectedInput.isOurs(nil))
    }

    @Test func theOverlayDropsKeysAndClicksFreefallPosted() throws {
        let key = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        let click = try #require(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
                                         mouseCursorPosition: CGPoint(x: 10, y: 10), mouseButton: .left))
        for (type, event) in [(NSEvent.EventType.keyDown, key), (.leftMouseDown, click)] {
            #expect(!OverlayPanel.dropsInjected(type, event), "a user's \(type) goes through")
            event.setIntegerValueField(.eventSourceUserData, value: Freefall.eventTag)
            #expect(OverlayPanel.dropsInjected(type, event), "Freefall's own \(type) is dropped")
        }
        for type in [NSEvent.EventType.keyUp, .leftMouseUp, .rightMouseDown, .otherMouseUp, .flagsChanged] {
            #expect(OverlayPanel.dropsInjected(type, key))
        }
    }
}

@Suite struct SpokenApprovalTests {
    @Test func typedRequestsAndOldBrainsNeverOpenTheMic() {
        let overlay = OverlayController()
        let client = ClientSession(config: SessionConfig(), overlay: overlay)
        overlay.model.canHearAnswer = { true }
        var pill = ConfirmRequest(confirmID: "c", cmdID: nil, summary: "Click", countdown: 10)
        client.endAudio()
        client.confirm(pill)
        #expect(overlay.model.confirm?.voice == false)
        pill.voice = true
        client.confirm(pill)
        #expect(overlay.model.confirm?.voice == true)
        client.sendText("open Notes")
        client.confirm(pill)
        #expect(overlay.model.confirm?.voice == false)
    }

    @Test func anAnswerDuringPlaybackIsIgnoredAndNoEndsThePill() throws {
        let m = BuddyModel()
        var muted = false
        var now = 100.0
        var replies = [Bool]()
        m.clock = { now }
        m.canHearAnswer = { true }
        m.replyMuted = { muted }
        m.voiceWindow = { $0 != nil }
        m.onConfirm = { _, ok in replies.append(ok) }
        m.requestConfirm(id: "p", summary: "Click", countdown: 5, voice: true)
        now += 1
        m.advance(pointer: .zero, now: now)
        for verdict in ["yes", "no"] {
            let token = try #require(m.transcribing("p"))
            muted = verdict == "yes"
            let data = try JSONSerialization.data(withJSONObject: ["recording": token, "confirm_id": "p", "verdict": verdict])
            m.heard(try JSONDecoder().decode(ConfirmHeard.self, from: data))
        }
        #expect(replies == [false])
    }

    /// Freefall moved the pointer or clicked for an earlier step; then it asks.
    @Test func anOldEventOfFreefallDoesNotSilenceTheUser() throws {
        func ours(_ type: CGEventType) throws -> NSEvent {
            let e = try #require(CGEvent(mouseEventSource: nil, mouseType: type, mouseCursorPosition: .zero, mouseButton: .left))
            e.setIntegerValueField(.eventSourceUserData, value: Freefall.eventTag)
            return try #require(NSEvent(cgEvent: e))
        }
        let move = try ours(.mouseMoved), click = try ours(.leftMouseUp)
        let posting = InjectedInput.shared.posting  // other tests run beside this one
        for e in [move, click] { #expect(posting || BuddyModel.liveInjectedReason(.voice, event: e) == nil) }
        for s in [BuddyModel.ConfirmSource.key, .click, .accessibility] {
            #expect(posting || BuddyModel.liveInjectedReason(s, event: move) == nil)
            #expect(BuddyModel.liveInjectedReason(s, event: click) != nil)  // a click of its own approves nothing
        }
    }

    @Test func verdictIsBoundToOneRecordingAndOnePill() throws {
        let m = BuddyModel()
        var now = 100.0
        var replies = [Bool]()
        var injected: String?
        m.clock = { now }
        m.canHearAnswer = { true }
        m.injectedReason = { _ in injected }
        m.voiceWindow = { $0 != nil }
        m.onConfirm = { _, ok in replies.append(ok) }
        func heard(_ token: String, _ verdict: String, id: String = "p") throws {
            let data = try JSONSerialization.data(withJSONObject: ["recording": token, "confirm_id": id, "verdict": verdict])
            m.heard(try JSONDecoder().decode(ConfirmHeard.self, from: data))
        }
        m.requestConfirm(id: "p", summary: "Click", countdown: 5, voice: true)
        #expect(m.transcribing("p") == nil)
        now += 1
        m.advance(pointer: .zero, now: now)
        let first = try #require(m.transcribing("p"))
        try heard(first, "yes", id: "old")
        try heard(first, "unclear")
        let second = try #require(m.transcribing("p"))
        try heard(first, "yes")
        injected = "posted"
        try heard(second, "yes")
        #expect(replies.isEmpty)
        injected = nil
        let third = try #require(m.transcribing("p"))
        try heard(third, "yes")
        try heard(third, "no")
        #expect(replies == [true])
    }

    @Test func transcriptionCanHoldTheCountdownOnlyOnceForThreeSeconds() throws {
        let m = BuddyModel()
        var now = 100.0
        var replies = [Bool]()
        m.clock = { now }
        m.canHearAnswer = { true }
        m.voiceWindow = { $0 != nil }
        m.onConfirm = { _, ok in replies.append(ok) }
        m.requestConfirm(id: "p", summary: "Click", countdown: 2, voice: true)
        now += 1
        m.advance(pointer: .zero, now: now)
        _ = try #require(m.transcribing("p"))
        now += 3
        m.advance(pointer: .zero, now: now)
        #expect(replies.isEmpty)
        now += 1
        m.advance(pointer: .zero, now: now)
        #expect(replies == [false])
    }

    @Test func anAnswerTheBrainNeverReportsDoesNotBlockTheNext() throws {
        let m = BuddyModel()
        var now = 100.0
        var replies = [Bool]()
        m.clock = { now }
        m.injectedReason = { _ in nil }  // other tests run beside this one
        m.canHearAnswer = { true }
        m.voiceWindow = { $0 != nil }
        m.onConfirm = { _, ok in replies.append(ok) }
        m.requestConfirm(id: "p", summary: "Click", countdown: 30, voice: true)
        now += 1
        m.advance(pointer: .zero, now: now)
        let lost = try #require(m.transcribing("p"))
        now += BuddyModel.answerLost - 0.1
        #expect(m.transcribing("p") == nil)
        now += 0.2
        let next = try #require(m.transcribing("p"))
        for (token, verdict) in [(lost, "yes"), (next, "yes")] {
            #expect(replies.isEmpty)
            let data = try JSONSerialization.data(withJSONObject: ["recording": token, "confirm_id": "p", "verdict": verdict])
            m.heard(try JSONDecoder().decode(ConfirmHeard.self, from: data))
        }
        #expect(replies == [true])
    }
}
