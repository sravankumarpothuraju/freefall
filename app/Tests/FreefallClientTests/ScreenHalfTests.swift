import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Two windows side by side. Offline: no real window is touched.
@Suite struct ScreenHalfTests {
    final class FakeWindow: PlacedWindow {
        var frame: CGRect?
        var fixed = false
        var minWidth = 0.0
        init(_ f: CGRect) { frame = f }
        func move(_ to: CGPoint) { if !fixed { frame?.origin = to } }
        func resize(_ to: CGSize) { if !fixed { frame?.size = CGSize(width: max(to.width, minWidth), height: to.height) } }
    }

    func executor(_ w: FakeWindow?, front: pid_t = 4242, mode: InputMode = .drive) -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: mode, poster: poster)
        e.frontmostPID = { front }
        e.frontWindow = { $0 == 4242 ? w : nil }
        // The main screen under its menu bar, and a second one to its right.
        e.visibleAreas = [CGRect(x: 0, y: 30, width: 1920, height: 1050), CGRect(x: 1920, y: 0, width: 1000, height: 800)]
        return (e, poster)
    }

    func press(_ e: Executor, _ side: String) -> ExecOutcome { e.execute(.press(keys: ["control", "fn", side]), mapping: nil) }

    @Test func aWindowTakesHalfOfItsOwnScreen() {
        let w = FakeWindow(CGRect(x: 100, y: 100, width: 600, height: 400))
        let (e, poster) = executor(w)
        #expect(press(e, "left").ok)
        #expect(w.frame == CGRect(x: 0, y: 30, width: 960, height: 1050))
        #expect(press(e, "right").ok)
        #expect(w.frame == CGRect(x: 960, y: 30, width: 960, height: 1050))
        w.frame = CGRect(x: 2000, y: 50, width: 400, height: 400)
        #expect(press(e, "right").ok)
        #expect(w.frame == CGRect(x: 2420, y: 0, width: 500, height: 800))
        #expect(poster.log.isEmpty)
    }

    @Test func aWideWindowStaysOnItsEdge() {
        let w = FakeWindow(CGRect(x: 100, y: 100, width: 1200, height: 400))
        w.minWidth = 1100
        let (e, _) = executor(w)
        let result = press(e, "right")
        #expect(result.ok)
        #expect(result.observed["window_width"] == "wider_than_half")
        #expect(w.frame?.maxX == 1920 && w.frame?.width == 1100)
    }

    @Test func waitsForTheOpenedAppAndNeverMovesThePreviousWindow() {
        let w = FakeWindow(CGRect(x: 100, y: 100, width: 600, height: 400))
        let (e, _) = executor(nil)
        e.resolveOpen = { _ in .app(path: "/Fake.app") }
        e.performOpen = { _, _ in nil }
        e.runningPID = { _ in nil }
        #expect(e.open("Fake").ok)
        e.runningPID = { _ in 5555 }
        var probes: [pid_t] = []
        e.frontWindow = { pid in
            probes.append(pid)
            return probes.count == 1 ? nil : w
        }
        let result = press(e, "left")
        #expect(probes == [5555, 5555])
        #expect(result.ok && result.observed["window_width"] == nil)
        let stop = DispatchSemaphore(value: 0)
        stop.signal()
        let cancelled = e.execute(.press(keys: ["control", "fn", "right"]), mapping: nil, placementStop: stop)
        #expect(cancelled.error == "window_not_moved")
        #expect(w.frame?.minX == 0)
    }

    @Test func aMissingWindowTimesOutWithoutMovingTheFrontApp() {
        let (e, _) = executor(nil)
        e.resolveOpen = { _ in .app(path: "/Fake.app") }
        e.performOpen = { _, _ in nil }
        e.runningPID = { _ in 4242 }
        #expect(e.open("Fake").ok)
        var probes = 0
        e.frontWindow = { _ in probes += 1; return nil }
        #expect(press(e, "left").error == "window_not_moved")
        #expect(probes > 1 && probes < 50)
    }

    @Test func aWindowThatDidNotMoveIsNotReportedAsDone() {
        let w = FakeWindow(CGRect(x: 100, y: 100, width: 600, height: 400))
        w.fixed = true
        #expect(press(executor(w).0, "left").error == "window_not_moved")
        #expect(press(executor(nil).0, "left").error == "window_not_moved")
        let own = executor(w, front: ProcessInfo.processInfo.processIdentifier).0
        #expect(press(own, "left").error == "window_not_moved")
    }

    @Test func otherKeysAndModesAreUnchanged() {
        #expect(ScreenHalf(keys: ["control", "left"]) == nil)
        #expect(ScreenHalf(keys: ["control", "fn", "shift", "left"]) == nil)
        #expect(ScreenHalf(keys: ["left"]) == nil)
        let w = FakeWindow(CGRect(x: 100, y: 100, width: 600, height: 400))
        let (e, _) = executor(w, mode: .dryRun)
        #expect(press(e, "left").ok && w.frame?.minX == 100)
    }
}
