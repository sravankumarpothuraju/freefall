import AudioToolbox
import AVFoundation
import Combine
import Foundation
import FreefallCore

/// Converts any PCM buffer to 24 kHz mono 16-bit little-endian samples.
public final class PCMConverter {
    public static let outputFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000, channels: 1, interleaved: true)!
    let converter: AVAudioConverter

    public init?(from input: AVAudioFormat) {
        guard let c = AVAudioConverter(from: input, to: Self.outputFormat) else { return nil }
        // A discrete microphone layout has no speaker positions for a mono
        // downmix. Core Audio may return full buffers of zeros in that case.
        // Take the first input channel, leaving standard layouts unchanged.
        if input.channelCount > 1,
           input.channelLayout?.layoutTag == (kAudioChannelLayoutTag_DiscreteInOrder | input.channelCount) {
            c.channelMap = [0]
        }
        converter = c
    }

    public func convert(_ buffer: AVAudioPCMBuffer) -> [Int16] {
        let ratio = Self.outputFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 32)
        guard let out = AVAudioPCMBuffer(pcmFormat: Self.outputFormat, frameCapacity: capacity) else { return [] }
        var fed = false
        var err: NSError?
        converter.convert(to: out, error: &err) { _, status in
            if fed {
                status.pointee = .noDataNow
                return nil
            }
            fed = true
            status.pointee = .haveData
            return buffer
        }
        guard err == nil, let p = out.int16ChannelData else { return [] }
        return Array(UnsafeBufferPointer(start: p[0], count: Int(out.frameLength)))
    }
}

/// Collects samples and emits fixed-size chunks (default 40 ms at 24 kHz).
public struct PCMChunker {
    public let samplesPerChunk: Int
    var pending: [Int16] = []

    public init(chunkMs: Int = 40, sampleRate: Int = 24_000) {
        precondition((20...40).contains(chunkMs), "chunks are 20-40 ms")
        samplesPerChunk = sampleRate * chunkMs / 1000
    }

    /// Little-endian PCM16 chunks ready to send.
    public mutating func push(_ samples: [Int16]) -> [Data] {
        pending += samples
        var out: [Data] = []
        while pending.count >= samplesPerChunk {
            let chunk = pending.prefix(samplesPerChunk)
            pending.removeFirst(samplesPerChunk)
            out.append(Self.littleEndian(Array(chunk)))
        }
        return out
    }

    public mutating func flush() -> Data? {
        guard !pending.isEmpty else { return nil }
        defer { pending.removeAll() }
        return Self.littleEndian(pending)
    }

    public static func littleEndian(_ s: [Int16]) -> Data {
        var d = Data(capacity: s.count * 2)
        for v in s {
            let u = UInt16(bitPattern: v)
            d.append(UInt8(u & 0xFF))
            d.append(UInt8(u >> 8))
        }
        return d
    }
}

/// RMS level in 0...1 (dBFS -50...0 mapped linearly), drives the listening rings.
public enum AudioLevel {
    public static func rms(_ s: [Int16]) -> Double {
        guard !s.isEmpty else { return 0 }
        var sum = 0.0
        for v in s { let f = Double(v) / 32768; sum += f * f }
        return (sum / Double(s.count)).squareRoot()
    }

    public static func level(_ s: [Int16]) -> Double {
        let r = rms(s)
        guard r > 0 else { return 0 }
        let db = 20 * log10(r)
        return min(1, max(0, (db + 50) / 50))
    }
}

/// Request access without opening an audio stream.
@MainActor
public final class MicrophonePermission: ObservableObject {
    @Published public private(set) var status: AVAuthorizationStatus
    @Published public private(set) var requesting = false
    private let readStatus: () -> AVAuthorizationStatus
    private let request: () async -> Bool

    public convenience init() {
        self.init(readStatus: { MicStreamer.permission },
                  request: { await AVCaptureDevice.requestAccess(for: .audio) })
    }

    init(readStatus: @escaping () -> AVAuthorizationStatus, request: @escaping () async -> Bool) {
        self.readStatus = readStatus
        self.request = request
        status = readStatus()
    }

    public func refresh() {
        let current = readStatus()
        if current != status { status = current }
    }

    public func resolve(openSettings: () -> Void) async {
        guard !requesting else { return }
        refresh()
        guard status == .notDetermined else {
            openSettings()
            return
        }
        requesting = true
        defer { requesting = false }
        _ = await request()
        refresh()
    }
}

/// The microphone stream `AppState` drives. `MicStreamer` is the real one;
/// tests substitute a fake that records calls and feeds synthetic PCM.
public protocol MicrophoneStreaming: AnyObject {
    var onChunk: ((Data) -> Void)? { get set }
    var onLevel: ((Double) -> Void)? { get set }
    var deviceID: UInt32? { get set }
    /// The Core Audio UID of the device last opened; nil when unknown.
    var inputUID: String? { get }
    func start() throws
    /// Open another device in place of the current one. Does nothing while stopped.
    func reopen(on deviceID: UInt32?)
    func stop()
    /// Whether what this Mac plays is taken out of the sound.
    var removesEcho: Bool { get }
    func removeEcho(_ on: Bool)
}

public extension MicrophoneStreaming {
    var removesEcho: Bool { false }
    func removeEcho(_ on: Bool) {}
}

/// While another app plays, macOS takes what this Mac plays out of the
/// microphone: a song has no pause, so a request said over it never ended, and
/// its singer is not the user. Not always on, because that takes a sixth of a
/// processor core (measured), all day.
///
/// On when an app starts to play, off when it stops. The one exception is an
/// app that keeps the speakers open without a sound (a remote desktop, music in
/// headphones): it is known by a quiet room, or by a sound that never moves,
/// like a fan, and left out until it stops.
public struct EchoWatch {
    static let loud = 0.06  // -47 dBFS, more than a quiet room
    static let quiet = 0.03
    /// With it on nobody can hear if that app is silent: look again.
    static let again: TimeInterval = 300
    /// macOS lowers the music while it is on, so each look makes the music
    /// louder for a few seconds. Music that was heard is left alone for longer.
    static let heardAgain: TimeInterval = 3600
    /// The apps that had the speakers open when the room was loud with them.
    private var heard: Set<UInt32> = []
    private var recent: [(at: TimeInterval, level: Double)] = []
    private var asked = -Double.infinity
    private var onSince: TimeInterval?
    private var played = 0.0
    private var last: Set<UInt32> = []
    private var silent: Set<UInt32> = []
    /// Open before anyone listened, or for long: the room tells what they are.
    private var unknown: Set<UInt32>?
    /// Since when each app has the speakers open. A song may begin quietly.
    private var since: [UInt32: TimeInterval] = [:]
    static let quietStart: TimeInterval = 10
    private var cause: Set<UInt32> = []
    /// How loud the room is by itself, once it was heard without music.
    private var room = 0.0
    private var loudHere: Double { max(Self.loud, room + 0.1) }  // 5 dB over it
    private var quietHere: Double { max(Self.quiet, room + 0.05) }
    /// Music moves by more than this within three seconds; a fan does not.
    static let steady = 0.06  // 3 dB
    static let loudestRoom = 0.35
    /// Somebody who talks pauses for a tenth of the time; a song does not.
    static let longerThanTalk: TimeInterval = 15

    public init() {}

    /// One reading; the new setting when it should change. `idle`: nobody is
    /// speaking. `playing`: the other apps that have the speakers open.
    /// `hears`: the sound is not taken out while on, so the room still tells
    /// whether the music can be heard, and nothing has to be looked at again.
    /// `deafens`: nothing is listened to while on. Then an app that opens the
    /// speakers is not enough: its sound has to be heard in the room.
    public mutating func change(level: Double, now: TimeInterval, on: Bool, idle: Bool, hears: Bool = false, deafens: Bool = false,
                                playing: () -> Set<UInt32>) -> Bool? {
        if !on || hears {
            recent.append((now, level))
            recent.removeFirst(recent.firstIndex { now - $0.at <= Self.longerThanTalk } ?? 0)
        }
        guard now - asked >= 1 || now < asked else { return nil }
        asked = now
        let apps = playing()
        defer { last = apps }
        silent.formIntersection(apps)  // one that opens again may play now
        since = Dictionary(uniqueKeysWithValues: apps.map { ($0, since[$0] ?? now) })
        guard !on else {
            let since = onSince ?? now
            if onSince == nil { (onSince, played, recent) = (now, now, []) }
            // The next app may take over before the first one stops.
            cause.formUnion(apps.subtracting(last).subtracting(silent))
            if !apps.isDisjoint(with: cause) { played = now }
            // Between two words the room is heard, between two notes it is not.
            if hears, learnRoom() || (low(3, share: 0.5) ?? 1) < quietHere || deafens && (low(5, share: 0.2) ?? 1) < quietHere {
                silent.formUnion(apps)
                unknown = []
                return false
            }
            // One of them stopped. The others may only keep the speakers open:
            // the room tells, and until then a request is not missed.
            if hears, !apps.isEmpty, !last.subtracting(apps).isDisjoint(with: cause) {
                (unknown, recent) = (apps, [])
                return false
            }
            if hears, now - played < 5 { return nil }
            // One of them stopped: the others may be silent, so look soon.
            let known = !heard.isEmpty && heard.isSubset(of: apps)
            guard idle, now - played >= 5 || now - since >= (known ? Self.heardAgain : Self.again) else { return nil }
            unknown = apps
            return false
        }
        onSince = nil
        var open = unknown ?? apps
        open.formIntersection(apps)
        if deafens { open.formUnion(apps.subtracting(silent)) }
        let still = learnRoom()
        // Between words the room is heard. Slowly up, so music does not become the room.
        if !still, let l = low(8, share: 0.1) { room = room == 0 ? min(l, 0.15) : min(l, room + 0.002) }
        if still || (low(2, share: 0.5) ?? 1) < quietHere {
            let judged = deafens ? open.filter { now - (since[$0] ?? now) >= Self.quietStart } : open
            silent.formUnion(judged)
            open.subtract(judged)
        }
        unknown = open
        // Twice in a row, so a short sound of an app does not count.
        cause = apps.intersection(last).subtracting(silent).subtracting(open)
        if cause.isEmpty, !apps.isEmpty, (low(deafens ? 6 : 4, share: 0.1) ?? 0) >= loudHere, !open.isEmpty { cause = open }
        // Loud without a pause: a silent app is not silent any more.
        if cause.isEmpty, !apps.isEmpty, (low(Self.longerThanTalk, share: 0.1) ?? 0) >= loudHere { cause = apps }
        guard !cause.isEmpty else { return nil }
        heard = (low(1, share: 0.25) ?? 0) >= Self.loud ? apps : []
        return true
    }

    /// True while the sound does not move: that is the room, not music.
    private mutating func learnRoom() -> Bool {
        guard let under = low(3, share: 0.1), let over = low(3, share: 0.9), let l = low(3, share: 0.5),
              over - under < Self.steady, l <= Self.loudestRoom else { return false }
        room = l
        return true
    }

    /// The level that `share` of the last `seconds` stays under; nil before that much was heard.
    private func low(_ seconds: TimeInterval, share: Double) -> Double? {
        guard let end = recent.last?.at else { return nil }
        let levels = recent.filter { end - $0.at <= seconds }.map(\.level).sorted()
        guard Double(levels.count) * 0.04 >= seconds * 0.9 else { return nil }
        return levels[Int(Double(levels.count - 1) * share)]
    }
}

/// Lets the sound of one opened microphone through, from its audio thread.
private final class MicGate: @unchecked Sendable {
    private let lock = NSLock()
    private var isOpen: Bool
    init(open: Bool) { isOpen = open }
    var open: Bool {
        get { lock.withLock { isOpen } }
        set { lock.withLock { isOpen = newValue } }
    }
}

/// Microphone -> 24 kHz mono PCM16 chunks. Starting it opens the mic (and may
/// prompt for permission). Automatic capture checks permission first.
public final class MicStreamer: MicrophoneStreaming {
    var engine = AVAudioEngine()
    private var changed: NSObjectProtocol?
    private var restartsLeft = 0
    var converter: PCMConverter?
    var chunker = PCMChunker()
    public var onChunk: ((Data) -> Void)?
    public var onLevel: ((Double) -> Void)?
    public private(set) var running = false
    /// Core Audio device to open; nil = the system default input.
    public var deviceID: UInt32?
    public private(set) var inputUID: String?
    public private(set) var removesEcho = false
    private var gate = MicGate(open: false)
    private var echoChange = 0
    private var echoFailed = false
    /// Stopped a moment ago and still open: "Hey Freefall" hands the microphone
    /// to the request after it, and opening it with echo removal takes a second.
    private var lingering: UInt32??

    public init() {}

    public static var permission: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }

    public func start() throws {
        guard !running else { return }
        if let device = lingering {
            lingering = nil
            if device == deviceID, engine.isRunning {
                running = true
                gate.open = true
                return
            }
            finish()
        }
        try open()
        running = true
        restartsLeft = Self.restarts
    }

    /// How often a microphone that macOS stopped is opened again, a second
    /// apart, before it is left to the no-audio warning.
    static let restarts = 5

    private func open() throws {
        adopt(try Self.opened(engine, device: deviceID, echo: removesEcho) { [weak self] in self?.handle($0) })
    }

    private struct Opened {
        let engine: AVAudioEngine, gate: MicGate, converter: PCMConverter?, uid: String?
    }

    /// Starts `engine` on the device. Its sound is dropped until `adopt`.
    private static func opened(_ engine: AVAudioEngine, device: UInt32?, echo: Bool,
                               handle: @escaping (AVAudioPCMBuffer) -> Void) throws -> Opened {
        let input = engine.inputNode
        if echo {
            try input.setVoiceProcessingEnabled(true)
            // The user's music goes on as loud as macOS allows.
            input.voiceProcessingOtherAudioDuckingConfiguration = .init(enableAdvancedDucking: false, duckingLevel: .min)
        }
        // With echo removal the unit has two devices; the microphone is on bus 1.
        let uid: String?
        if var id = device, let unit = input.audioUnit,
           AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, echo ? 1 : 0,
                                &id, UInt32(MemoryLayout<UInt32>.size)) == noErr {
            uid = CoreAudioInputs.uid(id)
        } else {
            // None chosen, or it vanished since Settings listed it: the default.
            uid = CoreAudioInputs.defaultUID()
        }
        let fmt = tapFormat(hardware: input.inputFormat(forBus: 0), node: input.outputFormat(forBus: 0))
        let gate = MicGate(open: false)
        input.installTap(onBus: 0, bufferSize: 1024, format: fmt) { buf, _ in if gate.open { handle(buf) } }
        do {
            try engine.start()
        } catch {
            // Left in place, this tap makes the next start install a second
            // one on bus 0, and AVAudioEngine raises an uncaught exception.
            input.removeTap(onBus: 0)
            throw error
        }
        return Opened(engine: engine, gate: gate, converter: PCMConverter(from: fmt), uid: uid)
    }

    private func adopt(_ new: Opened) {
        engine = new.engine
        converter = new.converter
        inputUID = new.uid
        gate = new.gate
        gate.open = true
        // Another app starting a call, or a headset, changes the audio setup.
        // macOS then stops this engine without an error: the app kept saying
        // it was listening and heard nothing until it was restarted.
        changed = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main
        ) { [weak self] _ in self?.reopen() }
    }

    /// Opened beside the running one and then put in its place, so nothing said is missed.
    public func removeEcho(_ on: Bool) {
        guard running, on != removesEcho, !(on && echoFailed) else { return }
        removesEcho = on
        echoChange += 1
        let change = echoChange, device = deviceID
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let new = try? Self.opened(AVAudioEngine(), device: device, echo: on) { [weak self] in self?.handle($0) }
            DispatchQueue.main.async {
                guard let self, self.running, self.echoChange == change, let new else {
                    if let new {
                        new.engine.inputNode.removeTap(onBus: 0)
                        new.engine.stop()
                        Self.retire(new.engine)
                    }
                    if let self, self.echoChange == change, new == nil {  // the old one is still open
                        self.removesEcho = !on
                        self.echoFailed = on
                    }
                    return
                }
                self.close()
                self.adopt(new)
            }
        }
    }

    /// The microphone is really off; the next start is the plain, quick one.
    private func finish() {
        lingering = nil
        close()
        engine = AVAudioEngine()
        removesEcho = false
    }

    /// Letting go of an engine can wait for macOS, which can wait for the main
    /// thread: the app then hung. So the last hold on it ends somewhere else.
    private static func retire(_ engine: AVAudioEngine) {
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 2) { withExtendedLifetime(engine) {} }
    }

    private func close() {
        gate.open = false
        if let changed { NotificationCenter.default.removeObserver(changed) }
        changed = nil
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        converter = nil
        Self.retire(engine)
    }

    /// Open the microphone again after macOS stopped it. Only while someone
    /// has it open: a mic that was turned off stays off.
    func reopen() {
        guard running, !engine.isRunning else { return }
        // Echo removal changes the audio setup itself, a moment after it opens.
        // A new engine would do so again, without end: start this one again.
        if removesEcho, (try? engine.start()) != nil { return }
        close()
        engine = AVAudioEngine()  // the old one keeps the old device's format
        retry()
    }

    public func reopen(on deviceID: UInt32?) {
        guard running else { return }
        self.deviceID = deviceID
        echoChange += 1
        echoFailed = false
        close()
        engine = AVAudioEngine()
        restartsLeft = Self.restarts
        retry()
    }

    private func retry() {
        guard running, !engine.isRunning else { return }
        do {
            try open()
            restartsLeft = Self.restarts
        } catch {
            guard restartsLeft > 0 else { return }
            restartsLeft -= 1
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in self?.retry() }
        }
    }

    /// The format the microphone tap is installed with: the input hardware's
    /// own (public #1207). After a switch to the saved device, the node's
    /// output format can still carry the output device's rate (44.1 kHz with
    /// the input at 48 kHz), and installTap then raises "format mismatch" and
    /// the mic never starts. `PCMConverter` resamples either way. The node's
    /// format stays the fallback when the hardware reports none.
    static func tapFormat(hardware: AVAudioFormat, node: AVAudioFormat) -> AVAudioFormat {
        hardware.sampleRate > 0 && hardware.channelCount > 0 ? hardware : node
    }

    public func stop() {
        guard running else { return }
        running = false
        echoChange += 1
        if removesEcho {
            gate.open = false
            lingering = .some(deviceID)
            let change = echoChange
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { [weak self] in
                guard let self, !self.running, self.echoChange == change, self.lingering != nil else { return }
                self.finish()
            }
        } else {
            close()
        }
        if let tail = chunker.flush() { onChunk?(tail) }
    }

    /// Public so tests can feed generated buffers without a microphone.
    public func handle(_ buf: AVAudioPCMBuffer) {
        if converter == nil { converter = PCMConverter(from: buf.format) }
        guard let samples = converter?.convert(buf), !samples.isEmpty else { return }
        onLevel?(AudioLevel.level(samples))
        for c in chunker.push(samples) { onChunk?(c) }
    }
}

/// Decides when a request spoken after a click on the mic is over: speech was
/// heard, then a pause. Fed the ring levels (0...1, -50...0 dBFS). The room's
/// own noise sets the bar, so a fan does not keep the mic open. Pure and
/// clock-injected. Holding the talk keys never uses it: the release decides.
public struct TalkPause: Equatable, Sendable {
    /// Long enough for a breath between words.
    public static let pause: TimeInterval = 1.2
    /// The sentence so far is not finished: time to think of the rest.
    static let thinking: TimeInterval = 2.4
    /// Nothing said for this long after the click: stop, and say so.
    public static let giveUp: TimeInterval = 8
    /// Speech this short is a click or a knock, not a request.
    static let minSpeech: TimeInterval = 0.25
    static let overNoise = 0.12  // 6 dB
    static let quietest = 0.1  // -45 dBFS
    /// This far under the speaker's own loudness is not that speaker.
    static let underSpeech = 0.3  // 15 dB
    /// A microphone that is starting up delivers silence. That is not the room.
    static let warmUp: TimeInterval = 0.3

    /// Waiting for "yes" or "no": one quick word counts, and nothing follows it.
    public var answer = false
    private var needed: TimeInterval { answer ? 0.12 : Self.minSpeech }

    private var startedAt: TimeInterval?
    private var last: TimeInterval?
    /// Starts at a normal room, so someone who talks at once is not the noise.
    private var slow = 0.25
    /// The quietest moments of the last three seconds, once there are three.
    private var room = 0.0
    private var floor: Double { max(slow, room) }
    /// How loud the speaker is. Climbs over a syllable, so a knock barely moves it.
    private var loudness = 0.0
    private var spoken: TimeInterval = 0
    /// The last seconds, to find a noise that started later: between words a
    /// voice drops to the room, a fan or a hum never does.
    private struct Reading: Equatable { let at: TimeInterval, level: Double, dt: TimeInterval, seq: UInt32, counted: Bool }
    private var recent: [Reading] = []
    static let window: TimeInterval = 3
    /// The noise found this way stays under clear speech, so nobody has to shout.
    static let loudestNoise = 0.35  // -32 dBFS
    private var lastSpeech: TimeInterval?
    private var speechSeq: UInt32 = 0
    public var hasSpeech: Bool { spoken >= needed }
    public var speechStarted: Bool { lastSpeech != nil }
    public var shortPauseSeq: UInt32?
    private var moreSeq: UInt32?

    public init() {}

    public mutating func take(_ hint: ShortPause) {
        if hint.more == true { moreSeq = hint.seq } else { shortPauseSeq = hint.seq }
    }

    /// For the next request on the same open microphone: the room it learned
    /// stays, so a fan is not taken for a voice again.
    public func next() -> TalkPause {
        var next = TalkPause()
        next.slow = min(max(floor, next.slow), Self.loudestNoise)
        return next
    }

    /// One level reading. True when the request is over.
    public mutating func ends(level: Double, now: TimeInterval, seq: UInt32 = 0) -> Bool {
        let start = startedAt ?? now
        startedAt = start
        let dt = min(max(now - (last ?? now), 0), 0.2)
        last = now
        // Follows quiet at once and noise that starts later slowly.
        if now - start >= Self.warmUp { slow = min(level, slow + 0.005 * dt) }
        loudness = max(loudness, min(level, loudness + 2 * dt))
        let counted = level > max(floor + Self.overNoise, Self.quietest, loudness - Self.underSpeech)
        if counted {
            spoken += dt
            lastSpeech = now
        }
        // Even a softer continuation cancels the shortcut. The level arrives
        // before the chunks for this microphone buffer.
        if level > max(floor + Self.overNoise, Self.quietest) { speechSeq = seq }
        learnRoom(Reading(at: now, level: level, dt: dt, seq: seq, counted: counted), from: start + Self.warmUp)
        guard spoken >= needed, let heard = lastSpeech else { return now - start >= Self.giveUp }
        // A delayed hint must cover the most recent speech in this recording.
        let covers = { [speechSeq] (hint: UInt32?) in hint.map { $0 > speechSeq && $0 <= seq } ?? false }
        // The newest one knows the most of what was said.
        let more = covers(moreSeq) && (moreSeq ?? 0) >= (shortPauseSeq ?? 0)
        return now - heard >= (answer ? 0.5 : more ? Self.thinking : covers(shortPauseSeq) ? 0.5 : Self.pause)
    }

    /// The quietest moments of the last three seconds are the room. When they
    /// are louder than it was, what counted as speech is judged again.
    private mutating func learnRoom(_ reading: Reading, from settled: TimeInterval) {
        recent.append(reading)
        guard let first = recent.first, reading.at - first.at >= Self.window else { return }
        recent.removeFirst(recent.firstIndex { reading.at - $0.at <= Self.window } ?? 0)
        let levels = recent.filter { $0.at >= settled }.map(\.level).sorted()
        guard !levels.isEmpty else { return }
        let before = floor
        room = min(levels[levels.count / 20], Self.loudestNoise)
        guard floor > before else { return }
        let bar = max(floor + Self.overNoise, Self.quietest)
        let noise = recent.filter { $0.counted && $0.level <= bar }
        guard !noise.isEmpty else { return }
        recent = recent.map { Reading(at: $0.at, level: $0.level, dt: $0.dt, seq: $0.seq, counted: $0.counted && $0.level > bar) }
        spoken = max(0, spoken - noise.reduce(0) { $0 + $1.dt })
        // The last word may be from before these seconds.
        if let last = recent.last(where: \.counted) {
            lastSpeech = last.at
            speechSeq = recent.last { $0.level > bar }?.seq ?? last.seq
        } else if let first = recent.first {
            lastSpeech = spoken >= needed ? first.at : nil
            speechSeq = min(speechSeq, first.seq)
        }
    }
}

/// Watches whether PCM is still arriving while capture is active. Pure and
/// clock-injected so tests can drive stalls and recoveries without waiting.
/// Any PCM counts, including silence: only missing callbacks are a stall.
public struct MicrophoneAudioWatch: Equatable, Sendable {
    public static let defaultTimeout: TimeInterval = 2.0
    public let timeout: TimeInterval
    private var startedAt: TimeInterval?
    private var lastPCM: TimeInterval?
    private var warned = false

    public init(timeout: TimeInterval = Self.defaultTimeout) { self.timeout = timeout }

    public var isActive: Bool { startedAt != nil }

    public mutating func start(now: TimeInterval) {
        startedAt = now
        lastPCM = nil
        warned = false
    }

    public mutating func stop() {
        startedAt = nil
        lastPCM = nil
        warned = false
    }

    /// A PCM callback arrived. Returns true when this ends a stall that was
    /// already warned about, so the caller can clear the warning once.
    @discardableResult
    public mutating func pcm(now: TimeInterval) -> Bool {
        guard startedAt != nil else { return false }
        lastPCM = now
        let recovered = warned
        warned = false
        return recovered
    }

    /// While a warned stall goes on: seconds since the last PCM (or since
    /// capture started). nil when there is no warned stall.
    public func stalledFor(now: TimeInterval) -> TimeInterval? {
        guard let start = startedAt, warned else { return nil }
        return now - (lastPCM ?? start)
    }

    /// True once per stall, when no PCM arrived for `timeout` seconds since
    /// capture started or the last callback.
    public mutating func check(now: TimeInterval) -> Bool {
        guard let start = startedAt, !warned else { return false }
        guard now - (lastPCM ?? start) >= timeout else { return false }
        warned = true
        return true
    }
}
