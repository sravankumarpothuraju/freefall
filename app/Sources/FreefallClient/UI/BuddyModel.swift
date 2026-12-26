import AppKit
import Combine
import FreefallCore
import os
import QuartzCore
import SwiftUI

/// State of the companion and everything around it (label pill, bubble,
/// confirmation pill, ink). Positions are Quartz global points. Advanced at
/// 60 Hz by `OverlayController`; views read `pose` and the published fields.
public final class BuddyModel: ObservableObject {
    public struct Pose: Equatable {
        public var tip: CGPoint = .zero
        public var tilt: Double = 0
        public var scale: Double = 1
        public var breath: Double = 0  // 0...1
        public var trail: [TrailDot] = []
        public var shake: CGFloat = 0
        public var time: Double = 0
    }

    public struct TrailDot: Equatable, Identifiable {
        public var id: Int
        public var point: CGPoint
        public var size: CGFloat
        public var alpha: Double
    }

    public struct Bubble: Equatable {
        public enum Style: Equatable { case transcript, say }
        public var text: String
        public var style: Style
        public var start: Double
        /// Characters visible at `time` (type-on 22 ms per char, capped 0.9 s).
        public func visible(at time: Double) -> Int {
            guard style == .say, !Theme.Motion.reduce else { return text.count }
            let per = min(0.022, 0.9 / Double(max(1, text.count)))
            return min(text.count, max(0, Int((time - start) / per)))
        }
        /// Long enough to read: 3 s and a quarter second a word, 12 s at most.
        var fadeStart: Double {
            let words = Double(text.split(separator: " ").count)
            return start + min(0.9, 0.022 * Double(text.count)) + min(12, 3 + 0.25 * words)
        }
        public func expired(at time: Double) -> Bool {
            guard style == .say else { return false }  // `advance` takes an old transcript away
            return time > fadeStart + Theme.Duration.slow
        }
        public func opacity(at time: Double) -> Double {
            guard style == .say else { return 1 }
            return time < fadeStart ? 1 : max(0, 1 - (time - fadeStart) / Theme.Duration.slow)
        }
    }

    public struct Confirm: Equatable {
        public var id: String
        public var summary: String
        public var total: Double
        public var start: Double
        public var voice = false
        public var who = false  // "Was that you?", not an action
        public var listening = false
        public var recording: String?
        var recordingSince: Double = 0
        var holdStart: Double?
        var held = false

        func acceptsVoice(at time: Double) -> Bool {
            voice && time - start >= BuddyModel.approveSettle && remaining(at: time) > 0
        }

        public var pausedFor: Double = 0
        public var hoverStart: Double?
        public func remaining(at time: Double) -> Double {
            let paused = pausedFor + (holdStart.map { min(3, time - $0) } ?? 0) + (hoverStart.map { time - $0 } ?? 0)
            return max(0, total - (time - start - paused))
        }
    }

    /// A drawing on the overlay. Shapes: circle, rect (inspect), highlight,
    /// arrow (from `rect.origin` to `end`), label (a bubble next to `rect`),
    /// text. Fades out over its last `fade` seconds.
    public struct Ink: Identifiable, Equatable {
        public var id = UUID()
        public var shape: String
        public var rect: CGRect  // global points
        public var color: Color
        public var until: Double
        public var text: String?
        /// Arrow head, global points.
        public var end: CGPoint?
        /// Draw only inside these rects (the target app's windows, global
        /// points); nil draws anywhere.
        public var clip: [CGRect]?
        public var fade: Double = 0.8

        public func opacity(at t: Double) -> Double {
            guard fade > 0 else { return t < until ? 1 : 0 }
            return max(0, min(1, (until - t) / fade))
        }
    }

    /// How long Guide ink and points stay up (seconds), fading at the end.
    public static let guideInkSeconds = 6.0

    @Published public var state: BuddyState = .idle
    @Published public var labelText: String = ""
    @Published public private(set) var pose = Pose()
    @Published public var bubble: Bubble?
    public var voiceWindow: ((String?) -> Bool)?
    public var replyMuted: () -> Bool = { false }
    public var canHearAnswer: () -> Bool = { false }
    @Published public var confirm: Confirm? {
        didSet {
            if confirm == nil && oldValue?.voice == true { _ = voiceWindow?(nil) }
        }
    }
    @Published public var micLevel: Double = 0
    @Published public var ink: [Ink] = []
    @Published public var visible = true
    @Published public private(set) var burstStart: Double?
    @Published public private(set) var ripple: (point: CGPoint, time: Double)? {
        didSet {}
    }

    public var followPointer = true { didSet { wake?() } }
    /// Something is about to move: the overlay starts its frame timer again.
    var wake: (() -> Void)?
    /// Global frame of the visible pill (for click routing), set by the view.
    public var pillRect: CGRect? { didSet { if pillRect != oldValue { wake?() } } }
    public var onStop: (() -> Void)?
    public var onConfirm: ((String, Bool) -> Void)?

    var flight: Flight? { didSet { if flight != nil { wake?() } } }
    var landing: [(Double, () -> Void)] = []
    var velocity = CGPoint.zero
    var lastAdvance: Double = 0
    var lastStateChange: Double = 0
    var errorStart: Double?
    var stateReset: Double?
    var rawLevel: Double = 0 { didSet { if rawLevel != oldValue { wake?() } } }

    public init() {
        let p = Displays.pointer
        pose.tip = CGPoint(x: p.x + Theme.Buddy.restOffset.width, y: p.y + Theme.Buddy.restOffset.height)
    }

    public static var now: Double { CACurrentMediaTime() }

    // MARK: - Commands from the session

    public func setLabel(_ label: String, detail: String? = nil) {
        let s = BuddyState(label: label)
        set(state: s, text: s == .working ? CompanionNotice.fit(detail ?? label) : s.word)
    }

    public func set(state s: BuddyState, text: String? = nil) {
        let changed = s != state
        let news = changed || (s == .error && labelText != text)
        state = s
        labelText = text ?? s.word
        if changed { lastStateChange = Self.now }
        // The question speaks for itself (`requestConfirm`).
        if news, s != .waiting { Announcer.shared.announce(Self.spoken(s, labelText), high: s == .error) }
        errorStart = s == .error ? Self.now : nil
        if s == .done { burstStart = Self.now }
        stateReset = Self.staysFor(s).map { Self.now + $0 }
        if s != .waiting, let c = confirm {
            // Never drop a pending confirmation silently: the brain is blocked
            // on the reply. Leaving the waiting state answers no.
            Self.confirmLog.notice("approval withdrawn: the app went to \(String(describing: s), privacy: .public)")
            confirm = nil
            cancelPreview()  // the previewed line will not run
            onConfirm?(c.id, false)
        }
    }

    /// How long a final word stays on the pill: a problem longer than "Done",
    /// so it can be read. Nil: it stays until something else happens.
    static func staysFor(_ s: BuddyState) -> Double? {
        switch s {
        case .error: return 6
        case .done, .paused: return 4  // nothing resumes after a stop: it does not stay up
        default: return nil
        }
    }

    static let noAnswer = "No answer, so I did not do it. Ask again when you are ready."

    /// What VoiceOver says for a new state.
    static func spoken(_ s: BuddyState, _ text: String) -> String {
        text.isEmpty ? "Freefall is ready" : "Freefall: \(text)"
    }

    /// The question in plain words: what will happen, how to answer, and that
    /// no answer means no.
    static func spokenQuestion(_ c: Confirm) -> String {
        "\(ConfirmPill.question(c.summary, who: c.who)) Say or press yes or no. No answer in \(Int(c.total)) seconds means no."
    }

    /// A few plain words on the pill: 40 characters at most, never cut mid-word.
    public func showError(_ text: String) { set(state: .error, text: CompanionNotice.fit(text)) }

    /// About the screen, not the task: it must not take a question away, which
    /// would answer it "no".
    public func showNotice(_ text: String) {
        if confirm == nil { showError(text) }
    }

    public func say(_ text: String) {
        bubble = Bubble(text: text, style: .say, start: Self.now)
        Announcer.shared.announce(text, high: true)  // the bubble itself is not in the accessibility tree
    }
    public func transcript(_ text: String) { bubble = Bubble(text: text, style: .transcript, start: Self.now) }

    /// Who answered the confirmation pill; logged with every approval.
    public enum ConfirmSource: String, Sendable {
        case click, key, voice
        case accessibility = "accessibility action"
        case program  // Freefall itself: a time-out, a state change, a demo
    }

    /// No approval counts in the first `approveSettle` seconds of a pill: an
    /// input already on its way (a Return from the agent's typed line, a
    /// click near where the pill appears) cannot press it.
    public static let approveSettle = 0.5
    private static let confirmLog = Logger(subsystem: "ai.freefall.app", category: "approval")
    var clock: () -> Double = { BuddyModel.now }
    /// Why the input being handled now cannot be the user's (it was posted
    /// by Freefall, or the executor is acting), or nil.
    var injectedReason: (ConfirmSource) -> String? = { BuddyModel.liveInjectedReason($0) }
    /// Local log lines (approvals and ignored approvals, with their source).
    public var onLog: ((String) -> Void)?

    /// `currentEvent` stays the last event the app saw, also from the overlay's
    /// mouse monitor. A move presses nothing, and a spoken answer is no event:
    /// the pointer Freefall had moved made every later spoken yes count for
    /// nothing (Dec 26 voice test).
    static func liveInjectedReason(_ source: ConfirmSource, event: @autoclosure () -> NSEvent? = (NSApp as NSApplication?)?.currentEvent) -> String? {
        if source != .voice, let e = event(), e.type != .mouseMoved, InjectedInput.isOurs(e.cgEvent) {
            return "the event was posted by Freefall"
        }
        return InjectedInput.shared.posting ? "Freefall was posting input" : nil
    }

    /// Why this approval does not count, or nil.
    static func approvalRefusal(sinceShown: Double, injected: String?) -> String? {
        if sinceShown < approveSettle { return "it came less than \(approveSettle) s after the pill appeared" }
        return injected
    }

    public func requestConfirm(id: String, summary: String, countdown: Double, voice: Bool = false, who: Bool = false) {
        if confirm != nil { answerConfirm(false) }
        confirm = Confirm(id: id, summary: summary, total: max(1, countdown), start: clock(), voice: voice && canHearAnswer(), who: who)
        set(state: .waiting, text: "Waiting for you")
        if let c = confirm { Announcer.shared.announce(Self.spokenQuestion(c), high: true) }
    }

    public func disableVoice() {
        guard var c = confirm, c.voice else { return }
        if let start = c.holdStart { c.pausedFor += min(3, clock() - start) }
        c.holdStart = nil
        c.recording = nil
        c.voice = false
        c.listening = false
        confirm = c
        _ = voiceWindow?(nil)
    }

    /// An answer the brain said nothing about for this long is lost: the next one counts.
    static let answerLost = 8.0

    public func transcribing(_ id: String) -> String? {
        guard var c = confirm, c.id == id, c.listening, c.acceptsVoice(at: clock()),
              c.recording == nil || clock() - c.recordingSince >= Self.answerLost else { return nil }
        c.recording = UUID().uuidString
        c.recordingSince = clock()
        if !c.held {
            c.held = true
            c.holdStart = clock()
        }
        confirm = c
        return c.recording
    }

    func heard(_ h: ConfirmHeard) {
        let now = clock()
        if let c = confirm, c.who, c.id == h.confirm_id, h.verdict == "no" { return answerConfirm(false) }
        guard var c = confirm, c.id == h.confirm_id, c.recording != nil, c.recording == h.recording,
              c.acceptsVoice(at: now), canHearAnswer() else { return }
        if let start = c.holdStart { c.pausedFor += min(3, now - start) }
        c.holdStart = nil
        c.recording = nil
        confirm = c
        guard !replyMuted() else { return }
        // Anything else: the pill already says "Say yes or no" and keeps listening.
        if h.verdict == "yes" || h.verdict == "no" { answerConfirm(h.verdict == "yes", source: .voice) }
    }

    /// A "no" always counts. A "yes" counts only from the user: never in the
    /// first `approveSettle` seconds, never from input Freefall posted.
    public func answerConfirm(_ approved: Bool, source: ConfirmSource = .program) {
        guard let c = confirm else { return }
        if source == .voice && !c.acceptsVoice(at: clock()) { return }
        if approved {
            if let why = Self.approvalRefusal(sinceShown: clock() - c.start, injected: injectedReason(source)) {
                onLog?("confirmation \(c.id): approval by \(source.rawValue) ignored: \(why)")
                Self.confirmLog.notice("approval by \(source.rawValue, privacy: .public) ignored: \(why, privacy: .public)")
                return
            }
            onLog?("confirmation \(c.id) approved (\(source.rawValue))")
        }
        // How it was answered and after how long, never what was asked or said.
        Self.confirmLog.notice("approval \(approved ? "yes" : "no", privacy: .public) by \(source.rawValue, privacy: .public) after \(self.clock() - c.start, format: .fixed(precision: 1), privacy: .public) s, voice \(c.voice, privacy: .public)")
        confirm = nil
        if !approved { cancelPreview() }  // declined or timed out: the previewed line will not run
        onConfirm?(c.id, approved)
        set(state: approved ? .working : .idle)
    }

    public func hoverConfirm(_ inside: Bool) {
        guard var c = confirm, !c.voice else { return }
        let t = Self.now
        if inside, c.hoverStart == nil { c.hoverStart = t }
        if !inside, let h = c.hoverStart { c.pausedFor += t - h; c.hoverStart = nil }
        confirm = c
    }

    public func setMicLevel(_ level: Double) { rawLevel = min(1, max(0, level)) }

    public func draw(_ i: Ink) {
        ink.append(i)
        if ink.count > 24 { ink.removeFirst(ink.count - 24) }
    }

    /// `clear`, and Esc: every drawing goes at once.
    public func clearInk() {
        if !ink.isEmpty { ink.removeAll() }
        holdUntil = nil
        tracePath = nil
    }

    /// While set and in the future, the companion stays where it landed
    /// instead of following the pointer (a Guide point).
    public private(set) var holdUntil: Double?

    /// Guide: fly to a target and stay there for `hold` seconds. The user's
    /// real pointer never moves: only the overlay does.
    public func point(to target: CGPoint, hold: Double = BuddyModel.guideInkSeconds) {
        fly(to: target)
        holdUntil = Self.now + hold + (flight?.duration ?? 0)
    }

    /// The current flight (or where it parked) is a gate preview: nothing was
    /// clicked, so it lands with no ripple and `cancelPreview` takes it back.
    public private(set) var previewing = false
    /// Whether the current flight ends with a click ripple.
    var flightRipples = true

    /// The gate is deciding a line that acts at `target`: fly there now, as
    /// feedback only. No ripple on landing; the line itself, if it comes,
    /// flies again with the normal `fly(to:)`.
    public func preview(to target: CGPoint) {
        fly(to: target)
        flightRipples = false
        previewing = true
    }

    /// The previewed line will not run (blocked, declined, timed out, stopped,
    /// or dropped by the brain): end the flight and go back to the pointer,
    /// instead of staying parked on a target nothing acts on. No ripple.
    public func cancelPreview(pointer: CGPoint = Displays.pointer) {
        guard previewing else { return }
        previewing = false
        holdUntil = nil
        let home = CGPoint(x: pointer.x + Theme.Buddy.restOffset.width, y: pointer.y + Theme.Buddy.restOffset.height)
        var p = pose
        p.trail = []
        p.tilt = 0
        p.scale = 1
        if Theme.Motion.reduce {
            p.tip = home
            flight = nil
        } else {
            flight = Flight.plan(from: p.tip, to: home, at: Self.now)
        }
        pose = p
        flightRipples = false
    }

    /// Fly the tip to a global point; `then` runs 50 ms after landing (the click).
    public func fly(to target: CGPoint, then: (() -> Void)? = nil) {
        let t = Self.now
        holdUntil = nil
        previewing = false
        flightRipples = true
        if Theme.Motion.reduce {
            pose.tip = target
            flight = nil
            if let then { landing.append((t + 0.15, then)) }
            return
        }
        flight = Flight.plan(from: pose.tip, to: target, at: t)
        if let then, let f = flight { landing.append((f.startTime + f.duration + 0.05, then)) }
    }

    /// Ink: fly to the start of `points`, then move along them for `duration`
    /// seconds, like a hand holding the pen. Returns when the ink starts
    /// (seconds from now). Reduce Motion: no flight, no trace, 0.
    @discardableResult
    public func trace(_ points: [CGPoint], duration: Double) -> Double {
        guard let first = points.first, !Theme.Motion.reduce else { return 0 }
        fly(to: first)
        let t = Self.now
        let begin = (flight.map { $0.startTime + $0.duration } ?? t) + 0.05
        tracePath = (points, begin, duration)
        holdUntil = begin + duration + 1.5
        return begin - t
    }

    var tracePath: (points: [CGPoint], start: Double, duration: Double)?

    /// Async variant for the executor: returns once the Drop has landed.
    public func flyAndLand(to target: CGPoint) async {
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            DispatchQueue.main.async { self.fly(to: target) { c.resume() } }
        }
    }

    public func clickRipple(at p: CGPoint) { ripple = (p, Self.now) }

    // MARK: - Frame step

    /// Nothing on the overlay moves or counts down, so no frame is needed
    /// until something is shown or the pointer moves. Drawing the screen-wide
    /// overlay 60 times a second all day kept the Mac hot.
    func resting(pointer: CGPoint, now t: Double = BuddyModel.now) -> Bool {
        guard state == .idle || state == .paused, confirm == nil, bubble == nil, flight == nil, tracePath == nil,
              landing.isEmpty, ink.isEmpty, ripple == nil, burstStart == nil, stateReset == nil, holdUntil == nil,
              rawLevel == 0, micLevel < 0.01, lastAdvance > 0 else { return false }
        guard visible, followPointer else { return true }
        let away = hypot(pointer.x + Theme.Buddy.restOffset.width - pose.tip.x, pointer.y + Theme.Buddy.restOffset.height - pose.tip.y)
        return away < 0.5 && hypot(velocity.x, velocity.y) < 2
    }

    public func advance(pointer: CGPoint, now t: Double = BuddyModel.now) {
        let dt = lastAdvance == 0 ? 1.0 / 60 : min(0.05, t - lastAdvance)
        lastAdvance = t
        var p = pose
        p.time = t
        // mic level: 40 ms attack, 180 ms release
        let tau = rawLevel > micLevel ? 0.04 : 0.18
        let lv = micLevel + (rawLevel - micLevel) * (1 - exp(-dt / tau))
        if abs(lv - micLevel) > 0.002 { micLevel = lv } else if rawLevel == 0, micLevel != 0 { micLevel = 0 }  // or it never rests

        if let tr = tracePath, t >= tr.start, flight.map({ $0.finished(at: t) }) ?? true {
            flight = nil  // landed on the pen's start
            let done = t >= tr.start + tr.duration
            p.tip = (done ? tr.points.last : Polyline.point(tr.points, at: (t - tr.start) / max(tr.duration, 0.01))) ?? p.tip
            p.trail = []
            p.tilt = 0
            p.scale = 1
            if done { tracePath = nil }
        } else if let f = flight {
            let pz = f.pose(at: t)
            p.tip = pz.point
            p.tilt = pz.tilt
            p.scale = pz.scale
            p.trail = f.trail(at: t).enumerated().map { TrailDot(id: $0.offset, point: $0.element.0, size: $0.element.1, alpha: $0.element.2) }
            if f.finished(at: t) {
                flight = nil
                p.trail = []
                p.tilt = 0
                p.scale = 1
                if flightRipples { clickRipple(at: f.end) }
            }
        } else if followPointer && state != .working && state != .waiting && !(holdUntil.map { t < $0 } ?? false) {
            // Critically-damped-ish spring toward pointer + rest offset.
            let target = CGPoint(x: pointer.x + Theme.Buddy.restOffset.width, y: pointer.y + Theme.Buddy.restOffset.height)
            let k = 120.0, damp = 2 * sqrt(k) * 0.72
            let ax = k * (target.x - p.tip.x) - damp * velocity.x
            let ay = k * (target.y - p.tip.y) - damp * velocity.y
            velocity = CGPoint(x: velocity.x + ax * dt, y: velocity.y + ay * dt)
            p.tip = CGPoint(x: p.tip.x + velocity.x * dt, y: p.tip.y + velocity.y * dt)
            if hypot(target.x - p.tip.x, target.y - p.tip.y) < 0.1, hypot(velocity.x, velocity.y) < 2 {
                p.tip = target  // at rest: nothing more to draw
                velocity = .zero
            }
            p.trail = []
        }
        // landing callbacks
        if !landing.isEmpty {
            let due = landing.filter { $0.0 <= t }
            landing.removeAll { $0.0 <= t }
            due.forEach { $0.1() }
        }
        // breathing 2 s after the last state change, while it does something
        if !Theme.Motion.reduce, flight == nil, state != .idle, state != .paused, t - lastStateChange > 2 {
            p.breath = (1 - cos(2 * .pi * (t - lastStateChange - 2) / Theme.Buddy.breathPeriod)) / 2
        } else {
            p.breath = 0
        }
        // error shake: 3 cycles, 6 pt, 0.4 s
        if let e = errorStart, t - e < 0.4, !Theme.Motion.reduce {
            p.shake = 6 * sin((t - e) / 0.4 * 3 * 2 * .pi) * (1 - (t - e) / 0.4)
        } else {
            p.shake = 0
        }
        if let r = stateReset, t > r { stateReset = nil; set(state: .idle, text: "") }
        if let b = bubble, b.expired(at: t) { bubble = nil }
        // Heard words with no work behind them do not stay up for good.
        if let b = bubble, b.style == .transcript, state == .idle, t - max(b.start, lastStateChange) > 5 { bubble = nil }
        if var c = confirm, c.voice, t - c.start >= Self.approveSettle {
            if !c.acceptsVoice(at: t) {
                _ = voiceWindow?(nil)
                c.voice = false
                c.listening = false
                confirm = c
            } else if !c.listening && canHearAnswer() && !replyMuted() {
                c.listening = voiceWindow?(c.id) == true
                c.voice = c.listening
                confirm = c
            }
        }
        if let c = confirm, c.remaining(at: t) <= 0 {  // time-out means no
            answerConfirm(false)
            if !c.who { say(Self.noAnswer) }  // the question does not just vanish
        }
        if ink.contains(where: { $0.until < t }) { ink.removeAll { $0.until < t } }
        if let h = holdUntil, t >= h { holdUntil = nil; velocity = .zero }
        if let r = ripple, t - r.time > 0.6 { ripple = nil }
        if let b = burstStart, t - b > 0.7 { burstStart = nil }
        // Every write to `pose` draws all screens again. At rest nothing
        // changes but the time, so nothing is written.
        var still = p
        still.time = pose.time
        if moving || still != pose { pose = p }
    }

    /// Something on screen changes with time by itself.
    var moving: Bool {
        state != .idle || bubble != nil || confirm != nil || flight != nil || tracePath != nil
            || !ink.isEmpty || ripple != nil || burstStart != nil
    }
}

/// VoiceOver announcements, throttled to one per 1.5 s (high priority skips the throttle).
public final class Announcer {
    public static let shared = Announcer()
    var last: Double = 0
    public func announce(_ text: String, high: Bool = false) {
        let t = CACurrentMediaTime()
        guard high || t - last > 1.5 else { return }
        last = t
        let priority: NSAccessibilityPriorityLevel = high ? .high : .medium
        NSAccessibility.post(element: NSApp as Any, notification: .announcementRequested,
                             userInfo: [.announcement: text, .priority: priority.rawValue])
    }
}
