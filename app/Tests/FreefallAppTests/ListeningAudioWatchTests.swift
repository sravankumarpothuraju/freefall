import AppKit
import Foundation
@testable import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

private struct MicFailure: Error {}

private final class FakeMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    var startError: Error?
    var inputUID: String?
    private(set) var starts = 0
    private(set) var stops = 0
    private(set) var reopened: [UInt32?] = []

    func start() throws {
        starts += 1
        if let startError { throw startError }
    }

    func stop() { stops += 1 }

    func reopen(on deviceID: UInt32?) { reopened.append(deviceID) }

    private(set) var removesEcho = false
    func removeEcho(_ on: Bool) { removesEcho = on }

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
    s.startWakeWatch = { _ in { } }
    s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
    s.recordReadiness = { _ in }
    s.otherPlayers = { [] }
    s.otherMicApp = { nil }  // not what this Mac is doing while the tests run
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
    state.overlay.model.advance(pointer: .zero, now: BuddyModel.now + 7)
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

/// Speech as the meter shows it: loud vowels, and the room between words.
private func talk(_ seconds: TimeInterval, loud: Double, room: Double) -> [(Double, TimeInterval)] {
    (0..<Int((seconds / 0.5).rounded())).flatMap { _ in [(loud, 0.3), (loud - 0.15, 0.1), (room, 0.1)] }
}

@Test func aFanOrAHumThatStartsMidRequestDoesNotKeepTheMicOpen() throws {
    for noise in [0.2, 0.3, 0.34] {  // the fan, then a hum as loud as soft speech
        let end = try #require(endOf([(0.02, 0.5)] + talk(2, loud: 0.5, room: 0.02) + talk(1, loud: 0.5, room: noise) + [(noise, 20)]))
        #expect(end >= 3.5 + TalkPause.pause - 0.15 && end < 6, "noise \(noise) ended at \(end)")
    }
    // The fan starts just as the last word ends.
    let end = try #require(endOf([(0.02, 0.5)] + talk(2, loud: 0.5, room: 0.02) + [(0.3, 20)]))
    #expect(end < 6)
}

@Test func quietSpeechIsStillHeardAndLongSpeechIsNeverCutOff() throws {
    // Soft speech in a quiet room, longer than the window that learns the room.
    let soft = try #require(endOf([(0.02, 0.5)] + talk(6, loud: 0.24, room: 0.02) + [(0.02, 5)]))
    #expect(abs(soft - (6.4 + TalkPause.pause)) < 0.2)
    // One loud word first, then softly for a long time.
    #expect(endOf([(0.02, 0.5)] + talk(1, loud: 0.48, room: 0.02) + talk(8, loud: 0.26, room: 0.02)) == nil)
    // The same over a low fan, and a long request over a louder one.
    #expect(endOf([(0.1, 0.5)] + talk(8, loud: 0.3, room: 0.1)) == nil)
    #expect(endOf([(0.3, 0.5)] + talk(20, loud: 0.55, room: 0.3)) == nil)
}

@Test func aFanAloneIsNotARequestAndIsRemembered() throws {
    func feed(_ p: inout TalkPause, _ level: Double, from: Double, seconds: Double) -> TimeInterval? {
        for i in 0..<Int(seconds / 0.05) where p.ends(level: level, now: from + Double(i) * 0.05) { return from + Double(i) * 0.05 }
        return nil
    }
    var pause = TalkPause()
    let gaveUp = try #require(feed(&pause, 0.42, from: 0, seconds: 20))
    #expect(!pause.hasSpeech && !pause.speechStarted && abs(gaveUp - TalkPause.giveUp) < 0.15)
    var next = pause.next()
    _ = feed(&next, 0.42, from: 0, seconds: 2)
    #expect(!next.speechStarted, "the next request does not start on the fan again")
    _ = feed(&next, 0.6, from: 2, seconds: 1)
    #expect(next.hasSpeech)
    var quiet = pause.next()
    _ = feed(&quiet, 0.02, from: 0, seconds: 0.5)
    _ = feed(&quiet, 0.24, from: 0.5, seconds: 1)
    #expect(quiet.hasSpeech, "the fan stopped: soft speech counts at once")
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

@Test func theNewestHintDecidesHowLongToWait() {
    var pause = TalkPause()
    for i in 0...20 { _ = pause.ends(level: i < 10 ? 0 : 0.6, now: Double(i) / 20, seq: UInt32(i)) }
    pause.take(ShortPause(seq: 24))
    pause.take(ShortPause(seq: 27, more: true))
    let still = pause.ends(level: 0, now: 3.2, seq: 64)
    var done = pause
    #expect(!still)
    done.take(ShortPause(seq: 65))
    let over = done.ends(level: 0, now: 3.3, seq: 66)
    #expect(over)
}

@Test func anUnfinishedSentenceGetsMoreTime() {
    var pause = TalkPause()
    for i in 0...20 { _ = pause.ends(level: i < 10 ? 0 : 0.6, now: Double(i) / 20, seq: UInt32(i)) }
    pause.take(ShortPause(seq: 27, more: true))
    let still = pause.ends(level: 0, now: 3.2, seq: 64)
    var resumed = pause
    let over = pause.ends(level: 0, now: 3.45, seq: 69)
    #expect(!still && over)
    _ = resumed.ends(level: 0.6, now: 3.3, seq: 66)  // the rest: a new hint is needed
    let waits = resumed.ends(level: 0, now: 4.4, seq: 88)
    let ends = resumed.ends(level: 0, now: 4.55, seq: 91)
    #expect(!waits && ends)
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
        if i == 27 || i == 28 { session.events.shortPause(ShortPause(seq: 27)) }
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

@MainActor private func wakeState(_ mic: FakeMic) -> AppState {
    let s = watchState(mic)
    s.wire(s.session!)
    s.audioClock = { 0 }
    s.micAllowed = { true }
    s.micSound = { _ in }
    s.supportsHandsFree = true
    s.supportsWake = true
    return s
}

@MainActor @Test func wakeRequiresExplicitConsentAndLocalSupport() throws {
    for reason in ["default", "permission", "live", "old", "remote", "disconnected"] {
        let mic = FakeMic()
        let s = wakeState(mic)
        s.keepListening = true
        s.sayYes = true
        #expect(!s.wakeEnabled)
        switch reason {
        case "permission": s.micAllowed = { false }
        case "live": s.live = true
        case "old": s.supportsWake = false
        case "remote":
            var config = SessionConfig()
            config.brainURL = URL(string: "wss://remote.invalid/v1/session")!
            let client = ClientSession(config: config)
            s.session = client
            s.wire(client)
            let json = #"{"session":"s","hands_free":true,"voice_local":true,"wake":true}"#
            client.events.connected(try JSONDecoder().decode(SessionCreated.self, from: Data(json.utf8)))
            #expect(!s.supportsWake)
        case "disconnected": s.session = nil
        default: break
        }
        if reason != "default" {
            #expect(s.wakeUnavailable != nil)
            s.wakeEnabled = true
        }
        s.startWaiting()
        #expect(!s.waitingForWake && mic.starts == 0)
    }
}

@MainActor @Test func wakeOnlySendsBoundedSpeechOutsidePlaybackAndPills() {
    for reason in ["silence", "knock", "speech", "muted", "pill", "backoff"] {
        let mic = FakeMic()
        let s = wakeState(mic)
        s.wakeEnabled = true
        let client = s.session!
        #expect(s.waitingForWake && !s.listening)
        if reason == "muted" { s.lastPlayback = 0 }
        if reason == "pill" { s.overlay.model.requestConfirm(id: "pill", summary: "Open", countdown: 5, voice: true) }
        if reason == "backoff" { s.wakeAttempts = Array(repeating: 0, count: 20) }
        let loud = [Int16](repeating: 12000, count: 960).withUnsafeBytes { Data($0) }
        let before = client.connection.sentEvents
        for i in 1...250 {
            let quiet = reason == "silence" || (reason == "knock" && i != 10)
            s.captureChunk(quiet ? Data(count: 1920) : loud, seq: UInt32(i), time: Double(i) * 0.04)
            #expect(s.utterance.pcm.count <= 192000)
        }
        #expect(client.connection.sentFrames == 0)
        #expect(client.connection.sentEvents == before + (reason == "speech" ? 1 : 0))
        #expect((s.wakeRecording != nil) == (reason == "speech"))
        #expect(!s.utterance.streaming && !s.handsFree)
        s.wakeEnabled = false
        #expect(mic.stops == 1 && s.utterance.pcm.isEmpty)
    }
}

@MainActor @Test func nothingIsHeardHandsFreeWhileAnotherAppUsesTheMicrophone() {
    let loud = [Int16](repeating: 12000, count: 960).withUnsafeBytes { Data($0) }
    let mic = FakeMic()
    let s = wakeState(mic)
    let client = s.session!
    var now = 0.0, seq: UInt32 = 0
    func speak() -> Bool {
        let events = client.connection.sentEvents, frames = client.connection.sentFrames
        for _ in 1...150 { now += 0.04; seq += 1; s.captureChunk(loud, seq: seq, time: now) }
        return client.connection.sentEvents > events || client.connection.sentFrames > frames
    }
    s.otherMicApp = { "com.example.call" }
    s.wakeEnabled = true
    #expect(!speak() && s.waitingForWake && s.micShared, "waits for the call to end")
    s.otherMicApp = { nil }
    #expect(speak() && !s.micShared, "listens again after the call, by itself")
    s.stopWaiting()
    s.otherMicApp = { "" }  // an app without a name counts too
    s.startListening(sendOnPause: true)
    #expect(s.handsFree && !speak())
    s.tasks = [TaskRecord(id: "t", title: "Open Notes", state: "active", started: Date(), mode: "dryRun")]
    #expect(speak(), "a spoken Stop must reach a running task, also in a call")
    s.tasks = []
    let events = client.connection.sentEvents, frames = client.connection.sentFrames
    _ = speak()
    #expect(client.connection.sentEvents == events + 1 && client.connection.sentFrames == frames,
            "the half recording is thrown away, and no more sound is sent")
    #expect(!speak())
    s.stopListening(resumeWake: false)
    s.micClicked()
    #expect(s.handsFree && speak(), "a click on the mic button is meant for Freefall")
    s.wakeEnabled = false
    s.stopListening(resumeWake: false)
}

@MainActor @Test func wakeMatchNeedsTheSameWaitingMicAndReturnsAfterIdle() throws {
    for reason in ["idle", "request", "off", "escape", "click", "stop", "permission", "disconnect", "pill", "miss", "mic off", "stop listening"] {
        let mic = FakeMic()
        let s = wakeState(mic)
        let client = s.session!
        var sounds = [Bool]()
        s.micSound = { sounds.append($0) }
        s.keepListening = false
        s.wakeEnabled = true
        s.wakeRecording = "r"
        switch reason {
        case "off": s.wakeEnabled = false
        case "click": s.micClicked()
        case "permission": s.micAllowed = { false }; s.checkMicrophoneAudio()
        case "disconnect": s.session = nil
        case "pill": s.overlay.model.requestConfirm(id: "p", summary: "Open", countdown: 5, voice: true)
        default: break
        }
        let request = reason == "request" ? "open Notes" : reason == "pill" ? "yes" : ""
        let data = reason == "miss" ? ["recording": "r"] : ["recording": "r", "request": request]
        client.events.audioWake(try JSONDecoder().decode(AudioWake.self, from: JSONEncoder().encode(data)))
        if ["off", "click", "permission", "disconnect", "pill", "miss"].contains(reason) {
            #expect(!s.listening && sounds.isEmpty)
            if reason == "pill" { #expect(s.overlay.model.confirm?.id == "p") }
            if reason != "pill" && reason != "miss" { #expect(!s.waitingForWake && mic.stops == 1) }
        } else {
            #expect(s.handsFree && s.listening && !s.waitingForWake && sounds == [true])
            #expect(client.connection.sentEvents == (reason == "request" ? 1 : 0))
            switch reason {
            case "escape": client.events.escape()
            case "stop": s.stop()
            case "mic off", "stop listening":
                let json = Data("{\"close\":true,\"text\":\"\(reason)\"}".utf8)
                client.events.audioHeard(try JSONDecoder().decode(AudioHeard.self, from: json))
            default: s.audioClock = { 30 }; s.checkMicrophoneAudio()
            }
            switch reason {
            case "mic off", "stop listening": #expect(s.micOff == (reason == "mic off"))
            default: #expect(!s.micOff)
            }
            #expect(!s.listening && s.waitingForWake == (reason != "mic off"))
        }
        s.wakeEnabled = false
    }
}

@MainActor @Test func wakeReleasesAndChecksConsentAgainAfterUnlock() async {
    let events: [(Notification.Name, Notification.Name, Bool)] = [
        (.init("com.apple.screenIsLocked"), .init("com.apple.screenIsUnlocked"), true),
        (.init("com.apple.screenIsLocked"), .init("com.apple.screenIsUnlocked"), false),
        (NSWorkspace.willSleepNotification, NSWorkspace.didWakeNotification, false),
        (NSWorkspace.sessionDidResignActiveNotification, NSWorkspace.sessionDidBecomeActiveNotification, false)
    ]
    for (stop, resume, disable) in events {
        let mic = FakeMic()
        let s = wakeState(mic)
        s.wakeEnabled = true
        let center = NotificationCenter()
        s.observeMic(center: center, distributed: center)
        center.post(name: stop, object: nil)
        await withCheckedContinuation { continuation in DispatchQueue.main.async { continuation.resume() } }
        #expect(!s.waitingForWake && mic.stops == 1)
        if disable { s.wakeEnabled = false }
        center.post(name: resume, object: nil)
        await withCheckedContinuation { continuation in DispatchQueue.main.async { continuation.resume() } }
        #expect(s.waitingForWake == !disable)
        // Escape in any app drops what was heard and keeps waiting.
        let was = s.waitingForWake
        s.wakeRecording = "r"
        s.session?.events.escape()
        #expect(s.waitingForWake == was)
        #expect(!was || s.wakeRecording == nil)
    }
}

/// "Hey Freefall, close Notes and ..." past the limit: the first half must not
/// run, and neither may the rest. The next sentence does.
@MainActor @Test func aSentenceCutAtTheLimitRunsNoHalfOfIt() throws {
    let mic = FakeMic()
    let s = wakeState(mic)
    s.wakeEnabled = true
    let client = s.session!
    let loud = [Int16](repeating: 12000, count: 960).withUnsafeBytes { Data($0) }
    var now = 0.0, seq: UInt32 = 0
    func feed(_ seconds: Double, _ data: Data) {
        for _ in 0..<Int((seconds / 0.04).rounded()) {
            now += 0.04; seq += 1
            s.audioClock = { now }
            s.captureChunk(data, seq: seq, time: now)
        }
    }
    feed(4.6, loud)
    let id = try #require(s.wakeRecording)
    #expect(s.wakeCut)
    let hit = try JSONDecoder().decode(AudioWake.self, from: JSONEncoder().encode(["recording": id, "request": "close Notes and"]))
    let sent = client.connection.sentEvents
    client.events.audioWake(hit)
    #expect(s.handsFree && client.connection.sentEvents == sent)
    feed(2, loud)
    feed(1.6, Data(count: 1920))
    #expect(client.connection.sentEvents == sent && client.connection.sentFrames == 0)
    feed(1, loud)
    feed(1.6, Data(count: 1920))
    #expect(client.connection.sentFrames > 0 && client.connection.sentEvents == sent + 1)
    s.wakeEnabled = false
}

// MARK: - Only my voice

private func chunks(_ s: AppState, _ seconds: Double) {
    for _ in 0..<Int(seconds) { s.addVoiceSample(Data(count: 48000)) }
}

@MainActor @Test func voiceSampleIsSentOnceThenDropped() {
    let mic = FakeMic()
    let s = wakeState(mic)
    let client = s.session!
    #expect(!s.onlyMyVoice)  // off until the user turns it on
    s.startVoiceSample()
    #expect(s.voiceSample == nil && mic.starts == 0)  // the brain has not said it can
    client.events.myVoice(MyVoiceState(on: false, model: false, profile: false))
    #expect(s.canRecordVoice == "Download the voice model first.")
    client.events.myVoice(MyVoiceState(on: false, model: true, profile: false))
    s.wakeEnabled = true
    s.startVoiceSample()
    #expect(s.voiceSample == 0 && !s.waitingForWake && mic.starts == 2)
    s.startListening()  // the talk keys wait
    s.startWaiting()
    #expect(!s.listening && !s.waitingForWake)
    let before = client.connection.sentEvents
    chunks(s, 59)
    #expect(s.voiceSample == 59 && client.connection.sentEvents == before)
    chunks(s, 3)
    #expect(s.voiceSample == nil && s.samplePCM.isEmpty && s.learningVoice && mic.onChunk == nil)
    #expect(client.connection.sentEvents == before + 1 && client.connection.sentFrames == 0)
    client.events.myVoice(MyVoiceState(on: false, model: true, profile: true))
    #expect(!s.learningVoice && s.myVoice?.profile == true)
    s.wakeEnabled = false
}

@MainActor @Test func cancelledVoiceSampleIsNeverSent() {
    for reason in ["cancel", "escape", "locked", "session"] {
        let mic = FakeMic()
        let s = wakeState(mic)
        let client = s.session!
        client.events.myVoice(MyVoiceState(on: false, model: true, profile: false))
        s.startVoiceSample()
        chunks(s, 30)
        let before = client.connection.sentEvents
        switch reason {
        case "cancel": s.stopVoiceSample(keep: false)
        case "session": s.session = nil
        case "escape": s.session?.events.escape()
        default: s.endVoiceCapture()  // what sleep, lock and an unplugged mic call
        }
        #expect(s.voiceSample == nil && s.samplePCM.isEmpty && !s.learningVoice && mic.stops == 1)
        #expect(client.connection.sentEvents == before)
    }
}

@MainActor @Test func theVoiceCheckIsSetBeforeTheMicrophoneOpens() throws {
    let mic = FakeMic()
    let s = wakeState(mic)
    s.onlyMyVoice = true
    s.wakeEnabled = true
    s.stopWaiting()
    let client = s.session!, before = client.connection.sentEvents
    let json = #"{"session":"s","hands_free":true,"voice_local":true,"wake":true,"my_voice":true}"#
    let starts = mic.starts
    client.events.connected(try JSONDecoder().decode(SessionCreated.self, from: Data(json.utf8)))
    #expect(s.waitingForWake && mic.starts == starts + 1 && client.connection.sentEvents > before)
    s.forgetVoice()
    #expect(!s.onlyMyVoice)
    s.wakeEnabled = false
}

// MARK: - Unplugged devices, sleep and lost connections

@MainActor @Test func onlyLosingTheDeviceInUseReopensAnOpenMicrophone() {
    for mode in ["wake", "hands-free", "talk", "live", "answer", "off", "paused"] {
        let mic = FakeMic()
        let s = wakeState(mic)
        mic.inputUID = "usb"
        s.companion.microphoneUID = "usb"
        switch mode {
        case "wake": s.wakeEnabled = true
        case "hands-free": s.startListening(sendOnPause: true)
        case "talk": s.startListening()
        case "live": s.setLive(true)
        case "answer":
            let m = s.overlay.model
            m.requestConfirm(id: "pill", summary: "Open Notes", countdown: 5, voice: true)
            m.advance(pointer: .zero, now: m.confirm!.start + 0.6)
            #expect(s.answerID == "pill")
        case "paused":
            s.wakeEnabled = true
            s.micClicked()
        default: break
        }
        let open = mode != "off" && mode != "paused"
        let stops = mic.stops
        s.inputLost("other")
        #expect(mic.reopened.isEmpty)
        s.inputLost("usb")
        #expect(mic.reopened == (open ? [nil] : []), "\(mode)")
        #expect(mic.stops == stops)
        #expect(s.waitingForWake == (mode == "wake"))
        #expect(s.listening == ["hands-free", "talk"].contains(mode) && s.live == (mode == "live"))
        #expect(s.handsFree == (mode == "hands-free") && (s.answerID != nil) == (mode == "answer"))
        s.session = nil
        s.live = false
    }
}

@MainActor @Test func sleepAndLockReleaseTalkAndLive() async {
    for name in [NSWorkspace.willSleepNotification, .init("com.apple.screenIsLocked")] {
        for live in [false, true] {
            let mic = FakeMic()
            let s = watchState(mic)
            let client = s.session!
            #expect(s.observers.isEmpty)
            if live { s.setLive(true) } else { s.startListening() }
            #expect(!s.observers.isEmpty, "watched as soon as the microphone opens")
            mic.emit()
            let sent = client.connection.sentFrames
            let center = NotificationCenter()
            s.observeMic(center: center, distributed: center)
            let late = mic.onChunk
            center.post(name: name, object: nil)
            await withCheckedContinuation { continuation in DispatchQueue.main.async { continuation.resume() } }
            #expect(!s.listening && !s.live && mic.stops == 1 && s.observers.isEmpty)
            late?(Data([0, 0]))
            #expect(client.connection.sentFrames == sent)
            let events = client.connection.sentEvents
            s.releaseTalkKey()  // the keys come up later: nothing to send
            #expect(client.connection.sentEvents == events && mic.stops == 1)
            #expect(s.overlay.model.state == .idle)
        }
    }
}

@MainActor @Test func aTaskCutOffByTheConnectionDoesNotBlockTheWakePhrase() {
    let enabled = HistoryStore.enabled
    HistoryStore.enabled = false
    defer { HistoryStore.enabled = enabled }
    for replaced in [false, true] {
        let s = wakeState(FakeMic())
        s.scheduleReconnect = { _, _ in }
        s.brainSession = "a"
        let start = Date(timeIntervalSinceNow: -5)
        s.tasks = [TaskRecord(id: "t", run: "a/1", title: "Open Notes", state: "active", started: start, mode: "dryRun"),
                   TaskRecord(id: "d", run: "a/0", title: "Done", state: "done", started: start, ended: start, mode: "dryRun")]
        if replaced { s.session = ClientSession(config: SessionConfig()) } else { s.session!.events.disconnected("gone") }
        #expect(s.current == nil)
        #expect(s.tasks.map(\.state) == ["stopped", "done"])
        #expect(s.tasks[0].notes == [TaskBook.disconnectedNote] && s.tasks[0].duration >= 5)
        #expect(s.tasks[1].notes.isEmpty)
        s.session = nil
    }
}

// MARK: - Every state has a way out without a click

private let voicePCM = [Int16](repeating: 12000, count: 960).withUnsafeBytes { Data($0) }
private let quietPCM = Data(count: 1920)

/// Feeds sound in real order on a clock the test owns.
@MainActor private final class Room {
    let s: AppState
    var now = 0.0, seq: UInt32 = 0
    init(_ s: AppState) {
        self.s = s
        s.audioClock = { [unowned self] in now }
    }
    func hear(_ seconds: Double, _ data: Data) {
        for _ in 0..<Int((seconds / 0.04).rounded()) {
            now += 0.04; seq += 1
            s.captureChunk(data, seq: seq, time: now)
        }
    }
    func woke(_ request: String?) throws {
        var d = ["recording": try #require(s.wakeRecording)]
        d["request"] = request
        s.session!.events.audioWake(try JSONDecoder().decode(AudioWake.self, from: JSONEncoder().encode(d)))
    }
}

@MainActor @Test func theWakePhraseIsHeardWhileTheLastSoundIsRead() throws {
    let s = wakeState(FakeMic())
    let room = Room(s), client = s.session!
    s.wakeEnabled = true
    let sent = client.connection.sentEvents
    room.hear(1, voicePCM)
    room.hear(1.4, quietPCM)
    #expect(client.connection.sentEvents == sent + 1)
    let first = s.wakeRecording
    room.hear(1, voicePCM)  // said before the answer came
    room.hear(1.4, quietPCM)
    #expect(client.connection.sentEvents == sent + 1 && s.wakeRecording == first && s.wakeLine.count == 1)
    try room.woke(nil)
    room.hear(0.04, quietPCM)
    #expect(client.connection.sentEvents == sent + 2 && s.wakeRecording != first && s.wakeLine.isEmpty)
    // Nothing of it is kept once a task, a question or a call takes over.
    room.hear(1, voicePCM)
    room.hear(1.4, quietPCM)
    #expect(s.wakeLine.count == 1)
    s.overlay.model.requestConfirm(id: "p", summary: "Open", countdown: 5)
    room.hear(0.04, quietPCM)
    #expect(s.wakeLine.isEmpty && s.wakeRecording == nil)
    s.wakeEnabled = false
}

@MainActor @Test func aWakeAnswerThatNeverComesDoesNotDeafenIt() {
    let s = wakeState(FakeMic())
    let room = Room(s), client = s.session!
    s.wakeEnabled = true
    let sent = client.connection.sentEvents
    room.hear(1, voicePCM)
    room.hear(1.4, quietPCM)
    #expect(s.wakeRecording != nil)
    room.hear(AppState.wakeAnswerLost + 1, quietPCM)
    #expect(s.wakeRecording == nil && s.waitingForWake)
    room.hear(1, voicePCM)
    room.hear(1.4, quietPCM)
    #expect(client.connection.sentEvents == sent + 2)
    s.wakeEnabled = false
}

@MainActor @Test func whatFollowsTheWakePhraseIsNotLost() throws {
    for request in ["", "open Notes"] {
        let s = wakeState(FakeMic())
        let room = Room(s), client = s.session!
        s.wakeEnabled = true
        room.hear(1, voicePCM)
        room.hear(1.4, quietPCM)
        room.hear(0.6, voicePCM)  // "open No..." while "Hey Freefall" is read
        try room.woke(request)
        #expect(s.handsFree)
        #expect((s.utterance.pcm.count > 24000) == request.isEmpty)
        let frames = client.connection.sentFrames
        room.hear(0.4, voicePCM)
        room.hear(1.4, quietPCM)
        #expect(client.connection.sentFrames > frames && !s.utterance.streaming)
        s.wakeEnabled = false
    }
}

@MainActor @Test func theWakePhraseComesBackByItself() {
    for reason in ["cannot open", "silent", "missed unlock", "still locked", "clicked off"] {
        let mic = FakeMic()
        let s = wakeState(mic)
        var now = 0.0
        s.audioClock = { now }
        s.userIsHere = { reason != "still locked" }
        if reason == "cannot open" { mic.startError = MicFailure() }
        s.wakeEnabled = true
        switch reason {
        case "cannot open":
            #expect(!s.waitingForWake)
            s.keepWaking()
            #expect(!s.waitingForWake && mic.starts == 2)
            mic.startError = nil
        case "silent":
            now = AppState.micStopAfter + 1
            s.checkMicrophoneAudio()
        case "clicked off": s.micClicked()
        default:
            s.stopWaiting()
            s.wakeBlocks.insert("com.apple.screenIsLocked")
            s.keepWaking()
            #expect(!s.waitingForWake, "the Mac may only be on its way to sleep")
            now = 61
        }
        #expect(!s.waitingForWake)
        s.keepWaking()
        #expect(s.waitingForWake == !["still locked", "clicked off"].contains(reason), "\(reason)")
        s.wakeEnabled = false
        let starts = mic.starts
        s.keepWaking()
        #expect(mic.starts == starts)
    }
}

@MainActor @Test func theWakeWatchRunsOnlyWhileThePhraseIsOn() {
    let s = wakeState(FakeMic())
    var running = 0
    s.startWakeWatch = { _ in running += 1; return { running -= 1 } }
    #expect(running == 0)
    s.wakeEnabled = true
    s.wakeEnabled = true
    #expect(running == 1)
    s.wakeEnabled = false
    #expect(running == 0)
}

@MainActor @Test func aBrainThatWasAwayLongIsTriedAgainOnlyForTheWakePhrase() {
    for wake in [false, true] {
        let s = wakeState(FakeMic())
        var now = 0.0, tries = 0
        s.audioClock = { now }
        s.brainURL = Freefall.defaultBrainURL
        s.ensureBrain = { _, _ in tries += 1 }
        s.wakeEnabled = wake
        s.session = nil
        s.status = .unreachable("gone")
        s.keepWaking()
        now = 29
        s.keepWaking()
        #expect(tries == 0)
        now = 31
        s.keepWaking()
        #expect(tries == (wake ? 1 : 0))
        s.keepWaking()  // connecting: wait for it
        #expect(tries == (wake ? 1 : 0))
        s.wakeEnabled = false
    }
}

@MainActor @Test func aMicrophoneTurnedOffByHandIsNotOpenedByAQuestion() {
    for (wake, off) in [(false, true), (true, true), (false, false), (true, false)] {
        let mic = FakeMic()
        let s = wakeState(mic)
        s.wakeEnabled = wake
        s.startListening(sendOnPause: true)
        s.tasks = [TaskRecord(id: "t", title: "Open Notes", state: "active", started: Date(), mode: "dryRun")]
        if off { s.micClicked() } else { s.stopListening() }
        #expect(!s.listening && s.waitingForWake == (wake && !off))
        let m = s.overlay.model, starts = mic.starts
        m.requestConfirm(id: "pill", summary: "Close Notes", countdown: 30, voice: true)
        m.advance(pointer: .zero, now: m.confirm!.start + 0.6)
        #expect((s.answerID == "pill") == !off && mic.starts == starts + (off ? 0 : 1))
        #expect(m.confirm != nil, "the question stays for a click")
        m.answerConfirm(false)
        s.startListening()  // held keys are for one sentence
        s.stopListening()
        #expect(s.micOff == off)
        s.startListening(sendOnPause: true)  // opened again by the user
        #expect(!s.micOff)
        m.requestConfirm(id: "next", summary: "Close Notes", countdown: 30, voice: true)
        #expect(m.confirm?.voice == true)
        s.wakeEnabled = false
        s.session = nil
    }
}

@MainActor @Test func aClickDuringAnAnswerClosesTheMicrophoneAndKeepsTheQuestion() {
    let mic = FakeMic()
    let s = wakeState(mic)
    let m = s.overlay.model
    m.requestConfirm(id: "pill", summary: "Close Notes", countdown: 30, voice: true)
    m.advance(pointer: .zero, now: m.confirm!.start + 0.6)
    #expect(s.answerID == "pill" && mic.starts == 1)
    s.micClicked()
    m.advance(pointer: .zero, now: m.confirm!.start + 0.7)
    #expect(s.answerID == nil && mic.stops == 1 && mic.starts == 1 && m.confirm?.id == "pill")
    s.session = nil
}

@MainActor @Test func aClickOnTheMicrophoneEndsLiveAndPausesTheWakePhrase() {
    let mic = FakeMic()
    let s = wakeState(mic)
    s.wakeEnabled = true
    s.setLive(true)
    #expect(s.live && !s.waitingForWake)
    let stops = mic.stops, starts = mic.starts
    s.micClicked()
    #expect(!s.live && !s.listening && !s.waitingForWake && s.wakePaused)
    #expect(mic.stops > stops && mic.starts == starts)
    s.keepWaking()
    #expect(!s.waitingForWake)
    s.micClicked()
    #expect(s.listening && !s.wakePaused)
    s.wakeEnabled = false
    s.session = nil
}

@MainActor @Test func losingTheBrainEndsPushToTalk() {
    for replaced in [false, true] {
        let mic = FakeMic()
        let s = watchState(mic)
        s.wire(s.session!)
        s.scheduleReconnect = { _, _ in }
        s.startListening()
        #expect(s.listening && mic.starts == 1)
        if replaced { s.session = nil } else { s.session!.events.disconnected("gone") }
        #expect(!s.listening && mic.stops == 1 && mic.starts == 1)
        s.releaseTalkKey()  // the keys come up later
        #expect(mic.stops == 1 && s.overlay.model.state != .thinking)
        s.session = ClientSession(config: SessionConfig())
        s.status = .connecting
        s.ensureBrain = { _, _ in }
        s.startListening()
        s.releaseTalkKey()  // let go before the brain is back
        #expect(!s.listening && s.overlay.model.state == .error)
        s.session = nil
    }
}

@MainActor @Test func theThirtySecondsDoNotCutARequestOrAQuestion() {
    for reason in ["talking", "reading", "question", "video", "knock"] {
        let mic = FakeMic()
        let s = wakeState(mic)
        let room = Room(s)
        // checkMicrophoneAudio also looks for silence from the device.
        s.startListening(sendOnPause: true)
        func pass(_ seconds: Double, _ data: Data) {
            for _ in 0..<Int(seconds) {
                room.hear(1, data)
                mic.emit(Data())
                s.checkMicrophoneAudio()
            }
        }
        pass(reason == "reading" ? 27 : 29, quietPCM)
        #expect(s.handsFree)
        switch reason {
        case "talking":
            pass(4, voicePCM)
            #expect(s.handsFree)
            let events = s.session!.connection.sentEvents
            pass(2, quietPCM)
            #expect(s.handsFree && s.session!.connection.sentEvents == events + 1, "it was sent")
        case "reading":
            pass(1, voicePCM)
            pass(5, quietPCM)
            #expect(s.handsFree)
        case "question":
            s.overlay.model.requestConfirm(id: "w", summary: "open Notes", countdown: 15, who: true)
            pass(14, quietPCM)
            #expect(s.handsFree && s.overlay.model.confirm?.id == "w")
            s.overlay.model.answerConfirm(false)
        case "knock": room.hear(0.08, voicePCM)
        default: break
        }
        pass(reason == "video" ? 17 : 8, reason == "video" ? voicePCM : quietPCM)
        #expect(!s.listening, "\(reason): it still ends")
        s.session = nil
    }
}

@MainActor @Test func onlyTheWakePhraseAgainKeepsListening() throws {
    let s = wakeState(FakeMic())
    var now = 0.0
    s.audioClock = { now }
    s.startListening(sendOnPause: true)
    now = 29
    s.session!.events.audioHeard(try JSONDecoder().decode(AudioHeard.self, from: Data(#"{"text":"","close":false}"#.utf8)))
    now = 31
    #expect(s.idleSince == 29 && s.handsFree)
    s.session = nil
}

/// Nobody else can start something then, so a long pause does not end it.
@MainActor @Test func onlyMyVoiceKeepsListeningThroughALongPause() throws {
    let s = wakeState(FakeMic())
    let before = s.onlyMyVoice
    defer { s.onlyMyVoice = before; s.session = nil }
    s.onlyMyVoice = false
    #expect(s.quietLimit == 30)
    s.onlyMyVoice = true
    s.myVoice = nil
    #expect(s.quietLimit == 30)  // it cannot tell voices apart
    s.myVoice = try JSONDecoder().decode(MyVoiceState.self, from: Data(#"{"on":true,"model":true,"profile":true,"learning":false}"#.utf8))
    #expect(s.quietLimit == 600)
}

/// "Yes" said while a noise before it is still being read.
@MainActor @Test func anAnswerWaitsForTheOneBeforeIt() throws {
    let s = wakeState(FakeMic())
    let room = Room(s), client = s.session!, m = s.overlay.model
    m.clock = { [unowned room] in room.now }
    m.injectedReason = { _ in nil }
    var replies = [Bool]()
    m.onConfirm = { _, ok in replies.append(ok) }
    m.requestConfirm(id: "pill", summary: "Close Notes", countdown: 30, voice: true)
    room.now = 1
    m.advance(pointer: .zero, now: 1)
    #expect(s.answerID == "pill")
    room.hear(0.5, voicePCM)
    room.hear(0.7, quietPCM)
    let first = try #require(m.confirm?.recording)
    let sent = client.connection.sentEvents
    room.hear(0.5, voicePCM)
    room.hear(0.7, quietPCM)
    #expect(m.confirm?.recording == first && client.connection.sentEvents == sent)
    func verdict(_ v: String) throws {
        let d = ["confirm_id": "pill", "verdict": v, "recording": try #require(m.confirm?.recording)]
        m.heard(try JSONDecoder().decode(ConfirmHeard.self, from: JSONEncoder().encode(d)))
    }
    try verdict("unclear")
    room.hear(0.04, quietPCM)
    #expect(client.connection.sentEvents == sent + 1 && m.confirm?.recording != nil && m.confirm?.recording != first)
    try verdict("yes")
    #expect(replies == [true] && m.confirm == nil)
    s.session = nil
}

/// A typed task runs while the app waits for the phrase: "stop" must reach the brain.
@MainActor @Test func aStopIsHeardWhileWaitingAndATaskRuns() throws {
    let s = wakeState(FakeMic())
    let room = Room(s), client = s.session!
    s.wakeEnabled = true
    s.tasks = [TaskRecord(id: "t", title: "Open Notes", state: "active", started: Date(), mode: "dryRun")]
    let sent = client.connection.sentEvents
    room.hear(1, voicePCM)
    room.hear(1.4, quietPCM)
    #expect(client.connection.sentEvents == sent + 1)
    try room.woke("open Mail")  // a late hit starts nothing over a running task
    #expect(!s.listening && s.waitingForWake)
    s.wakeEnabled = false
}

/// Dec 27: the user types while music plays. Nothing is heard then, the music
/// is not made quieter, and "Hey Freefall" works again after it.
@MainActor @Test func nothingIsHeardWhileMusicPlays() {
    let loud = [Int16](repeating: 3000, count: 960).withUnsafeBytes { Data($0) }
    let quiet = [Int16](repeating: 20, count: 960).withUnsafeBytes { Data($0) }
    let mic = FakeMic()
    let s = wakeState(mic)
    var now = 0.0, seq: UInt32 = 0
    func hear(_ data: Data, _ seconds: Double) {
        for _ in 0..<Int(seconds / 0.04) { now += 0.04; seq += 1; s.captureChunk(data, seq: seq, time: now) }
    }
    s.wakeEnabled = true
    s.startWaiting()
    #expect(s.waitingForWake)
    s.otherPlayers = { [5] }
    hear(quiet, 4)
    #expect(!s.musicPlays, "an app that is open without a sound")
    s.otherPlayers = { [5, 7] }
    hear(loud, 8)  // it has to be heard for longer than a word
    #expect(s.musicPlays && !mic.removesEcho)
    s.dropWake()
    hear(loud, 400)
    #expect(s.musicPlays && s.wakeLine.isEmpty && s.wakeRecording == nil && !mic.removesEcho)
    hear(quiet, 4)
    #expect(!s.musicPlays, "paused, though the app is still open")
    hear(loud, 1); hear(quiet, 2)
    #expect(s.wakeRecording != nil || !s.wakeLine.isEmpty, "it listens again")
    s.stopWaiting()
    s.wakeEnabled = false
}

/// Dec 26: a song without a pause made one recording of 51 seconds, and
/// everything the user said in it was lost.
@MainActor @Test func aSongOnThisMacIsTakenOutOfTheMicrophone() {
    let loud = [Int16](repeating: 600, count: 960).withUnsafeBytes { Data($0) }
    let quiet = [Int16](repeating: 20, count: 960).withUnsafeBytes { Data($0) }
    let mic = FakeMic()
    let s = wakeState(mic)
    var now = 0.0, seq: UInt32 = 0
    func hear(_ data: Data, _ seconds: Double) {
        for _ in 0..<Int(seconds / 0.04) { now += 0.04; seq += 1; s.captureChunk(data, seq: seq, time: now) }
    }
    s.startListening(sendOnPause: true)
    s.micByHand = true  // the user clicked the microphone
    #expect(s.handsFree)
    s.otherPlayers = { [5] }  // a remote desktop keeps the speakers open all day
    hear(quiet, 4)
    for _ in 0..<4 { hear(loud, 1.2); hear(quiet, 0.8) }
    #expect(!mic.removesEcho, "the user talks, and nothing plays")
    s.otherPlayers = { [5, 7] }
    hear(quiet, 0.8)
    s.otherPlayers = { [5] }
    hear(quiet, 2)
    #expect(!mic.removesEcho, "only a short sound")
    s.otherPlayers = { [5, 7] }
    hear(quiet, 3)
    #expect(mic.removesEcho, "a song started, its first seconds are quiet")
    hear(quiet, 200)
    #expect(mic.removesEcho, "it is still playing")
    s.otherPlayers = { [5] }
    hear(quiet, 8)
    #expect(!mic.removesEcho, "it stopped, the remote desktop did not")
    s.otherPlayers = { [5, 8] }
    hear(quiet, 330)
    #expect(!mic.removesEcho, "that app plays nothing that can be heard here")
    let louder = [Int16](repeating: 2400, count: 960).withUnsafeBytes { Data($0) }
    for _ in 0..<100 { hear(loud, 0.2); hear(louder, 0.2) }  // longer than anybody talks without a pause
    #expect(mic.removesEcho, "now it does")
    s.stopListening(resumeWake: false)
}
