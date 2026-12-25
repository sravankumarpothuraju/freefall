import AppKit
import ApplicationServices
import CoreGraphics
import FreefallCore

/// `press control+fn+left`, right, up and down: macOS's shortcuts that give the front window half of the screen.
/// An up or down arrow with a side arrow, `press control+fn+up+right`, is Freefall's own: a corner.
enum ScreenHalf: Hashable {
    case left, right, top, bottom, topLeft, topRight, bottomLeft, bottomRight

    init?(keys: [String]) {
        switch Set(keys.map { Keys.normalize($0) ?? $0.lowercased() }) {
        case ["control", "fn", "left"]: self = .left
        case ["control", "fn", "right"]: self = .right
        case ["control", "fn", "up"]: self = .top
        case ["control", "fn", "down"]: self = .bottom
        case ["control", "fn", "up", "left"]: self = .topLeft
        case ["control", "fn", "up", "right"]: self = .topRight
        case ["control", "fn", "down", "left"]: self = .bottomLeft
        case ["control", "fn", "down", "right"]: self = .bottomRight
        default: return nil
        }
    }

    var isCorner: Bool { [.topLeft, .topRight, .bottomLeft, .bottomRight].contains(self) }
    var atRight: Bool { [.right, .topRight, .bottomRight].contains(self) }
    var atBottom: Bool { [.bottom, .bottomLeft, .bottomRight].contains(self) }

    func frame(in area: CGRect) -> CGRect {
        if isCorner {
            let w = (area.width / 2).rounded(.down), h = (area.height / 2).rounded(.down)
            return CGRect(x: atRight ? area.maxX - w : area.minX, y: atBottom ? area.maxY - h : area.minY, width: w, height: h)
        }
        if self == .top || self == .bottom {
            let half = (area.height / 2).rounded(.down)
            return CGRect(x: area.minX, y: self == .top ? area.minY : area.maxY - half, width: area.width, height: half)
        }
        let half = (area.width / 2).rounded(.down)
        return CGRect(x: self == .left ? area.minX : area.maxX - half, y: area.minY, width: half, height: area.height)
    }
}

/// What placing a window needs. `AXNode` is the real one.
protocol PlacedWindow {
    var canResize: Bool { get }
    var frame: CGRect? { get }
    func move(_ to: CGPoint)
    func resize(_ to: CGSize)
    /// In full screen (its own space), where nothing can move it.
    var isFullScreen: Bool { get }
    func leaveFullScreen()
}

/// Moves Freefall's own window to an edge of its screen, keeping its size.
/// Accessibility cannot ask the process it runs in. The wait is short: Stop
/// holds the main thread until the executor is free, so waiting on the main
/// thread without a limit would never end.
enum OwnWindow {
    private final class Once: @unchecked Sendable {
        let lock = NSLock()
        let done = DispatchSemaphore(value: 0)
        var cancelled = false, moved = false
    }

    static func place(_ side: ScreenHalf) -> Bool {
        let once = Once()
        DispatchQueue.main.async {
            once.lock.lock()
            defer { once.lock.unlock(); once.done.signal() }
            guard !once.cancelled else { return }
            let shown = NSApp?.windows.filter { $0.isVisible && $0.styleMask.contains(.titled) } ?? []
            guard let w = shown.first(where: { $0.isKeyWindow || $0.isMainWindow }) ?? shown.first,
                  let area = (w.screen ?? NSScreen.main)?.visibleFrame else { return }
            w.setFrameTopLeftPoint(CGPoint(x: side.atRight ? area.maxX - w.frame.width : area.minX, y: side.atBottom ? area.minY + w.frame.height : area.maxY))
            once.moved = true
        }
        _ = once.done.wait(timeout: .now() + 0.5)
        once.lock.lock()
        defer { once.lock.unlock() }
        once.cancelled = true
        return once.moved
    }
}

extension AXNode: PlacedWindow {
    var canResize: Bool {
        role == kAXWindowRole && subrole == kAXStandardWindowSubrole
            && attr("AXFullScreen") as? Bool == false && attr(kAXMinimizedAttribute) as? Bool != true
            && attr(kAXModalAttribute) as? Bool != true && !children.contains { $0.role == kAXSheetRole }
    }

    var isFullScreen: Bool { attr("AXFullScreen") as? Bool == true }
    func leaveFullScreen() { set("AXFullScreen", kCFBooleanFalse) }

    func move(_ to: CGPoint) {
        var p = to
        if let v = AXValueCreate(.cgPoint, &p) { set(kAXPositionAttribute, v) }
    }

    func resize(_ to: CGSize) {
        var s = to
        if let v = AXValueCreate(.cgSize, &s) { set(kAXSizeAttribute, v) }
    }
}

extension CGRect {
    func overlap(_ other: CGRect) -> CGFloat {
        let i = intersection(other)
        return i.isNull ? 0 : i.width * i.height
    }
}

extension Executor {
    // Check the visible frames before asking another app for its AX windows.
    func neighbors(_ window: PlacedWindow, _ area: CGRect) -> [PlacedWindow]? {
        guard let front = window.frame else { return nil }
        // A minimum width can leave the halves we just placed overlapping.
        let side: ScreenHalf = front.midX <= area.midX ? .left : .right
        let partner = placed[side == .left ? .right : .left]
        let remembered: Bool
        if let node = window as? AXNode, let previous = placed[side] {
            remembered = CFEqual(node.element, previous.element) && partner.map { !CFEqual(node.element, $0.element) } == true
        } else {
            remembered = false
        }
        guard let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                                    kCGNullWindowID) as? [[String: Any]] else { return nil }
        var matches: [PlacedWindow] = []
        for row in rows {
            guard row[kCGWindowLayer as String] as? Int == 0,
                  (row[kCGWindowAlpha as String] as? Double ?? 1) > 0,
                  let pid = row[kCGWindowOwnerPID as String] as? pid_t,
                  let bounds = row[kCGWindowBounds as String] as? [String: CGFloat],
                  let frame = CGRect(dictionaryRepresentation: bounds as CFDictionary),
                  Self.tiled(front, frame, area, paired: remembered && partner?.pid == pid && partner?.frame == frame)
            else { continue }
            guard pid != ownPID, (row[kCGWindowOwnerName as String] as? String) != "Freefall" else { return nil }
            let app = AXNode.application(pid: pid)
            AXUIElementSetMessagingTimeout(app.element, 0.1)
            let windows = app.windows.filter { $0.frame?.integral == frame.integral }
            guard windows.count == 1 else { return nil }
            if !Self.tiled(front, frame, area) {
                guard let partner, CFEqual(windows[0].element, partner.element) else { return nil }
            }
            matches.append(windows[0])
        }
        return matches
    }

    static func tiled(_ a: CGRect, _ b: CGRect, _ area: CGRect, paired: Bool = false) -> Bool {
        let (left, right) = a.minX < b.minX ? (a, b) : (b, a)
        return area.contains(CGPoint(x: left.midX, y: left.midY))
            && area.contains(CGPoint(x: right.midX, y: right.midY))
            && abs(left.minX - area.minX) <= 20 && abs(right.maxX - area.maxX) <= 20
            && (abs(left.maxX - right.minX) <= 20 || (paired && left.maxX > right.minX))
            && min(left.maxY, right.maxY) - max(left.minY, right.minY) >= max(left.height, right.height) / 2
    }

    func resizeWindow(_ side: String, _ size: String, stop: DispatchSemaphore) -> ExecOutcome {
        let failed = ExecOutcome(ok: false, error: Self.windowNotMoved, via: "none")
        func active() -> Bool { stop.wait(timeout: .now()) == .timedOut }
        guard active(), let pid = frontmostPID(), pid != ownPID, openedApp == nil || openedApp?.pid == pid,
              let front = frontWindow(pid), front.canResize, let old = front.frame, !old.isEmpty,
              let area = visibleAreas.max(by: { $0.overlap(old) < $1.overlap(old) }), area.overlap(old) > 0,
              let others = adjacentWindows(front, area) else { return failed }
        guard others.count <= 1, others.first?.canResize != false, frontmostPID() == pid,
              front.frame == old, active() else { return failed }
        let onLeft = old.midX <= area.midX
        let left = side == "front" ? onLeft : side == "left"
        let t = clock.now()
        func fit(_ window: PlacedWindow, _ width: CGFloat, _ edge: CGFloat, _ isLeft: Bool) -> CGRect? {
            guard let frame = window.frame, width > 0, window.canResize, active() else { return nil }
            if !isLeft && width > frame.width {
                window.move(CGPoint(x: edge - width, y: frame.minY))
                guard active() else { return nil }
            }
            window.resize(CGSize(width: width, height: frame.height))
            guard let now = window.frame, active() else { return nil }
            window.move(CGPoint(x: isLeft ? edge : edge - now.width, y: frame.minY))
            return window.frame
        }
        func requested(_ current: CGFloat) -> CGFloat {
            let delta = size == "shrink" ? -0.1 : 0.1
            let share = Int(size).map { CGFloat($0) / 100 } ?? (current / area.width + delta)
            return (area.width * min(0.7, max(0.3, share))).rounded()
        }
        if let other = others.first {
            let (l, r) = onLeft ? (front, other) : (other, front)
            guard let a = l.frame, let b = r.frame, Self.tiled(a, b, area, paired: true) else { return failed }
            let split = left ? requested(a.width) : area.width - requested(b.width)
            // Shrink first. A minimum width moves the divider back toward the other app.
            let firstLeft = split <= a.width
            let (first, second) = firstLeft ? (l, r) : (r, l)
            let start = firstLeft ? area.minX : area.maxX
            let end = firstLeft ? area.maxX : area.minX
            guard let f = fit(first, firstLeft ? split : area.width - split, start, firstLeft),
                  let s = fit(second, area.width - f.width, end, !firstLeft) else { return failed }
            if abs(f.width + s.width - area.width) > 0.5 {
                guard fit(first, area.width - s.width, start, firstLeft) != nil else { return failed }
            }
            guard let x = l.frame, let y = r.frame, abs(x.maxX - y.minX) <= 0.5,
                  abs(x.minX - area.minX) <= 1, abs(y.maxX - area.maxX) <= 1,
                  x != a || y != b || abs(x.width - split) <= 1 else { return failed }
        } else if size == "auto" {
            guard front.canResize, active() else { return failed }
            front.move(area.origin)
            guard active() else { return failed }
            front.resize(area.size)
            guard let now = front.frame, now == area else { return failed }
        } else {
            let edge = left ? old.minX : old.maxX
            let width = min(requested(old.width), left ? area.maxX - edge : edge - area.minX)
            guard left == onLeft || old.midX == area.midX,
                  let now = fit(front, width, edge, left),
                  abs((left ? now.minX : now.maxX) - edge) <= 1,
                  abs(now.width - width) <= 1 || now.width != old.width else { return failed }
        }
        return ExecOutcome(ok: true, via: "ax-window", postedAt: t)
    }
}
