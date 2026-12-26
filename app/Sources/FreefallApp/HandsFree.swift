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
            // Escape is read from every app. While waiting there is nothing to
            // stop, so it only drops what was heard so far.
            if self.waitingForWake {
                self.wakeRecording = nil
                self.resetUtterance()
                return
            }
            let active = self.handsFree || self.answerID != nil
            self.endVoiceCapture()
            if active && client?.stopped == false { client?.userStop() }
            if active { self.startWaiting() }
        }
        client.events.audioWake = { [weak self, weak client] result in
            guard let self, self.session === client, self.waitingForWake,
                  self.wakeRecording == result.recording else { return }
            self.wakeRecording = nil
            self.resetUtterance()
            guard let request = result.request, self.wakeUnavailable == nil,
                  self.current == nil, self.overlay.model.confirm == nil,
                  !self.playbackMuted(for: 0.3) else { return }
            self.startListening(sendOnPause: true, woke: true)
            guard self.handsFree else { return }
            if self.wakeCut {  // half a sentence is not a request
                self.tailSince = self.audioClock()
                self.overlay.model.transcript("Listening. Please say that again.")
                return
            }
            guard !request.isEmpty else { return }
            var end = AudioEnd()
            end.wake_request = request
            client?.sentFromMicButton()
            client?.endAudio(end)
        }
        client.events.audioHeard = { [weak self, weak client] heard in
            guard let self, self.session === client else { return }
            // Before the check below: after push to talk only the wake phrase listens.
            if heard.close, heard.text.lowercased().split(whereSeparator: { !$0.isLetter }) == ["mic", "off"] {
                self.wakePaused = true
                self.stopWaiting()
            }
            guard self.handsFree else { return }
            if heard.close {
                self.stopListening()
            } else { self.overlay.model.transcript(heard.text) }
        }
        client.events.myVoice = { [weak self, weak client] state in
            guard let self, self.session === client else { return }
            self.myVoice = state
            self.learningVoice = false
        }
        overlay.model.canHearAnswer = { [weak self] in
            guard let self else { return false }
            return self.sayYes && self.supportsHandsFree && !self.live && self.voiceSample == nil && self.micAllowed()
                && (!self.listening || self.handsFree)
        }
        overlay.model.replyMuted = { [weak self] in
            self?.playbackMuted(for: 0.5) ?? true
        }
        overlay.model.voiceWindow = { [weak self] id in self?.answerWindow(id) ?? false }
    }

    var wakeUnavailable: String? {
        if live { return "Turn off Live first." }
        if !micAllowed() { return "Allow microphone access in System Settings first." }
        if !supportsHandsFree || status != .connected { return "Connect to a brain with speech recognition on this Mac." }
        if !supportsWake { return "This brain does not support the wake phrase." }
        return nil
    }

    func micClicked() {
        if waitingForWake || listening {
            wakePaused = wakeEnabled
            if waitingForWake { stopWaiting() } else { stopListening() }
        } else {
            wakePaused = false
            micByHand = true
            startListening(sendOnPause: true)
        }
    }

    /// True while a call or a recorder uses the microphone: what is said then is
    /// for that app, and its own voice comes out of the speakers too. Checked
    /// once a second while sound arrives. Talk keys and the mic button still work,
    /// and so does "Stop" while a task runs.
    func anotherAppListens(at time: Double) -> Bool {
        if time - micSharedChecked >= 1 || time < micSharedChecked {
            micSharedChecked = time
            let shared = otherMicApp() != nil
            if shared != micShared { micShared = shared }
        }
        return micShared
    }

    func startWaiting() {
        guard wakeEnabled, !wakePaused, wakeBlocks.isEmpty, !waitingForWake, !listening, voiceSample == nil,
              answerID == nil, !quietSessions, !firstLook, status == .connected, session != nil,
              wakeUnavailable == nil, disclosureAccepted else { return }
        waitingForWake = true
        micByHand = false
        tailSince = nil
        resetUtterance()
        mic.deviceID = chosenMicrophone
        beginAudioCapture(requiresLive: false)
        do {
            try mic.start()
            observeMic()
        } catch {
            stopWaiting()
        }
    }

    func stopWaiting() {
        guard waitingForWake else { return }
        waitingForWake = false
        wakeRecording = nil
        resetUtterance()
        releaseMic()
    }

    func observeMic(center: NotificationCenter = NSWorkspace.shared.notificationCenter,
                    distributed: NotificationCenter = DistributedNotificationCenter.default()) {
        let changes: [(NotificationCenter, Notification.Name, Notification.Name)] = [
            (center, NSWorkspace.willSleepNotification, NSWorkspace.didWakeNotification),
            (center, NSWorkspace.sessionDidResignActiveNotification, NSWorkspace.sessionDidBecomeActiveNotification),
            (distributed, .init("com.apple.screenIsLocked"), .init("com.apple.screenIsUnlocked"))
        ]
        observers = [NotificationCenter.default.publisher(for: AVCaptureDevice.wasDisconnectedNotification)
            .filter { ($0.object as? AVCaptureDevice)?.hasMediaType(.audio) == true }
            .compactMap { ($0.object as? AVCaptureDevice)?.uniqueID }
            .receive(on: DispatchQueue.main).sink { [weak self] uid in self?.inputLost(uid) }]
        for (source, stop, resume) in changes {
            observers.append(source.publisher(for: stop).receive(on: DispatchQueue.main).sink { [weak self] _ in
                self?.wakeBlocks.insert(stop.rawValue)
                self?.discardTalk()
                self?.endLive(notify: true)
                self?.endVoiceCapture()
            })
            observers.append(source.publisher(for: resume).receive(on: DispatchQueue.main).sink { [weak self] _ in
                self?.wakeBlocks.remove(stop.rawValue)
                self?.startWaiting()
            })
        }
    }

    func stopObservingMic() {
        guard !wakeEnabled else { return }
        observers.removeAll()
        wakeBlocks.removeAll()
    }

    /// An audio device was unplugged. When it is the one being heard, listen on
    /// the chosen or default one instead. A closed microphone stays closed.
    func inputLost(_ uid: String) {
        guard uid == mic.inputUID, listening || live || waitingForWake || answerID != nil || voiceSample != nil else { return }
        mic.reopen(on: companion.microphoneUID == uid ? nil : chosenMicrophone)
        stopVoiceSample(keep: false)  // one voice profile, one microphone
        resetUtterance()
    }

    func releaseTalkKey() {
        if !handsFree && answerID == nil { stopListening() }
    }

    func endVoiceCapture() {
        stopVoiceSample(keep: false)
        stopWaiting()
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

    func releaseMic() {
        stopObservingMic()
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
        utterance = MicUtterance(pause: utterance.pause.next(), after: audioClock() + 0.04)
    }

    private func playbackMuted(for delay: Double) -> Bool {
        if session?.speaker?.isSpeaking == true || testVoice?.isSpeaking == true { lastPlayback = audioClock() }
        return audioClock() - lastPlayback < delay
    }

    // A pill borrows an open microphone or owns one until the pill ends.
    private func answerWindow(_ id: String?) -> Bool {
        guard id != answerID else { return id != nil }
        if id != nil { stopWaiting() }
        resetUtterance()
        answerID = id
        if handsFree { return true }
        guard id != nil else {
            releaseMic()
            DispatchQueue.main.async { [weak self] in self?.startWaiting() }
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
        // Not while a task runs: then a spoken "Stop" must work, call or no call.
        if (waitingForWake || handsFree) && answerID == nil && current == nil && !micByHand && anotherAppListens(at: time) {
            wakeRecording = nil
            resetUtterance()
            return
        }
        if waitingForWake {
            if current != nil || pill != nil || playbackMuted(for: 0.3) {
                wakeRecording = nil
                resetUtterance()
                return
            }
            wakeAttempts.removeAll { time - $0 >= 60 }
            guard wakeRecording == nil, wakeAttempts.count < 20 else { return }
        } else if playbackMuted(for: pill == nil ? 0.3 : 0.5) || (pill?.voice == true && answerID == nil) {
            resetUtterance()
            return
        }
        if let id = answerID, pill?.id != id || pill?.recording != nil { return }
        let samples = data.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
        utterance.pause.answer = answerID != nil || pill?.who == true
        let end = utterance.append(data, level: AudioLevel.level(samples), seq: seq, time: time, working: current != nil)
        if waitingForWake {
            let limit = 4 * 24000 * 2
            guard end || utterance.pcm.count >= limit else { return }
            defer { resetUtterance() }
            guard utterance.pause.hasSpeech, wakeUnavailable == nil else { return }
            var burst = AudioEnd()
            wakeRecording = UUID().uuidString
            wakeCut = !end
            burst.recording = wakeRecording
            burst.wake_pcm = utterance.pcm.prefix(limit).base64EncodedString()
            wakeAttempts.append(time)
            session?.endAudio(burst)
            return
        }
        if let since = tailSince, handsFree, answerID == nil {
            // Over at the pause, or when nothing followed the phrase.
            if end || (!utterance.pause.speechStarted && time - since > 0.8) {
                tailSince = nil
                utterance = MicUtterance(pause: utterance.pause.next())
            }
            return
        }
        guard utterance.pause.hasSpeech else {
            // What was sent turned out to be the room, not a voice: drop it.
            if utterance.streaming { resetUtterance() } else if end { utterance.pause = utterance.pause.next() }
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
            utterance = MicUtterance(pause: utterance.pause.next())
        }
    }
}
