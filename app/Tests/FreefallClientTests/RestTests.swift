import AppKit
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// All day with nothing asked: no frame timer, no capture, no polling.
@MainActor @Suite struct RestTests {
    @Test func theOverlayRestsWhenNothingMovesAndWakesForWork() {
        let m = BuddyModel()
        var t = BuddyModel.now
        let p = CGPoint(x: 400, y: 300)
        func run(_ seconds: Double, at q: CGPoint) { for _ in 0..<Int(seconds * 60) { t += 1.0 / 60; m.advance(pointer: q, now: t) } }
        run(5, at: p)
        #expect(m.resting(pointer: p, now: t))
        #expect(m.pose.breath == 0)
        #expect(!m.resting(pointer: CGPoint(x: 500, y: 300), now: t))  // the pointer moved: follow it
        var woke = 0
        m.wake = { woke += 1 }
        m.fly(to: CGPoint(x: 10, y: 10))
        #expect(Theme.Motion.reduce || woke > 0)
        #expect(!m.resting(pointer: p, now: t))
        run(6, at: p)
        #expect(m.resting(pointer: p, now: t))
        woke = 0
        m.setMicLevel(0.5)
        #expect(woke == 1 && !m.resting(pointer: p, now: t))
        run(1, at: p)
        m.setMicLevel(0)
        run(2, at: p)
        #expect(m.resting(pointer: p, now: t))  // the level falls all the way
        m.requestConfirm(id: "c", summary: "Delete", countdown: 30)
        #expect(!m.resting(pointer: p, now: t))  // it counts down
        m.showNotice("Paused")
        #expect(m.confirm != nil)  // a notice is no answer
        m.answerConfirm(false)
        for s in [BuddyState.listening, .thinking, .working] {
            m.set(state: s)
            #expect(!m.resting(pointer: p, now: t))
        }
        m.set(state: .paused, text: "Stopped")  // stays all day
        run(4, at: p)
        #expect(m.resting(pointer: p, now: t))
    }

    func session() -> (ClientSession, () -> Int, () -> [Envelope]) {
        var cfg = SessionConfig()
        cfg.captureEnabled = true
        cfg.restAfter = 600
        let s = ClientSession(config: cfg)
        var starts = 0
        final class Box { var sent: [Envelope] = [] }
        let box = Box()
        s.resumeCapture = { starts += 1 }
        s.connection.sentTap = { box.sent.append($0) }
        s.brainVerified = true
        return (s, { starts }, { box.sent })
    }

    func held(_ e: Envelope?) -> String? {
        guard let e, e.type == EventType.clientState, case .object(let o) = e.data else { return nil }
        return o["frames_held"]?.string
    }

    @Test func captureRestsWhenIdleAndTheRequestComesAfterTheScreenIsBack() {
        let (s, starts, sent) = session()
        s.keepAwake()
        s.noteScreenFrame(at: Date(timeIntervalSinceNow: -3600))
        s.restIfIdle()
        #expect(InputReadiness.framesSeen(lastFrame: s.lastScreenFrameAt))
        #expect(s.resting && s.stateTimer?.isValid != true)
        #expect(held(sent().last) == ClientSession.restNote)
        s.sendText("open Notes")
        #expect(!s.resting && starts() == 1 && s.stateTimer?.isValid == true)
        let last = sent().suffix(2)
        #expect(last.map(\.type) == [EventType.clientState, EventType.inputTextAppend])
        #expect(held(last.first) == nil)
        s.close()
        #expect(s.stateTimer?.isValid != true)
        s.keepAwake()
        #expect(starts() == 1)  // never after close
    }

    @Test func captureNeverRestsWhileWorkIsUnfinished() {
        let (s, starts, _) = session()
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
        s.restIfIdle()
        #expect(!s.resting)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Listening"]))
        s.restIfIdle()
        #expect(s.resting)
        // Work the brain starts by itself wakes it too.
        s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": "Working"]))
        #expect(!s.resting && starts() == 1)
        s.close()
    }

    @Test func aStateReportNeverWaitsForAnAppThatIsStillOpening() {
        let e = Executor(mode: .background)
        e.launchWait = 3
        e.launchingPath = "/Applications/NoSuchAppForTests.app"
        let t0 = Date()
        #expect(e.keysPID == nil)
        #expect(Date().timeIntervalSince(t0) < 0.5)
    }
}
