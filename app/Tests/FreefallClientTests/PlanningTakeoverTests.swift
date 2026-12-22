import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

@Suite struct PlanningTakeoverTests {
    @MainActor @Test func stopPendingPlanningBeforeTheFirstCommand() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        let session = ClientSession(config: cfg)
        session.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
        #expect(session.inFlight == nil && session.queue.isEmpty)
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 1)
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 1)
        session.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Paused"]))
        session.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Thinking"]))
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 2)
    }

    @MainActor @Test func takeoverUsesTheExistingInputThresholdAndStopsLateCommands() {
        var config = SessionConfig()
        config.mode = .dryRun
        let s = ClientSession(config: config)
        let tap = UserInputTap(clock: s.clock)
        tap.agentBusy = { s.acceptsTakeover }
        tap.onDecision = { d, _ in s.userInput(d) }
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
        #expect(s.acceptsTakeover)
        #expect(tap.handle(ObservedInput(kind: .keyDown, userData: Freefall.eventTag, time: 0)) == .ignore)
        for i in 0..<8 {
            tap.handle(ObservedInput(kind: .mouseMove, time: 0.01 * Double(i), x: 12 * Double(i), y: 0))
        }
        #expect(!s.acceptsTakeover && s.connection.sentEvents == 1)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Working"]))
        s.handle(Envelope(type: EventType.commands, ts: 1,
                          data: ["cmds": [["cmd_id": "late", "line": "click 10 10", "mode": "dry-run"]]]))
        #expect(!s.acceptsTakeover && !s.busy && s.queue.isEmpty && s.connection.sentEvents == 1)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": "Paused"]))
        #expect(!s.acceptsTakeover)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 3, data: ["label": "Working"]))
        #expect(s.acceptsTakeover)
    }

    /// Live: "Open nodes" was cancelled 1.1 s in, before anything ran, as the
    /// hand left the mic button, and nothing said why.
    @MainActor @Test func theHandLeavingTheMicButtonDoesNotCancelTheRequest() throws {
        func session() -> ClientSession {
            var config = SessionConfig()
            config.mode = .dryRun
            config.captureEnabled = false
            let s = ClientSession(config: config, overlay: OverlayController())
            s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
            return s
        }
        func input(_ s: ClientSession, _ kind: ObservedInput.Kind, after: Double = 0.5) -> ObservedInput {
            ObservedInput(kind: kind, time: s.clock.now() + after, x: 0, y: 0)
        }
        func command(_ line: String) throws -> WireCommand? {
            try Envelope(type: EventType.commands, ts: 1, data: ["cmds": [["cmd_id": "c", "line": .string(line), "mode": "dry-run"]]])
                .payload(CommandsEvent.self).cmds.first
        }
        let s = session()
        s.sentFromMicButton()
        s.userInput(.interrupt, from: input(s, .mouseMove))
        #expect(s.acceptsTakeover && s.connection.sentEvents == 0)
        // Live: a question was cancelled 3.7 s in, while the model was thinking.
        s.userInput(.interrupt, from: input(s, .mouseMove, after: 4))
        #expect(s.acceptsTakeover && s.connection.sentEvents == 0)
        s.userInput(.interrupt, from: input(s, .mouseMove, after: ClientSession.micGrace + 1))  // later: a takeover again
        #expect(!s.acceptsTakeover && s.connection.sentEvents == 1)
        #expect(s.overlay?.model.bubble?.text == ClientSession.takeoverReply)
        for (line, cancels) in [(#"open "nodes""#, false), (#"answer "Try RustDesk""#, false), ("click 10 10", true), ("type \"x\"", true)] {
            let s = session()
            s.sentFromMicButton()
            s.queue = [try #require(try command(line))]
            s.userInput(.interrupt, from: input(s, .mouseMove))
            #expect(s.queue.isEmpty == cancels, "\(line)")
        }
        for (line, takesOver) in [(#"answer "Try RustDesk""#, false), (#"open "Notes""#, true)] {
            let s = session()
            s.sentFromMicButton()
            let cmd = try #require(try command(line))
            s.inFlight = cmd
            s.finish(cmd, ExecOutcome(ok: true, via: "noop"))
            s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": "Thinking"]))
            s.userInput(.interrupt, from: input(s, .mouseMove))
            #expect(s.acceptsTakeover != takesOver, "after \(line)")
        }
        for kind in [ObservedInput.Kind.mouseDown, .keyDown, .scroll, .mouseDrag] {
            let s = session()
            s.sentFromMicButton()
            s.userInput(.interrupt, from: input(s, kind))
            #expect(!s.acceptsTakeover && s.connection.sentEvents == 1)
        }
        let other = session()  // the shortcut or typing: no grace
        other.userInput(.interrupt, from: input(other, .mouseMove))
        #expect(!other.acceptsTakeover)
    }

    @MainActor @Test func typingDuringGuideBackgroundOrConfirmationDoesNotCancelTheTask() {
        for mode in InputMode.allCases {
            var config = SessionConfig()
            config.mode = mode
            let s = ClientSession(config: config)
            #expect(!s.acceptsTakeover)
            s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
            #expect(s.acceptsTakeover == (mode == .dryRun || mode == .drive))
            s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Waiting for you"]))
            #expect(!s.acceptsTakeover)
            s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": "Listening"]))
            #expect(!s.acceptsTakeover)
        }
    }
}
