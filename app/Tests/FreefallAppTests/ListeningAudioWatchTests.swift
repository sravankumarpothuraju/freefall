import AppKit
import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

private struct MicFailure: Error {}

private final class FakeMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    var startError: Error?
    private(set) var starts = 0
    private(set) var stops = 0

    func start() throws {
        starts += 1
        if let startError { throw startError }
    }

    func stop() { stops += 1 }

    func emit(_ data: Data = Data([0, 0])) { onChunk?(data) }
}

@MainActor
private func watchState(_ mic: FakeMic) -> AppState {
    KeychainStore.service = "ai.freefall.listening-watch-tests"
    let suite = "ai.freefall.app.listening-watch-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store, mic: mic)
    s.keyIsSaved = { _ in false }
    s.chatgptSignIn = .chatgpt
    s.agentAccounts = [.codex: .signedIn, .claude: .missing, .antigravity: .missing]
    s.speechModel = ""
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.voiceOn = true
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: true)))
    s.startAudioWatch = { _ in { } }  // no timer in tests: tests call the check directly
    s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
    s.recordReadiness = { _ in }
    s.session = ClientSession(config: SessionConfig())
    s.status = .connected
    return s
}

// MARK: - Pure watchdog

@Test func watchWarnsOnceAfterNoAudioAndRecoversWhenAudioReturns() {
    var watch = MicrophoneAudioWatch(timeout: 2)
    watch.start(now: 10)
    let beforeTimeout = watch.check(now: 11.9)
    #expect(!beforeTimeout)
    let first = watch.check(now: 12)
    #expect(first)
    let repeatTick = watch.check(now: 15)
    #expect(!repeatTick, "one warning per stall, not one per tick")
    let recovered = watch.pcm(now: 16)
    #expect(recovered, "audio ends the warned stall")
    let again = watch.pcm(now: 16.1)
    #expect(!again, "normal audio after recovery is not another recovery")
    let early = watch.check(now: 17.9)
    #expect(!early)
    let nextStall = watch.check(now: 18.1)
    #expect(nextStall, "a new stall warns again once")
}

@Test func watchIgnoresAudioAfterStopAndTracksQuietPCMAsAudio() {
    var watch = MicrophoneAudioWatch(timeout: 2)
    watch.start(now: 0)
    let quiet = watch.pcm(now: 1)
    #expect(!quiet, "silent PCM still counts: it is a callback")
    let quietTick = watch.check(now: 2.9)
    #expect(!quietTick)
    let stalled = watch.check(now: 3.0)
    #expect(stalled)
    watch.stop()
    let stopped = watch.check(now: 10)
    #expect(!stopped)
    let late = watch.pcm(now: 10.1)
    #expect(!late, "late PCM after stop is ignored")
    watch.start(now: 20)
    let freshTick = watch.check(now: 21.9)
    #expect(!freshTick)
    let stalledAgain = watch.check(now: 22)
    #expect(stalledAgain)
}

// MARK: - Push to talk

@MainActor @Test func pushToTalkWarnsWhenNoPCMArrivesAndClearsOnRecovery() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 100
    state.audioClock = { now }

    state.startListening()
    #expect(state.listening && mic.starts == 1)
    #expect(state.overlay.model.state == .listening)

    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    // Still stalled: no repeated warning.
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    // Silent PCM still counts and clears the warning back to Listening.
    mic.emit(Data(repeating: 0, count: 1920))
    #expect(state.overlay.model.state == .listening)
    now += 1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .listening)

    state.stopListening()
    #expect(!state.listening && mic.stops == 1)
    #expect(state.overlay.model.state == .thinking)
}

@MainActor @Test func shortPressStopsWithoutWarningAndLateCallbackIsIgnored() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 10
    state.audioClock = { now }

    state.startListening()
    let oldChunk = mic.onChunk
    now += 1
    state.stopListening()
    #expect(state.overlay.model.state == .thinking)

    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .thinking, "a stopped short press never warns")

    state.startListening()
    now += 0.5
    oldChunk?(Data([0, 0]))  // late callback from the earlier capture run
    now += 1.6  // 2.1 s since the new run started, with no new-run PCM
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)
    state.stopListening()
}

@MainActor @Test func failedMicStartDoesNotLeaveTheWatchRunning() {
    let mic = FakeMic()
    mic.startError = MicFailure()
    let state = watchState(mic)
    var now: TimeInterval = 0
    state.audioClock = { now }

    state.startListening()
    #expect(!state.listening)
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == "Microphone unavailable")

    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == "Microphone unavailable")
}

// MARK: - Live

@MainActor @Test func liveWarnsRecoversAndWarnsAgainOnANewStall() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 50
    state.audioClock = { now }

    state.setLive(true)
    #expect(state.live && mic.starts == 1)

    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    mic.emit(Data(repeating: 0, count: 1920))
    #expect(state.overlay.model.state == .listening)

    // The stream stalls again after recovering: warn once more.
    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)

    state.endLive(notify: false)
    #expect(!state.live && mic.stops == 1)
    #expect(state.overlay.model.state == .idle)
    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .idle, "ended Live never warns")
}

@MainActor @Test func modeChangeThatEndsLiveStopsTheWatch() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 100
    state.audioClock = { now }
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    state.ensureBrain = { _, done in done(.failed("The brain could not start.")) }

    state.setLive(true)
    #expect(state.live && mic.starts == 1)

    state.mode = .guide  // closes the session and reconnects; the brain fails
    #expect(!state.live && mic.stops == 1)

    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText != AppState.noAudioWarning)
}

// MARK: - A stall that goes on (review round 2)

/// The overlay's own 4 s error reset, run through its real code path.
@MainActor
private func runOverlayErrorReset(_ state: AppState) {
    state.overlay.model.advance(pointer: .zero, now: BuddyModel.now + 5)
}

@MainActor @Test func liveStaysWarnedThroughTheOverlayResetAndThenStops() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 100
    state.audioClock = { now }
    state.setLive(true)

    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    runOverlayErrorReset(state)
    #expect(state.overlay.model.state == .idle)  // the reset ran
    now += 0.25
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error, "the warning stays while the stall goes on")
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)
    #expect(state.live && mic.stops == 0)

    now = 100 + AppState.micStopAfter - 0.1
    state.checkMicrophoneAudio()
    #expect(state.live, "not stopped before micStopAfter")

    now = 100 + AppState.micStopAfter
    state.checkMicrophoneAudio()
    #expect(!state.live && mic.stops == 1, "Live ends")
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.liveMicStopped)

    now += 30
    state.checkMicrophoneAudio()  // stopped: nothing more
    #expect(mic.stops == 1)
}

@MainActor @Test func pushToTalkStaysWarnedThroughTheOverlayResetAndThenStops() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 10
    state.audioClock = { now }
    state.startListening()

    now += 2.1
    state.checkMicrophoneAudio()
    runOverlayErrorReset(state)
    now += 0.25
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    now = 10 + AppState.micStopAfter
    state.checkMicrophoneAudio()
    #expect(!state.listening && mic.stops == 1, "push to talk stops listening")
    #expect(state.overlay.model.labelText == AppState.talkMicStopped)
}

@MainActor @Test func soundAfterTheOverlayResetShowsListeningAgain() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 50
    state.audioClock = { now }
    state.setLive(true)

    now += 2.1
    state.checkMicrophoneAudio()
    runOverlayErrorReset(state)
    #expect(state.overlay.model.state == .idle)

    mic.emit(Data(repeating: 0, count: 1920))
    #expect(state.overlay.model.state == .listening, "the mic is hearing again")
    now = 50 + AppState.micStopAfter + 1
    state.checkMicrophoneAudio()
    #expect(state.live, "sound came back: no stop")
    state.endLive(notify: false)
}

@MainActor @Test func theFirstWarningNeverAnswersAPendingConfirmation() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 0
    state.audioClock = { now }
    state.setLive(true)
    var answers: [(String, Bool)] = []
    state.overlay.model.onConfirm = { answers.append(($0, $1)) }

    // The question is already up when the stall is first noticed.
    state.overlay.model.requestConfirm(id: "c1", summary: "Send the email", countdown: 30)
    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .waiting && state.overlay.model.confirm != nil)
    #expect(answers.isEmpty, "the warning did not answer it")

    // Once the user answers (here: no) and the pill is free, the warning shows.
    state.overlay.model.answerConfirm(false)
    #expect(state.overlay.model.confirm == nil)
    state.overlay.model.set(state: .idle)
    now += 0.25
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)
    state.endLive(notify: false)
}

@MainActor @Test func aPendingConfirmationIsNeverOverriddenByTheMicState() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 0
    state.audioClock = { now }
    state.setLive(true)

    now += 2.1
    state.checkMicrophoneAudio()
    state.overlay.model.requestConfirm(id: "c1", summary: "Send the email", countdown: 30)
    #expect(state.overlay.model.state == .waiting)

    now += 0.25
    state.checkMicrophoneAudio()  // the warning does not cover the question
    #expect(state.overlay.model.state == .waiting && state.overlay.model.confirm != nil)
    mic.emit(Data(repeating: 0, count: 1920))  // nor does the recovery
    #expect(state.overlay.model.state == .waiting && state.overlay.model.confirm != nil)
    state.endLive(notify: false)
}

// MARK: - A clicked mic sends on a pause

/// Feeds levels every 50 ms; the time it ended, or nil.
private func endOf(_ spans: [(Double, TimeInterval)]) -> TimeInterval? {
    var p = TalkPause()
    var now = 0.0
    for (level, seconds) in spans {
        for _ in 0..<Int((seconds / 0.05).rounded()) {
            if p.ends(level: level, now: now) { return now }
            now += 0.05
        }
    }
    return nil
}

@Test func aQuickYesCountsAndIsNotKeptWaiting() {
    func ended(answer: Bool) -> TimeInterval? {
        var p = TalkPause()
        p.answer = answer
        for i in 0..<120 {
            let now = Double(i) * 0.05
            if p.ends(level: (20..<24).contains(i) ? 0.6 : 0, now: now) { return p.hasSpeech ? now : nil }
        }
        return nil
    }
    #expect(ended(answer: true).map { $0 < 1.8 } == true)
    #expect(ended(answer: false) == nil, "a request that short is still a knock")
}

@Test func aPauseAfterSpeechEndsTheRequest() throws {
    // A breath between words does not; a real pause does.
    let end = try #require(endOf([(0, 0.5), (0.5, 1), (0, 1), (0.5, 1), (0, 5)]))
    #expect(abs(end - (3.5 + TalkPause.pause)) < 0.15)
    // Over a steady fan, and for someone who speaks at once.
    #expect(endOf([(0.3, 0.5), (0.55, 2), (0.3, 5)]) != nil)
    #expect(try #require(endOf([(0.5, 1), (0, 5)])) < 3)
    // Still talking: never cut off.
    #expect(endOf([(0, 0.5), (0.5, 0.5), (0.1, 0.3), (0.5, 20), (0.1, 0.3), (0.5, 5)]) == nil)
}

/// Live: a two-word request was sent 6.5 s after the click. A starting mic
/// delivers silence, which made the room's own noise count as speech.
@Test func roomNoiseAfterAMicStartingUpDoesNotKeepItOpen() throws {
    let end = try #require(endOf([(0, 0.1), (0.25, 0.4), (0.6, 1), (0.25, 20)]))
    #expect(abs(end - (1.5 + TalkPause.pause)) < 0.15)
    // Also when one reading later on drops to nothing.
    #expect(try #require(endOf([(0.25, 0.5), (0, 0.05), (0.25, 0.4), (0.6, 1), (0.25, 20)])) < 3.5)
    // Someone who speaks softly after a knock is still heard.
    #expect(try #require(endOf([(0.2, 0.5), (1, 0.05), (0.2, 0.3), (0.45, 2), (0.2, 20)])) > 2.8)
}

@Test func silenceOrAKnockGivesUpInsteadOfSending() throws {
    for spans in [[(0.0, 20.0)], [(0.3, 20.0)], [(0, 1), (0.8, 0.1), (0, 20)]] {
        #expect(abs(try #require(endOf(spans)) - TalkPause.giveUp) < 0.15)
    }
}

@MainActor
@Test func onlyTheMicButtonSendsOnAPause() async {
    for button in [true, false] {
        let mic = FakeMic()
        let s = watchState(mic)
        var now = 0.0
        s.audioClock = { now }
        s.startListening(sendOnPause: button)
        #expect(s.listening)
        for level in Array(repeating: 0.0, count: 10) + Array(repeating: 0.5, count: 20) + Array(repeating: 0.0, count: 50) {
            mic.onLevel?(level)
            await withCheckedContinuation { done in DispatchQueue.main.async { done.resume() } }
            now += 0.05
        }
        #expect(s.listening == !button && mic.stops == (button ? 1 : 0))
        s.stopListening()
    }
}

@Test func aShortPauseHintMustCoverTheLastSpeech() {
    var pause = TalkPause()
    for i in 0...20 {
        let ended = pause.ends(level: i < 10 ? 0 : 0.6, now: Double(i) / 20, seq: UInt32(i))
        #expect(!ended)
    }
    pause.shortPauseSeq = 18  // previous speech
    let stale = pause.ends(level: 0, now: 1.55, seq: 31)
    #expect(!stale)
    var resumed = pause
    pause.shortPauseSeq = 27
    let ready = pause.ends(level: 0, now: 1.56, seq: 32)
    #expect(ready)
    _ = resumed.ends(level: 0.6, now: 1.6, seq: 33)
    resumed.shortPauseSeq = 32  // arrived after speech resumed
    let early = resumed.ends(level: 0, now: 2.2, seq: 45)
    let full = resumed.ends(level: 0, now: 2.85, seq: 57)
    #expect(!early && full)
}

@MainActor
@Test func duplicateHintsEndOnlyTheCurrentMicButtonRequestOnce() async throws {
    let mic = FakeMic()
    let state = watchState(mic)
    let session = try #require(state.session)
    state.wire(session)
    var now = 0.0
    state.audioClock = { now }
    state.startListening(sendOnPause: true)
    for i in 0...36 {
        now = Double(i) / 20
        mic.onLevel?((10...20).contains(i) ? 0.6 : 0)
        mic.emit()
        if i == 27 || i == 28 { session.events.shortPause(27) }
        await withCheckedContinuation { done in DispatchQueue.main.async { done.resume() } }
        if i < 30 { #expect(state.listening) }
    }
    #expect(!state.listening && mic.stops == 1)
}

@Test func handsFreeKeepsTheQuarterSecondBeforeSpeech() {
    var u = MicUtterance()
    for i in 1...12 {
        let ended = u.append(Data(repeating: UInt8(i), count: 1920), level: 0, seq: UInt32(i),
                             time: Double(i) * 0.04, working: false)
        #expect(!ended)
    }
    #expect(u.pcm.count == 12000)
    let before = u.pcm
    _ = u.append(Data([1, 2]), level: 0.8, seq: 13, time: 0.52, working: true)
    #expect(u.pcm == before + Data([1, 2]))
    #expect(u.busy)
}

@MainActor @Test func handsFreeReleaseAndSingleRecording() async {
    for reason in ["click", "stop", "escape", "disconnect", "mode", "sleep", "lock", "switch", "loss", "idle", "off", "old"] {
        let mic = FakeMic()
        let s = watchState(mic)
        let client = s.session!
        s.wire(client)
        var time = 0.0
        s.audioClock = { time }
        s.micSound = { _ in }
        s.micAllowed = { true }
        s.supportsHandsFree = reason != "old"
        s.keepListening = reason != "off"
        #expect(mic.starts == 0)
        s.startListening(sendOnPause: true)
        #expect(mic.starts == 1)
        if reason == "off" || reason == "old" {
            #expect(!s.handsFree)
            s.stopListening()
            #expect(s.overlay.model.state == .thinking)
        } else {
            s.releaseTalkKey()
            #expect(s.handsFree && mic.stops == 0)
            switch reason {
            case "click": s.stopListening()
            case "stop": s.stop()
            case "escape": client.events.escape()
            case "disconnect": s.session = nil
            case "mode": s.mode = .guide
            case "loss": time = AppState.micStopAfter + 1; s.checkMicrophoneAudio()
            case "idle":
                time = 29.9
                mic.emit()
                s.checkMicrophoneAudio()
                #expect(mic.stops == 0)
                time = 30
                s.checkMicrophoneAudio()
            default:
                let center = NotificationCenter()
                s.observeMic(center: center, distributed: center)
                let name: Notification.Name = reason == "sleep" ? NSWorkspace.willSleepNotification :
                    reason == "switch" ? NSWorkspace.sessionDidResignActiveNotification : .init("com.apple.screenIsLocked")
                center.post(name: name, object: nil)
                await withCheckedContinuation { continuation in
                    DispatchQueue.main.async { continuation.resume() }
                }
            }
        }
        #expect(!s.listening && mic.stops == 1)
    }
}

@MainActor @Test func spokenApprovalReleasesOnlyItsOwnMic() {
    for reason in ["click", "no", "withdraw", "timeout", "escape", "disconnect", "stop", "permission", "off", "shared", "clickOnly"] {
        let mic = FakeMic()
        let s = watchState(mic)
        let client = s.session!
        s.wire(client)
        s.micSound = { _ in }
        s.supportsHandsFree = true
        s.micAllowed = { reason != "permission" }
        s.sayYes = reason != "off"
        if reason == "shared" { s.startListening(sendOnPause: true) }
        let m = s.overlay.model
        m.requestConfirm(id: "pill", summary: "Open Notes", countdown: 5, voice: reason != "clickOnly")
        let start = m.confirm!.start
        m.advance(pointer: .zero, now: start + 0.4)
        #expect(mic.starts == (reason == "shared" ? 1 : 0))
        m.advance(pointer: .zero, now: start + 0.6)
        if ["permission", "off", "clickOnly"].contains(reason) {
            #expect(mic.starts == 0)
            continue
        }
        #expect(mic.starts == 1 && m.state == .waiting)
        switch reason {
        case "withdraw": m.set(state: .working)
        case "timeout": m.advance(pointer: .zero, now: start + 6)
        case "escape": client.events.escape()
        case "disconnect": s.session = nil
        case "stop": s.stop()
        case "click": m.answerConfirm(false, source: .click)
        default: m.answerConfirm(false)
        }
        if reason == "shared" {
            #expect(mic.stops == 0 && s.listening)
            s.stopListening()
        }
        #expect(m.confirm == nil && mic.stops == 1)
    }
}

/// Speech, then the pause that sends it, through the hands-free path.
@MainActor @Test func aHandsFreeRequestIgnoresAPointerDriftButATaskInProgressDoesNot() {
    for busy in [false, true] {
        let mic = FakeMic()
        let s = watchState(mic)
        s.wire(s.session!)
        s.micSound = { _ in }
        s.micAllowed = { true }
        s.supportsHandsFree = true
        s.startListening(sendOnPause: true)
        let loud = [Int16](repeating: 12000, count: 960).withUnsafeBytes { Data($0) }
        let quiet = Data(count: 1920)
        for i in 0..<100 {
            let speaking = (10..<40).contains(i)
            s.captureChunk(speaking ? loud : quiet, seq: UInt32(i + 1), time: 1000 + Double(i) * 0.04)
            if i == 10 { s.utterance.busy = busy }
        }
        #expect(s.handsFree && !s.utterance.streaming, "the request was sent and the mic stays open")
        #expect((s.session!.micGraceUntil > 0) == !busy)
        s.stopListening()
        #expect(mic.stops == 1)
    }
}
