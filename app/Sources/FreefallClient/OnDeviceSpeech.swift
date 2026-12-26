import AVFoundation
import Foundation
import Speech

/// Push to talk's last speech path: Apple's speech recognizer, on this Mac
/// only. The brain tries the configured speech-to-text, then a speech model
/// downloaded on this computer. When neither can transcribe (no key, voice
/// kept local, model not ready, the service failed), its `audio` error carries
/// `speech_fallback`, and the app transcribes its own copy of the recording
/// here. `requiresOnDeviceRecognition` is always set, and a language macOS
/// cannot recognize on device is never sent to Apple's servers instead: the
/// original error stands.
public protocol OnDeviceRecognizer: AnyObject {
    /// macOS can recognize `locale` on this Mac without the network.
    func supportsOnDevice(_ locale: Locale) -> Bool
    /// Speech Recognition is allowed (asks macOS once when undecided).
    func authorize() async -> Bool
    /// 24 kHz mono PCM16 (what push to talk records) to text, on device.
    func transcribe(_ pcm: Data, locale: Locale) async throws -> String
}

public enum SpeechFallback {
    /// What push to talk does after the brain's own speech paths failed.
    public enum Choice: Equatable {
        case appleOnDevice
        /// Nothing on this Mac can transcribe it: show the brain's message,
        /// which names what to set up.
        case setUp
    }

    /// The paths in the order they are tried. The first two run in the brain.
    public enum Path: String, CaseIterable {
        case configured, downloadedLocal, appleOnDevice, setUp
    }

    public static let order: [Path] = [.configured, .downloadedLocal, .appleOnDevice, .setUp]

    /// Said once per session the first time Apple's speech is used.
    public static let notice = "Using Apple's on-device speech until your speech setting works (Settings > Voice)."

    /// The most audio kept for the fallback: the brain's own cap (120 s at
    /// 24 kHz PCM16).
    public static let maxBytes = 120 * 24_000 * 2

    /// How long recognition may take beyond the length of the recording.
    public static let grace: TimeInterval = 15

    /// The transcript, or an error once `seconds` are over. The recognizer
    /// must return when its task is cancelled.
    static func transcribe(_ pcm: Data, with recognizer: OnDeviceRecognizer, locale: Locale,
                           within seconds: TimeInterval) async throws -> String {
        try await withThrowingTaskGroup(of: String.self) { group in
            group.addTask { try await recognizer.transcribe(pcm, locale: locale) }
            group.addTask {
                try await Task.sleep(nanoseconds: UInt64(seconds * 1e9))
                throw OnDeviceSpeechError.tookTooLong
            }
            defer { group.cancelAll() }
            return try await group.next()!
        }
    }

    public static func choose(brainAsked: Bool, recognizer: OnDeviceRecognizer?, locale: Locale,
                              hasAudio: Bool) async -> Choice {
        guard brainAsked, hasAudio, let r = recognizer, r.supportsOnDevice(locale) else { return .setUp }
        return await r.authorize() ? .appleOnDevice : .setUp
    }

    /// The language to recognize: the one set in Settings > Voice, else the
    /// Mac's own.
    public static func locale(voiceLanguage: String) -> Locale {
        voiceLanguage.isEmpty ? Locale.current : Locale(identifier: voiceLanguage)
    }
}

public enum OnDeviceSpeechError: Error, Equatable {
    case notOnDevice
    case noAudio
    case nothingHeard
    case tookTooLong
}

/// The real recognizer. Tests use a fake: nothing here touches the microphone,
/// and recognition only runs on audio push to talk already recorded.
public final class AppleOnDeviceSpeech: OnDeviceRecognizer {
    public init() {}

    public func supportsOnDevice(_ locale: Locale) -> Bool {
        SFSpeechRecognizer(locale: locale)?.supportsOnDeviceRecognition ?? false
    }

    public func authorize() async -> Bool {
        switch SFSpeechRecognizer.authorizationStatus() {
        case .authorized: return true
        case .notDetermined:
            return await withCheckedContinuation { c in
                SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0 == .authorized) }
            }
        default: return false
        }
    }

    /// Never a server request: on device, final result only.
    public static func request() -> SFSpeechAudioBufferRecognitionRequest {
        let r = SFSpeechAudioBufferRecognitionRequest()
        r.requiresOnDeviceRecognition = true
        r.shouldReportPartialResults = false
        return r
    }

    /// Push to talk's PCM16 as a buffer the recognizer takes.
    public static func buffer(_ pcm: Data) -> AVAudioPCMBuffer? {
        let frames = pcm.count / 2
        guard frames > 0,
              let format = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000, channels: 1, interleaved: true),
              let b = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(frames)),
              let dst = b.int16ChannelData?[0] else { return nil }
        b.frameLength = AVAudioFrameCount(frames)
        pcm.withUnsafeBytes { raw in
            for i in 0..<frames { dst[i] = Int16(littleEndian: raw.loadUnaligned(fromByteOffset: i * 2, as: Int16.self)) }
        }
        return b
    }

    public func transcribe(_ pcm: Data, locale: Locale) async throws -> String {
        guard let recognizer = SFSpeechRecognizer(locale: locale), recognizer.supportsOnDeviceRecognition else {
            throw OnDeviceSpeechError.notOnDevice
        }
        guard let buffer = Self.buffer(pcm) else { throw OnDeviceSpeechError.noAudio }
        let request = Self.request()
        request.append(buffer)
        request.endAudio()
        return try await Recognition.run { finish in
            let task = recognizer.recognitionTask(with: request) { result, error in
                if let error {
                    finish(.failure(error))
                } else if let result, result.isFinal {
                    let text = result.bestTranscription.formattedString
                    finish(text.isEmpty ? .failure(OnDeviceSpeechError.nothingHeard) : .success(text))
                }
            }
            return { task.cancel() }
        }
    }
}

/// One recognition that ends with its first result, or at once when the Swift
/// task around it is cancelled: Apple may never call back after that.
final class Recognition: @unchecked Sendable {
    typealias Finish = (Result<String, Error>) -> Void
    private let lock = NSLock()
    private var continuation: CheckedContinuation<String, Error>?
    private var stop: (() -> Void)?
    private var cancelled = false

    /// `begin` starts the work and returns how to cancel it.
    static func run(_ begin: (@escaping Finish) -> () -> Void) async throws -> String {
        let r = Recognition()
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { c in
                r.lock.withLock { r.continuation = c }
                guard !Task.isCancelled else { return r.cancel() }
                let stop = begin { r.finish($0) }
                if r.lock.withLock({ r.stop = stop; return r.cancelled }) { stop() }
            }
        } onCancel: { r.cancel() }
    }

    private func finish(_ result: Result<String, Error>) {
        lock.withLock { defer { continuation = nil }; return continuation }?.resume(with: result)
    }

    private func cancel() {
        lock.withLock { cancelled = true; return stop }?()
        finish(.failure(CancellationError()))
    }
}

/// Resumes a continuation once, whichever callback comes first.
final class Once: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false
    func take() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if done { return false }
        done = true
        return true
    }
}
