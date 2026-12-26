import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Push to talk always has a path that works: when the brain's speech paths
/// fail, Apple's on-device speech transcribes the app's own copy. A fake
/// recognizer stands in for Apple's; no microphone, no window, no network.
final class FakeRecognizer: OnDeviceRecognizer {
    var onDevice: Bool
    var allowed: Bool
    var result: Result<String, Error>
    var heard: [Data] = []
    var never = false  // no result comes, as when Apple does not call back
    var open: (() -> Void)?  // lets a held result through, cancelled or not
    var hold = false

    init(onDevice: Bool = true, allowed: Bool = true, result: Result<String, Error> = .success("open safari")) {
        self.onDevice = onDevice
        self.allowed = allowed
        self.result = result
    }

    func supportsOnDevice(_ locale: Locale) -> Bool { onDevice }
    func authorize() async -> Bool { allowed }
    func transcribe(_ pcm: Data, locale: Locale) async throws -> String {
        heard.append(pcm)
        if never { return try await Recognition.run { _ in {} } }
        if hold { await withCheckedContinuation { c in open = { c.resume() } } }
        return try result.get()
    }
}

@MainActor @Suite struct OnDeviceSpeechTests {
    @Test func theOrderIsConfiguredThenDownloadedThenAppleThenSetUp() {
        #expect(SpeechFallback.order == [.configured, .downloadedLocal, .appleOnDevice, .setUp])
    }

    @Test func appleIsChosenOnlyWhenTheBrainAskedAndItRunsOnDevice() async {
        let en = Locale(identifier: "en-US")
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: FakeRecognizer(), locale: en, hasAudio: true)
            == .appleOnDevice)
        #expect(await SpeechFallback.choose(brainAsked: false, recognizer: FakeRecognizer(), locale: en, hasAudio: true)
            == .setUp)
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: nil, locale: en, hasAudio: true) == .setUp)
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: FakeRecognizer(), locale: en, hasAudio: false)
            == .setUp)
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: FakeRecognizer(allowed: false), locale: en,
                                            hasAudio: true) == .setUp)
    }

    @Test func aLanguageWithoutOnDeviceRecognitionNeverGoesToAServer() async {
        let r = FakeRecognizer(onDevice: false)
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: r, locale: Locale(identifier: "xx"),
                                            hasAudio: true) == .setUp)
        #expect(r.heard.isEmpty)
    }

    @Test func theRealRequestIsAlwaysOnDevice() {
        let request = AppleOnDeviceSpeech.request()
        #expect(request.requiresOnDeviceRecognition)
        #expect(!request.shouldReportPartialResults)
    }

    @Test func pushToTalkPCMBecomesA24kMonoBuffer() throws {
        let pcm = PCMChunker.littleEndian([1, -2, 300])
        let b = try #require(AppleOnDeviceSpeech.buffer(pcm))
        #expect(b.format.sampleRate == 24_000 && b.format.channelCount == 1)
        #expect(b.frameLength == 3)
        let s = try #require(b.int16ChannelData?[0])
        #expect([s[0], s[1], s[2]] == [1, -2, 300])
        #expect(AppleOnDeviceSpeech.buffer(Data()) == nil)
    }

    @Test func theLocaleIsTheVoiceLanguageElseTheMacs() {
        #expect(SpeechFallback.locale(voiceLanguage: "fr").identifier == "fr")
        #expect(SpeechFallback.locale(voiceLanguage: "") == Locale.current)
    }

    // MARK: - Through the session

    func session(_ r: FakeRecognizer?) -> (ClientSession, () -> [Envelope], () -> [ErrorEvent]) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.inputTap = false
        cfg.captureEnabled = false
        cfg.onDeviceSpeech = r
        let s = ClientSession(config: cfg, overlay: OverlayController())
        var sent: [Envelope] = []
        var errors: [ErrorEvent] = []
        s.connection.sentTap = { sent.append($0) }
        s.events.error = { errors.append($0) }
        return (s, { sent }, { errors })
    }

    func audioError(_ s: ClientSession, fallback: Bool?) {
        var data: JSONValue = ["code": .string("audio"), "message": .string("No key for OpenAI speech. See Settings.")]
        if let fallback { data = ["code": .string("audio"), "message": data["message"]!, "speech_fallback": .bool(fallback)] }
        s.handle(Envelope(type: EventType.error, ts: 0, data: data))
    }

    func talk(_ s: ClientSession) {
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([100, -100, 200]), seq: 1)
        s.sendAudio(PCMChunker.littleEndian([50]), seq: 2)
        s.endAudio()
    }

    func waitFor(_ done: () -> Bool) async throws {
        for _ in 0..<200 where !done() { try await Task.sleep(nanoseconds: 5_000_000) }
    }

    @Test func aRecordingTheBrainCouldNotTranscribeIsSentAsTextFromAppleOnDevice() async throws {
        let r = FakeRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { sent().contains { $0.type == EventType.inputTextAppend } }
        let text = try #require(sent().last { $0.type == EventType.inputTextAppend })
        #expect(text.data["text"]?.string == "open safari")
        #expect(text.data["spoken"]?.bool == true)  // handled as speech: a stop word stops
        #expect(r.heard == [PCMChunker.littleEndian([100, -100, 200, 50])])  // the whole recording, once
        #expect(errors().isEmpty)
        #expect(s.talkPCM.isEmpty)  // not kept after use
    }

    @Test func whenAppleCannotHearItTheBrainsMessageShows() async throws {
        let (s, sent, errors) = session(FakeRecognizer(result: .failure(OnDeviceSpeechError.nothingHeard)))
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { !errors().isEmpty }
        #expect(errors().map(\.message) == ["No key for OpenAI speech. See Settings."])
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
    }

    @Test func withoutTheBrainsFlagNothingIsTranscribedHere() {
        let r = FakeRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: nil)
        #expect(errors().count == 1 && r.heard.isEmpty)
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
    }

    @Test func aLateFailureNeverTakesANewerRecording() async throws {
        let r = FakeRecognizer()
        let (s, sent, errors) = session(r)
        func fail(_ id: String?) {
            var d: [String: JSONValue] = ["code": .string("audio"), "message": .string("failed"), "speech_fallback": .bool(true)]
            if let id { d["recording"] = .string(id) }
            s.handle(Envelope(type: EventType.error, ts: 0, data: .object(d)))
        }
        talk(s)
        let first = try #require(sent().last { $0.type == EventType.inputAudioEnd }?.data["recording"]?.string)
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7]), seq: 3)
        fail(first)
        fail(nil)  // a brain that does not name it: never while one is being made
        #expect(errors().count == 2 && s.talkPCM == PCMChunker.littleEndian([7]))
        s.endAudio()
        fail(first)
        #expect(errors().count == 3 && s.talkPCM == PCMChunker.littleEndian([7]))
        let second = try #require(sent().last { $0.type == EventType.inputAudioEnd }?.data["recording"]?.string)
        #expect(second != first)
        fail(second)
        try await waitFor { sent().contains { $0.type == EventType.inputTextAppend } }
        #expect(r.heard == [PCMChunker.littleEndian([7])] && errors().count == 3)
    }

    @Test func aClientWithoutTheRecognizerKeepsNoAudio() {
        let (s, _, errors) = session(nil)
        talk(s)
        #expect(s.talkPCM.isEmpty)
        audioError(s, fallback: true)
        #expect(errors().count == 1)
    }

    @Test func eachPushToTalkStartsAFreshCopy() {
        let (s, _, _) = session(FakeRecognizer())
        talk(s)
        s.beginTalk()
        #expect(s.talkPCM.isEmpty)
        s.sendAudio(PCMChunker.littleEndian([7]), seq: 3)
        #expect(s.talkPCM == PCMChunker.littleEndian([7]))
        s.endAudio()
        s.sendAudio(PCMChunker.littleEndian([8]), seq: 4)  // after release (Live streams this way): not kept
        #expect(s.talkPCM == PCMChunker.littleEndian([7]))
    }

    @Test func aTranscriptThatComesAfterStopIsNotSent() async throws {
        for end in ["stop", "new recording", "close"] {
            let r = FakeRecognizer()
            r.hold = true
            let (s, sent, errors) = session(r)
            talk(s)
            audioError(s, fallback: true)
            try await waitFor { r.open != nil }
            switch end {
            case "stop": s.userStop()
            case "close": s.close()
            default: s.beginTalk()
            }
            let stopped = s.stopped
            r.open?()
            try await Task.sleep(nanoseconds: 100_000_000)
            #expect(!sent().contains { $0.type == EventType.inputTextAppend }, "\(end)")
            #expect(errors().isEmpty && s.stopped == stopped)
        }
    }

    @Test func aRecognizerThatNeverAnswersEndsWithTheBrainsMessage() async throws {
        let r = FakeRecognizer()
        r.never = true
        let (s, sent, errors) = session(r)
        s.fallbackGrace = 0.05
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { !errors().isEmpty }
        #expect(errors().count == 1)
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
    }

    @Test func cancellingARecognitionStopsItOnce() async throws {
        var stops = 0
        var late: Recognition.Finish?
        let t = Task { @MainActor in
            try await Recognition.run { finish in
                late = finish
                return { stops += 1 }
            }
        }
        try await waitFor { late != nil }
        t.cancel()
        await #expect(throws: CancellationError.self) { try await t.value }
        late?(.success("too late"))
        #expect(stops == 1)
        #expect(try await Recognition.run { finish in finish(.success("now")); return {} } == "now")
    }

    @Test func aDiscardedRecordingIsNotKept() {
        let (s, _, _) = session(FakeRecognizer())
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7]), seq: 1)
        var end = AudioEnd()
        end.discard = true
        s.endAudio(end)
        #expect(s.talkPCM.isEmpty)
    }
}

@Suite struct BrainConnectionLifetimeTests {
    @Test func aClosedOrFailedConnectionIsReleased() async throws {
        // A local socket that never answers the handshake.
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        defer { Darwin.close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        var size = socklen_t(MemoryLayout<sockaddr_in>.size)
        let port: UInt16? = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { p in
                Darwin.bind(fd, p, size) == 0 && listen(fd, 4) == 0 && getsockname(fd, p, &size) == 0
            }
        } ? UInt16(bigEndian: addr.sin_port) : nil
        let silent = try #require(port)
        for (port, closes) in [(silent, true), (1, false), (1, true)] {
            weak var gone: BrainConnection?
            do {
                let c = BrainConnection(url: URL(string: "ws://127.0.0.1:\(port)/v1/session")!)
                gone = c
                c.connect()
                try await Task.sleep(nanoseconds: 50_000_000)
                if closes { c.close() }
            }
            for _ in 0..<400 where gone != nil { try await Task.sleep(nanoseconds: 5_000_000) }
            #expect(gone == nil, "port \(port == 1 ? "refused" : "silent"), closed \(closes)")
        }
    }
}
