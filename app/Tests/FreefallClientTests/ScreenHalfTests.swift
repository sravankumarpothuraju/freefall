import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Two windows side by side. Offline: no real window is touched.
@Suite struct ScreenHalfTests {
    final class FakeWindow: PlacedWindow {
        var frame: CGRect?
        var canResize = true
        var fixed = false
        var minWidth = 0.0
        init(_ f: CGRect) { frame = f }
        var isFullScreen = false
        var leaves = true
        func leaveFullScreen() {
            guard leaves else { return }
            isFullScreen = false
            fixed = false
        }
        func move(_ to: CGPoint) { if !fixed { frame?.origin = to } }
        var afterResize: (() -> Void)?
        func resize(_ to: CGSize) {
            if !fixed { frame?.size = CGSize(width: max(to.width, minWidth), height: to.height) }
            afterResize?()
        }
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

    @Test func aWindowTakesTheTopOrBottomHalf() {
        let w = FakeWindow(CGRect(x: 100, y: 100, width: 600, height: 400))
        let (e, poster) = executor(w)
        #expect(press(e, "up").ok)
        #expect(w.frame == CGRect(x: 0, y: 30, width: 1920, height: 525))
        #expect(press(e, "down").ok)
        #expect(w.frame == CGRect(x: 0, y: 555, width: 1920, height: 525))
        #expect(poster.log.isEmpty)
        w.fixed = true
        #expect(press(e, "up").error == "window_not_moved")
        w.frame = CGRect(x: 0, y: 30, width: 600, height: 700) // Already in that corner, and fixed.
        #expect(press(e, "up").error == "window_not_moved")
        w.frame = CGRect(x: 0, y: 30, width: 1920, height: 700)
        #expect(press(e, "up").error == "window_not_moved")
        w.frame = CGRect(x: 0, y: 30, width: 1920, height: 1050)
        #expect(press(e, "down").error == "window_not_moved")
    }

    func corner(_ e: Executor, _ v: String, _ h: String) -> ExecOutcome { e.execute(.press(keys: ["control", "fn", v, h]), mapping: nil) }

    @Test func aWindowTakesACornerOfItsOwnScreen() {
        let w = FakeWindow(CGRect(x: 100, y: 100, width: 600, height: 400))
        let (e, poster) = executor(w)
        for (v, h, x, y) in [("up", "left", 0.0, 30.0), ("up", "right", 960, 30), ("down", "right", 960, 555), ("down", "left", 0, 555)] {
            #expect(corner(e, v, h).ok)
            #expect(w.frame == CGRect(x: x, y: y, width: 960, height: 525))
        }
        #expect(poster.log.isEmpty)
        w.minWidth = 1200  // keeps its smallest width, in the corner
        #expect(corner(e, "up", "right").ok && w.frame?.maxX == 1920 && w.frame?.minY == 30)
        w.minWidth = 0
        w.fixed = true
        w.frame = CGRect(x: 0, y: 30, width: 1920, height: 1050)  // full screen, or one that cannot move
        #expect(corner(e, "up", "right").error == "window_not_moved")
        w.frame = CGRect(x: 300, y: 300, width: 600, height: 400)
        #expect(corner(e, "down", "left").error == "window_not_moved")
        #expect(ScreenHalf(keys: ["control", "fn", "up", "down"]) == nil)
    }

    @Test func theBrainsCornerLineIsRead() {
        for (line, side) in [("press control+fn+up+right", ScreenHalf.topRight), ("press control+fn+down+left", .bottomLeft)] {
            #expect(Keys.parseCombo(String(line.dropFirst(6))).flatMap { ScreenHalf(keys: $0) } == side)
        }
    }

    @Test func aFullScreenWindowLeavesFullScreenFirst() {
        let w = FakeWindow(CGRect(x: 0, y: 0, width: 1920, height: 1080))
        w.isFullScreen = true
        w.fixed = true
        let (e, _) = executor(w)
        #expect(press(e, "right").ok)
        #expect(w.frame == CGRect(x: 960, y: 30, width: 960, height: 1050))
    }

    @Test func aWindowThatStaysAsWideAsTheScreenIsAFailure() {
        let w = FakeWindow(CGRect(x: 0, y: 0, width: 1920, height: 1080))
        w.fixed = true
        let (e, _) = executor(w)
        #expect(press(e, "left").error == "window_not_moved")
        #expect(press(e, "right").error == "window_not_moved")
        w.isFullScreen = true
        w.leaves = false
        e.fullScreenWait = 0.4
        #expect(press(e, "right").error == "window_not_moved")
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

    @Test func freefallsOwnWindowIsMovedWithoutAccessibility() {
        let (e, _) = executor(nil)
        e.frontmostPID = { e.ownPID }
        e.frontWindow = { _ in Issue.record("asked Accessibility about Freefall itself"); return nil }
        var sides: [ScreenHalf] = []
        e.placeOwnWindow = { sides.append($0); return $0 == .right }
        #expect(press(e, "right").ok)
        #expect(press(e, "left").error == "window_not_moved")
        #expect(sides == [.right, .left])
    }

    @Test func aBusyMainThreadNeverBlocksTheOwnWindowMove() async {
        let took = await withCheckedContinuation { (c: CheckedContinuation<Double, Never>) in
            DispatchQueue.main.async {
                // As Stop does: the main thread waits for the executor's queue.
                let start = Date()
                DispatchQueue(label: "work").sync { _ = DispatchQueue.global().sync { OwnWindow.place(.right) } }
                c.resume(returning: Date().timeIntervalSince(start))
            }
        }
        #expect(took < 3)
    }

    @Test func aMissingWindowTimesOutWithoutMovingTheFrontApp() {
        let (e, _) = executor(nil)
        e.windowWait = 1.5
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

    @Test func pairSharesOneDividerAndRespectsMinimumWidths() {
        let l = FakeWindow(CGRect(x: 0, y: 30, width: 956, height: 1050))
        let r = FakeWindow(CGRect(x: 964, y: 30, width: 956, height: 1050))
        let (e, poster) = executor(l)
        e.adjacentWindows = { _, _ in [r] }
        #expect(e.execute(.resize(side: "left", size: "60"), mapping: nil).ok)
        #expect(l.frame?.width == 1152 && r.frame?.minX == 1152)
        for _ in 0..<2 {
            #expect(e.execute(.resize(side: "front", size: "auto"), mapping: nil).ok)
        }
        #expect(l.frame?.width == 1344 && r.frame?.width == 576)
        l.minWidth = 1100
        #expect(e.execute(.resize(side: "right", size: "50"), mapping: nil).ok)
        #expect(l.frame?.width == 1100 && r.frame?.minX == 1100 && r.frame?.maxX == 1920)
        #expect(poster.log.isEmpty)
    }

    @Test func singleKeepsTheOutsideEdgeOfItsScreen() {
        let w = FakeWindow(CGRect(x: 2420, y: 0, width: 500, height: 800))
        let (e, _) = executor(w)
        e.adjacentWindows = { _, _ in [] }
        #expect(e.execute(.resize(side: "front", size: "grow"), mapping: nil).ok)
        #expect(w.frame?.width == 600 && w.frame?.maxX == 2920)
        #expect(e.execute(.resize(side: "front", size: "auto"), mapping: nil).ok)
        #expect(w.frame == e.visibleAreas[1])
        #expect(!Executor.tiled(e.visibleAreas[0], e.visibleAreas[1], e.visibleAreas[0]))
    }

    @Test func resizingNeedsUnrestrictedDriveWithNoHeldKeys() {
        let w = FakeWindow(CGRect(x: 0, y: 30, width: 960, height: 1050))
        let cmd = FreefallCore.Command.resize(side: "front", size: "grow")
        for mode in [InputMode.background, .guide, .dryRun] {
            let (e, _) = executor(w, mode: mode)
            #expect(e.execute(cmd, mapping: nil).ok == (mode == .dryRun))
        }
        let (e, _) = executor(w)
        e.frontmostPID = { [own = e.ownPID] in own }
        #expect(!e.execute(cmd, mapping: nil).ok)
        e.frontmostPID = { 4242 }
        e.adjacentWindows = { _, _ in [] }
        #expect(e.execute(.hold(key: "shift"), mapping: nil).ok)
        #expect(!e.execute(cmd, mapping: nil).ok)
        #expect(w.frame?.width == 960)
    }

    @Test func refusesFullScreenAmbiguousPairsAndStopsBetweenWrites() {
        let l = FakeWindow(CGRect(x: 0, y: 30, width: 960, height: 1050))
        let r = FakeWindow(CGRect(x: 960, y: 30, width: 960, height: 1050))
        let (e, _) = executor(l)
        let cmd = FreefallCore.Command.resize(side: "left", size: "grow")
        #expect(Executor.tiled(l.frame!, r.frame!, e.visibleAreas[0]))
        let overlap = CGRect(x: 800, y: 30, width: 1120, height: 1050)
        #expect(!Executor.tiled(l.frame!, overlap, e.visibleAreas[0]))
        #expect(Executor.tiled(l.frame!, overlap, e.visibleAreas[0], paired: true))
        e.adjacentWindows = { _, _ in [r, r] }
        #expect(!e.execute(cmd, mapping: nil).ok)
        e.adjacentWindows = { _, _ in [r] }
        r.canResize = false
        #expect(!e.execute(cmd, mapping: nil).ok)
        #expect(r.frame?.width == 960)
        r.canResize = true
        let stop = DispatchSemaphore(value: 0)
        r.afterResize = { stop.signal() }
        #expect(!e.execute(cmd, mapping: nil, placementStop: stop).ok)
        #expect(l.frame?.width == 960 && r.frame?.minX == 960)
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
