import AppKit
import AVFoundation
import Combine
import FreefallClient
import FreefallCore

/// Keep the quarter second before speech. Nothing leaves the buffer until
/// TalkPause has heard enough speech to rule out a tap or a knock.
struct MicUtterance {
    var pause = TalkPause()
    var pcm = Data()
    var streaming = false
    var busy = false
    var after = -Double.infinity

    mutating func append(_ data: Data, level: Double, seq: UInt32, time: Double, working: Bool) -> Bool {
        let started = pause.speechStarted
        let end = pause.ends(level: level, now: time, seq: seq &- 1)
        if !started && pause.speechStarted { busy = working }
        pcm.append(data)
        if !pause.speechStarted && pcm.count > 12000 { pcm.removeFirst(pcm.count - 12000) }
        return end
    }
}

extension AppState {
    func wireVoice(_ client: ClientSession) {
        client.events.escape = { [weak self, weak client] in
            guard let self, self.session === client else { return }
            let active = self.handsFree || self.answerID != nil
            self.endVoiceCapture()
            if active && client?.stopped == false { client?.userStop() }
        }
        client.events.audioHeard = { [weak self, weak client] heard in
            guard let self, self.session === client, self.handsFree else { return }
            if heard.close { self.stopListening() }
            else { self.overlay.model.transcript(heard.text) }
        }
        overlay.model.canHearAnswer = { [weak self] in
            guard let self else { return false }
            return self.sayYes && self.supportsHandsFree && !self.live && self.micAllowed()
                && (!self.listening || self.handsFree)
        }
        overlay.model.replyMuted = { [weak self] in
            self?.playbackMuted(for: 0.5) ?? true
        }
        overlay.model.voiceWindow = { [weak self] id in self?.answerWindow(id) ?? false }
    }

    func observeMic(center: NotificationCenter = NSWorkspace.shared.notificationCenter,
                    distributed: NotificationCenter = DistributedNotificationCenter.default()) {
        observers = [
            NotificationCenter.default.publisher(for: AVCaptureDevice.wasDisconnectedNotification)
                .filter { ($0.object as? AVCaptureDevice)?.hasMediaType(.audio) == true }
                .eraseToAnyPublisher(),
            center.publisher(for: NSWorkspace.willSleepNotification).eraseToAnyPublisher(),
            center.publisher(for: NSWorkspace.sessionDidResignActiveNotification).eraseToAnyPublisher(),
            distributed.publisher(for: .init("com.apple.screenIsLocked")).eraseToAnyPublisher()
        ].map { publisher in
            publisher.receive(on: DispatchQueue.main).sink { [weak self] _ in self?.endVoiceCapture() }
        }
    }

    func releaseTalkKey() {
        if !handsFree && answerID == nil { stopListening() }
    }

    func endVoiceCapture() {
        overlay.model.answerConfirm(false)
        guard handsFree else { return }
        resetUtterance()
        handsFree = false
        listening = false
        releaseMic()
        overlay.model.set(state: .idle, text: "Mic off")
        overlay.model.say("Mic off")
        micSound(false)
    }

    private func releaseMic() {
        observers.removeAll()
        endAudioCapture()
        mic.stop()
        overlay.model.setMicLevel(0)
    }

    private func resetUtterance() {
        if utterance.streaming {
            var end = AudioEnd()
            end.discard = true
            session?.endAudio(end)
        }
        // The first chunk after a boundary can straddle it.
        utterance = MicUtterance(after: audioClock() + 0.04)
    }

    private func playbackMuted(for delay: Double) -> Bool {
        if session?.speaker?.isSpeaking == true || testVoice?.isSpeaking == true { lastPlayback = audioClock() }
        return audioClock() - lastPlayback < delay
    }

    // A pill borrows an open microphone or owns one until the pill ends.
    private func answerWindow(_ id: String?) -> Bool {
        guard id != answerID else { return id != nil }
        resetUtterance()
        answerID = id
        if handsFree { return true }
        guard id != nil else {
            releaseMic()
            return false
        }
        session?.beginTalk(keepForFallback: false)
        mic.deviceID = chosenMicrophone
        beginAudioCapture(requiresLive: false)
        do {
            try mic.start()
            observeMic()
            return true
        } catch {
            answerID = nil
            releaseMic()
            return false
        }
    }

    func captureChunk(_ data: Data, seq: UInt32, time: Double) {
        guard time >= utterance.after else { return }
        let pill = overlay.model.confirm
        if playbackMuted(for: pill == nil ? 0.3 : 0.5) || (pill?.voice == true && answerID == nil) {
            resetUtterance()
            return
        }
        if let id = answerID, pill?.id != id || pill?.recording != nil { return }
        let samples = data.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
        utterance.pause.answer = answerID != nil
        let end = utterance.append(data, level: AudioLevel.level(samples), seq: seq, time: time, working: current != nil)
        guard utterance.pause.hasSpeech else {
            if end { utterance.pause = TalkPause() }
            return
        }
        var recording = AudioEnd()
        if let id = answerID {
            guard end, let token = overlay.model.transcribing(id) else { return }
            recording.confirm_id = id
            recording.recording = token
        } else {
            recording.hands_free = true
            recording.busy = utterance.busy
        }
        session?.sendAudio(utterance.pcm, seq: seq)
        utterance.pcm.removeAll()
        utterance.streaming = true
        if end {
            // As after the mic button: the pointer drifting must not cancel it.
            if recording.hands_free == true && recording.busy != true { session?.sentFromMicButton() }
            session?.endAudio(recording)
            utterance = MicUtterance()
        }
    }
}
