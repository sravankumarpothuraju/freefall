import AppKit
import Combine
import SwiftUI

/// Transparent panel covering one screen at screen-saver level. Click-through
/// everywhere except over a pill (stop, cancel, now): `OverlayController`
/// turns mouse events on only while the pointer is over one. Never activates
/// Freefall. `sharingType = .none` keeps it out of ScreenCaptureKit unless the
/// user lets the model see Freefall.
final class OverlayPanel: NSPanel {
    let displayID: CGDirectDisplayID

    init(screen: NSScreen, displayID: CGDirectDisplayID) {
        self.displayID = displayID
        super.init(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        level = .screenSaver
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        ignoresMouseEvents = true
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        becomesKeyOnlyIfNeeded = true
        collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        sharingType = .none
        setFrame(screen.frame, display: false)
    }
    /// Drive mode lets clicks through this window only while it ignores mouse events.
    override var ignoresMouseEvents: Bool {
        didSet { OwnWindows.set(windowNumber, ignoresMouseEvents: ignoresMouseEvents) }
    }
    override var canBecomeKey: Bool { true }  // Esc on the confirmation pill
    override var canBecomeMain: Bool { false }

    /// Input Freefall posted itself never reaches the pill: the agent cannot
    /// answer its own question.
    override func sendEvent(_ event: NSEvent) {
        if Self.dropsInjected(event.type, event.cgEvent) { return }
        super.sendEvent(event)
    }

    static let inputTypes: Set<NSEvent.EventType> = [
        .keyDown, .keyUp, .flagsChanged, .leftMouseDown, .leftMouseUp, .rightMouseDown, .rightMouseUp,
        .otherMouseDown, .otherMouseUp,
    ]

    static func dropsInjected(_ type: NSEvent.EventType, _ event: CGEvent?) -> Bool {
        inputTypes.contains(type) && InjectedInput.isOurs(event)
    }
}

struct PillFrameKey: PreferenceKey {
    static var defaultValue: CGRect = .null
    static func reduce(value: inout CGRect, nextValue: () -> CGRect) {
        let n = nextValue()
        if !n.isNull { value = n }
    }
}

/// Everything drawn on one screen: ink, trail, ripple, buddy, bubble, pill.
struct OverlayRootView: View {
    @ObservedObject var model: BuddyModel
    /// Quartz origin of this screen (global points, top-left).
    let origin: CGPoint
    let size: CGSize

    func local(_ p: CGPoint) -> CGPoint { CGPoint(x: p.x - origin.x, y: p.y - origin.y) }

    var body: some View {
        let pose = model.pose
        let tip = local(pose.tip)
        let center = CGPoint(x: tip.x + Theme.Buddy.tipToCenter.width, y: tip.y + Theme.Buddy.tipToCenter.height)
        let onThisScreen = CGRect(origin: .zero, size: size).insetBy(dx: -60, dy: -60).contains(tip)
        ZStack(alignment: .topLeading) {
            Color.clear
            if !model.ink.isEmpty { InkLayer(inks: model.ink, origin: origin, time: pose.time) }
            if !pose.trail.isEmpty && !Theme.Motion.reduce {
                Canvas { ctx, _ in
                    for d in pose.trail {
                        let p = local(d.point)
                        ctx.fill(Path(ellipseIn: CGRect(x: p.x - d.size / 2, y: p.y - d.size / 2, width: d.size, height: d.size)),
                                 with: .color(Theme.Palette.canopy.opacity(d.alpha)))
                    }
                }
                .allowsHitTesting(false)
            }
            if let r = model.ripple {
                let k = max(0, (pose.time - r.time) / 0.6)
                Circle().stroke(Theme.Palette.canopy, lineWidth: 2)
                    .frame(width: 26, height: 26)
                    .scaleEffect(0.4 + 1.2 * k)
                    .opacity(max(0, 0.7 * (1 - k)))
                    .position(local(r.point))
                    .allowsHitTesting(false)
            }
            // A question shows even with the companion hidden: unseen, it
            // would only time out.
            if (model.visible || model.confirm != nil) && onThisScreen {
                BuddyView(state: model.confirm?.listening == true ? .listening : model.state, micLevel: model.micLevel, time: pose.time, breath: pose.breath,
                          burst: model.burstStart.map { pose.time - $0 })
                    .scaleEffect(pose.scale, anchor: UnitPoint(x: 16 / 28, y: 16 / 28))
                    .rotationEffect(.degrees(pose.tilt), anchor: UnitPoint(x: 16 / 28, y: 16 / 28))
                    .position(x: tip.x - 3 + 14 + pose.shake, y: tip.y - 3 + 14)
                    .allowsHitTesting(false)
                let pillShows = model.confirm != nil || (model.state != .idle && !model.labelText.isEmpty)
                let spot = CompanionPlaces.bubble(body: center, pill: pillShows, screen: size)
                CompanionLayout(center: center, spot: spot) {
                    // Pill first: the bubble may have to go below it.
                    ZStack { PillContent(model: model, time: pose.time) }
                        .background(GeometryReader { g in
                            Color.clear.preference(key: PillFrameKey.self, value: g.frame(in: .named("overlay")))
                        })
                    ZStack {
                        if let b = model.bubble {
                            SpeechBubble(bubble: b, time: pose.time, tailOnLeft: spot.right, tail: spot.tail)
                                .allowsHitTesting(false)
                        }
                    }
                }
            }
        }
        .coordinateSpace(name: "overlay")
        .frame(width: size.width, height: size.height)
        .onPreferenceChange(PillFrameKey.self) { r in
            model.pillRect = r.isNull ? nil : r.offsetBy(dx: origin.x, dy: origin.y)
        }
        .accessibilityHidden(model.confirm == nil)
    }
}

/// Where the pill and the bubble go. Both stay on the screen, and never over
/// each other. Points are local to the screen, top-left origin.
enum CompanionPlaces {
    static let margin: CGFloat = 8
    /// The tallest bubble (seven lines).
    static let bubbleHeight: CGFloat = 140
    static let bubbleWidth: CGFloat = 244

    struct Bubble: Equatable {
        var right: Bool  // on the right of the companion
        var tail: BubbleShape.Tail
    }

    /// Under the companion; above it when the screen ends first.
    static func pill(body: CGPoint, size: CGSize, screen: CGSize) -> CGRect {
        guard size.width > 0, size.height > 0 else { return CGRect(origin: body, size: .zero) }
        let x = min(max(margin, body.x - size.width / 2), max(margin, screen.width - size.width - margin))
        let under = body.y + Theme.Buddy.pillGap
        let over = body.y - Theme.Buddy.pillGap - size.height
        let y = under + size.height + margin <= screen.height ? under : max(margin, over)
        return CGRect(x: x, y: y, width: size.width, height: size.height)
    }

    /// Beside the companion, growing up. Near the top it grows down, or goes
    /// under the pill when one is there.
    static func bubble(body: CGPoint, pill: Bool, screen: CGSize) -> Bubble {
        let right = body.x + 24 + 240 <= screen.width
        let fitsAbove = body.y + BubbleShape.tailInset - bubbleHeight >= margin
        return Bubble(right: right, tail: fitsAbove ? .bottom : pill ? .none : .top)
    }

    static func bubbleFrame(body: CGPoint, size: CGSize, spot: Bubble, pill: CGRect, screen: CGSize) -> CGRect {
        var x = spot.right ? body.x + 16 : body.x - 16 - size.width
        var y: CGFloat
        switch spot.tail {
        case .bottom:
            y = body.y - size.height / 2
            if size.height > 2 * BubbleShape.tailInset { y = body.y + BubbleShape.tailInset - size.height }
            // The pill had to go above the companion: the bubble goes above the pill.
            if pill.height > 0, pill.midY < body.y { y = min(y, pill.minY - margin - size.height) }
        case .top:
            y = body.y - min(size.height / 2, BubbleShape.tailInset)
        case .none:
            y = max(pill.maxY, body.y + Theme.Buddy.pillGap) + margin
        }
        x = min(max(margin, x), max(margin, screen.width - size.width - margin))
        y = min(max(margin, y), max(margin, screen.height - size.height - margin))
        return CGRect(origin: CGPoint(x: x, y: y), size: size)
    }
}

/// Places the pill (first subview) and the bubble (second) with `CompanionPlaces`.
struct CompanionLayout: Layout {
    let center: CGPoint
    let spot: CompanionPlaces.Bubble

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        proposal.replacingUnspecifiedDimensions()
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard subviews.count == 2 else { return }
        let pill = CompanionPlaces.pill(body: center, size: subviews[0].sizeThatFits(.unspecified), screen: bounds.size)
        let wide = ProposedViewSize(width: CompanionPlaces.bubbleWidth, height: nil)
        let bubble = CompanionPlaces.bubbleFrame(body: center, size: subviews[1].sizeThatFits(wide), spot: spot, pill: pill, screen: bounds.size)
        subviews[0].place(at: CGPoint(x: bounds.minX + pill.minX, y: bounds.minY + pill.minY), proposal: .unspecified)
        subviews[1].place(at: CGPoint(x: bounds.minX + bubble.minX, y: bounds.minY + bubble.minY), proposal: wide)
    }
}

/// All ink on one screen, drawn in one canvas. Shapes are clipped to their
/// `clip` rects (the target app's windows); labels are not, so a label next
/// to a window edge stays readable.
struct InkLayer: View {
    let inks: [BuddyModel.Ink]
    let origin: CGPoint
    let time: Double

    var body: some View {
        Canvas { ctx, size in
            for ink in inks {
                var c = ctx
                c.opacity = ink.opacity(at: time)
                let r = ink.rect.offsetBy(dx: -origin.x, dy: -origin.y)
                if let clip = ink.clip, ink.shape != "label" {
                    var p = Path()
                    for w in clip { p.addRect(w.offsetBy(dx: -origin.x, dy: -origin.y)) }
                    c.clip(to: p)
                }
                switch ink.shape {
                case "circle":
                    c.stroke(Path(ellipseIn: r), with: .color(ink.color), lineWidth: 3)
                case "highlight":
                    let p = Path(roundedRect: r.insetBy(dx: -3, dy: -3), cornerRadius: 6)
                    c.fill(p, with: .color(ink.color.opacity(0.14)))
                    c.stroke(p, with: .color(ink.color), lineWidth: 2.5)
                case "arrow":
                    guard let e = ink.end else { continue }
                    Self.arrow(&c, from: r.origin, to: CGPoint(x: e.x - origin.x, y: e.y - origin.y), color: ink.color)
                case "label":
                    Self.label(&c, ink.text ?? "", near: r, size: size, color: ink.color)
                case "text":
                    c.draw(c.resolve(Text(ink.text ?? "").font(Theme.Typography.headline).foregroundColor(ink.color)),
                           at: CGPoint(x: r.midX, y: r.midY))
                default:  // rect (inspect)
                    c.stroke(Path(roundedRect: r, cornerRadius: 6), with: .color(ink.color),
                             style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
                }
            }
        }
        .allowsHitTesting(false)
    }

    static func arrow(_ c: inout GraphicsContext, from a: CGPoint, to b: CGPoint, color: Color) {
        let angle = atan2(b.y - a.y, b.x - a.x), head: CGFloat = 14
        var line = Path()
        line.move(to: a)
        line.addLine(to: CGPoint(x: b.x - cos(angle) * head * 0.6, y: b.y - sin(angle) * head * 0.6))
        c.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 3, lineCap: .round))
        var tip = Path()
        tip.move(to: b)
        tip.addLine(to: CGPoint(x: b.x - cos(angle - .pi / 7) * head, y: b.y - sin(angle - .pi / 7) * head))
        tip.addLine(to: CGPoint(x: b.x - cos(angle + .pi / 7) * head, y: b.y - sin(angle + .pi / 7) * head))
        tip.closeSubpath()
        c.fill(tip, with: .color(color))
    }

    /// A bubble below the target (above it near the bottom edge), kept on screen.
    static func label(_ c: inout GraphicsContext, _ text: String, near r: CGRect, size: CGSize, color: Color) {
        guard !text.isEmpty else { return }
        let t = c.resolve(Text(text).font(Theme.Typography.headline).foregroundColor(.white))
        let m = t.measure(in: CGSize(width: 280, height: 60))
        let w = m.width + 20, h = m.height + 10
        let below = r.maxY + 10 + h < size.height
        let x = min(max(8, r.midX - w / 2), size.width - w - 8)
        let y = below ? r.maxY + 10 : r.minY - 10 - h
        let box = CGRect(x: x, y: y, width: w, height: h)
        c.fill(Path(roundedRect: box, cornerRadius: h / 2), with: .color(color))
        c.draw(t, in: box.insetBy(dx: 10, dy: 5))
    }
}

/// Confirmation pill when a confirm is pending, else the label pill.
struct PillContent: View {
    @ObservedObject var model: BuddyModel
    let time: Double
    var body: some View {
        Group {
            if let c = model.confirm {
                ConfirmPill(summary: c.summary, remaining: c.remaining(at: time),
                            total: c.total, hovering: c.hoverStart != nil, who: c.who, listening: c.listening,
                            onApprove: { model.answerConfirm(true, source: $0) }, onCancel: { model.answerConfirm(false, source: .click) })
                    .onHover { model.hoverConfirm($0) }
            } else if model.state != .idle && !model.labelText.isEmpty {
                LabelPill(state: model.state, text: model.labelText, time: time, onStop: { model.onStop?() })
            }
        }
        .animation(Theme.Motion.snappy, value: model.state)
    }
}

/// Owns the overlay windows and steps the model at 60 Hz while something on
/// it moves. At rest no timer runs: the model, a drawing or the pointer wakes it.
public final class OverlayController {
    public let model: BuddyModel
    /// The drawing layer: shapes, ink and the answer card (DrawOverlay.swift).
    public let drawing = DrawOverlayController()
    var panels: [OverlayPanel] = []
    var timer: Timer?
    var observer: NSObjectProtocol?
    private var shown = false
    private var changes: [AnyCancellable] = []
    private var pointerMonitors: [Any] = []

    public init(model: BuddyModel = BuddyModel()) {
        self.model = model
    }

    public func show() {
        drawing.show()
        rebuild()
        shown = true
        model.wake = { [weak self] in self?.wake() }
        changes = [model.objectWillChange.sink { [weak self] in self?.wake() },
                   drawing.store.objectWillChange.sink { [weak self] in self?.wake() }]
        if pointerMonitors.isEmpty {
            let moves: NSEvent.EventTypeMask = [.mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged]
            pointerMonitors = [
                NSEvent.addGlobalMonitorForEvents(matching: moves) { [weak self] _ in self?.wake() },
                NSEvent.addLocalMonitorForEvents(matching: moves) { [weak self] e in self?.wake(); return e },
            ].compactMap { $0 }
        }
        wake()
        if observer == nil {
            observer = NotificationCenter.default.addObserver(
                forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
            ) { [weak self] _ in
                self?.drawing.rebuild()
                self?.rebuild()
                self?.wake()
            }
        }
    }

    /// Runs the frame timer until everything rests again.
    func wake() {
        guard Thread.isMainThread else {
            DispatchQueue.main.async { [weak self] in self?.wake() }
            return
        }
        guard shown, timer == nil else { return }
        let t = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] _ in self?.step() }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    public func hide() {
        shown = false
        changes = []
        model.wake = nil
        pointerMonitors.forEach { NSEvent.removeMonitor($0) }
        pointerMonitors = []
        timer?.invalidate()
        timer = nil
        panels.forEach { $0.orderOut(nil) }
        OwnWindows.setTakingClicks([])
        drawing.hide()
    }

    /// Let the model see Freefall: include the overlay in screen capture.
    public func setVisibleToCapture(_ on: Bool) {
        visibleToCapture = on
        panels.forEach { $0.sharingType = on ? .readOnly : .none }
    }

    /// True when the user lets the model see Freefall: then anything on the
    /// pill can reach the model through a frame.
    public private(set) var visibleToCapture = false

    /// Window numbers to exclude from capture by id (belt and braces).
    public var windowNumbers: [Int] { panels.map(\.windowNumber) }

    func rebuild() {
        for p in panels {
            p.orderOut(nil)
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: false)  // the number may go to another window of ours
        }
        panels = NSScreen.screens.map { screen in
            let id = (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? CGMainDisplayID()
            let p = OverlayPanel(screen: screen, displayID: id)
            let b = CGDisplayBounds(id)
            let host = NSHostingView(rootView: OverlayRootView(model: model, origin: b.origin, size: b.size))
            p.contentView = host
            p.orderFrontRegardless()
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: p.ignoresMouseEvents)
            return p
        }
    }

    func step() {
        let pointer = Displays.pointer
        model.advance(pointer: pointer)
        drawing.step(pointer: pointer, now: BuddyModel.now)  // `pose.time` stands still at rest
        // Clicks pass through except over a pill.
        let pill = model.pillRect?.insetBy(dx: -2, dy: -2)
        // The pill takes clicks once the pointer reaches it, so drive mode
        // treats it as a window on top even while the panel lets clicks through.
        OwnWindows.setTakingClicks(pill.map { [$0] } ?? [])
        let overPill = pill?.contains(pointer) ?? false
        for p in panels where p.ignoresMouseEvents == overPill {
            p.ignoresMouseEvents = !overPill
        }
        if drawing.store.items.isEmpty, model.resting(pointer: pointer) {
            timer?.invalidate()
            timer = nil
        }
    }
}
