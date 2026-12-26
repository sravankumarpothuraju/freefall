import AppKit
import SwiftUI
import Testing

@testable import FreefallClient

/// Draws the companion's states to PNG files, only when FREEFALL_UI_SHOTS
/// names a folder. Nothing goes on the screen.
@MainActor @Suite struct OverlayLooksTests {
    static let long = "Menu File > Move to Trash in Finder: ideas.txt and 3 more?"
    static let folder = ProcessInfo.processInfo.environment["FREEFALL_UI_SHOTS"]

    static func shot(_ name: String, dark: Bool = false, size: CGSize = CGSize(width: 640, height: 300), tip: CGPoint, _ set: (BuddyModel) -> Void) {
        guard let folder else { return }
        let m = BuddyModel()
        m.followPointer = false
        m.fly(to: tip)
        let t = BuddyModel.now
        set(m)
        // Land the flight, then stand still.
        for i in 1...30 { m.advance(pointer: tip, now: t + Double(i) * 0.1) }
        let view = OverlayRootView(model: m, origin: .zero, size: size)
            .background(dark ? Color(white: 0.16) : Color(white: 0.92))
        let host = NSHostingView(rootView: view)
        host.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        host.frame = CGRect(origin: .zero, size: size)
        host.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.4))
        guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { return }
        host.cacheDisplay(in: host.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: folder).appendingPathComponent(name + ".png"))
    }

    @Test(.enabled(if: folder != nil)) func draw() {
        let mid = CGPoint(x: 300, y: 130)
        Self.shot("question-long", tip: mid) { $0.requestConfirm(id: "a", summary: Self.long, countdown: 30) }
        Self.shot("question-long-dark", dark: true, tip: mid) { $0.requestConfirm(id: "a", summary: Self.long, countdown: 30) }
        Self.shot("question-corner", tip: CGPoint(x: 600, y: 270)) { $0.requestConfirm(id: "a", summary: Self.long, countdown: 30) }
        Self.shot("question-who", tip: mid) { $0.requestConfirm(id: "a", summary: "save the file", countdown: 15, who: true) }
        Self.shot("answer-and-pill", tip: mid) {
            $0.showError("The model refused the key")
            $0.say("The key for the model did not work. Re-enter the key in Settings > Models. Then ask again, and Freefall will do the task.")
        }
        Self.shot("working", tip: mid) { $0.setLabel("Working", detail: "Typing in the Search field of Notes") }
        Self.shot("top-corner", tip: CGPoint(x: 20, y: 6)) {
            $0.showError("Lost the connection")
            $0.say("The key for the model did not work. Re-enter the key in Settings > Models. Then ask again, and Freefall will do the task.")
        }
    }
}
