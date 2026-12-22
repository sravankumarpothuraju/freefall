import ApplicationServices
import CoreGraphics
import FreefallCore

/// `press control+fn+left` and `press control+fn+right`: macOS's shortcuts
/// that give the front window half of the screen.
enum ScreenHalf: Equatable {
    case left, right

    init?(keys: [String]) {
        switch Set(keys.map { Keys.normalize($0) ?? $0.lowercased() }) {
        case ["control", "fn", "left"]: self = .left
        case ["control", "fn", "right"]: self = .right
        default: return nil
        }
    }

    func frame(in area: CGRect) -> CGRect {
        let half = (area.width / 2).rounded(.down)
        return CGRect(x: self == .left ? area.minX : area.maxX - half, y: area.minY, width: half, height: area.height)
    }
}

/// What placing a window needs. `AXNode` is the real one.
protocol PlacedWindow {
    var frame: CGRect? { get }
    func move(_ to: CGPoint)
    func resize(_ to: CGSize)
}

extension AXNode: PlacedWindow {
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
