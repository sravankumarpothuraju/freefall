import Foundation
import FreefallClient
import FreefallCore
import SwiftUI

/// Only my voice: one minute of reading aloud, sent to the brain on this Mac.
/// The recording lives in memory until then and is never saved.
extension AppState {
    static let sampleSeconds = 60.0
    static let sampleSoftFrom = 40.0  // the last part is read softly

    var canRecordVoice: String? {
        if live { return "Turn off Live first." }
        if !micAllowed() { return "Allow microphone access in System Settings first." }
        if status != .connected || myVoice == nil { return "Connect to a brain with speech recognition on this Mac." }
        if myVoice?.model != true { return "Download the voice model first." }
        if current != nil { return "Wait until the task is done." }
        return nil
    }

    func startVoiceSample() {
        guard voiceSample == nil, !learningVoice, canRecordVoice == nil else { return }
        endVoiceCapture()
        samplePCM = Data()
        voiceSample = 0
        mic.deviceID = chosenMicrophone
        mic.onLevel = nil
        mic.onChunk = { [weak self] chunk in
            DispatchQueue.main.async { self?.addVoiceSample(chunk) }
        }
        do {
            try mic.start()
            observeMic()
        } catch {
            stopVoiceSample(keep: false)
            overlay.model.showError("Microphone unavailable")
        }
    }

    func addVoiceSample(_ chunk: Data) {
        guard voiceSample != nil else { return }
        samplePCM.append(chunk)
        let seconds = Double(samplePCM.count) / 48000  // 24 kHz, 16 bit
        voiceSample = seconds
        if seconds >= Self.sampleSeconds { stopVoiceSample(keep: true) }
    }

    /// Ends the recording. `keep`: make the voice profile from it.
    func stopVoiceSample(keep: Bool) {
        guard voiceSample != nil else { return }
        voiceSample = nil
        let recorded = samplePCM
        samplePCM = Data()
        mic.onChunk = nil
        releaseMic()
        if keep, let session {
            learningVoice = true
            session.setMyVoice(MyVoiceSet(learn: recorded.base64EncodedString()))
        }
        DispatchQueue.main.async { [weak self] in self?.startWaiting() }
    }

    func forgetVoice() {
        onlyMyVoice = false
        session?.setMyVoice(MyVoiceSet(forget: true))
    }
}

struct MyVoiceSection: View {
    @ObservedObject var state: AppState
    @StateObject private var models = SpeechModels()

    static let normal = """
        Hey Freefall, open Notes and start a new note. Save this file, then go back to the last tab. \
        Scroll down a little. Undo that. Put Chrome on the left and the code editor on the right. \
        Today I will solve two problems, review my notes, and take a short walk before dinner. \
        Search for the weather in my city. Close this window. Select the next line and copy it. \
        Go to the next tab, zoom in, and read the first paragraph again.
        """
    static let soft = """
        Now read this part softly, as you would late at night. Open the calendar and show me tomorrow. \
        Turn the volume down. Save. Undo. Go back. Find the word total and select it. Thank you, that is all for today.
        """

    var body: some View {
        Section(header: FormHeader("Only my voice")) {
            Toggle(isOn: $state.onlyMyVoice) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Answer only to my voice")
                    Text("For “Hey Freefall” and when it keeps listening. Other voices and songs start nothing. When unsure, it asks “Was that you?”. “Stop” works from any voice. The talk keys and Live are not checked. This is for comfort, not security: a recording of you can pass, and approvals still ask.")
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            .disabled(!state.onlyMyVoice && !ready)
            if let problem = state.myVoice?.problem, state.onlyMyVoice {
                Text(problem + " Until then, hands-free starts nothing.").font(T.callout).foregroundStyle(P.cutaway)
            }
            model
            if state.myVoice?.model == true { profile }
        }
        .onAppear { models.refresh() }
        .onDisappear { state.stopVoiceSample(keep: false) }
    }

    var ready: Bool { state.myVoice.map { $0.model && $0.profile && $0.problem == nil } ?? false }

    @ViewBuilder var model: some View {
        let m = LocalSpeechModel.myVoice
        HStack(spacing: 8) {
            Text(m.name)
            Text(m.size).font(T.caption).foregroundStyle(P.ink3)
            Spacer()
            switch models.state(m.id) {
            case .checking, .unavailable: EmptyView()
            case .missing, .failed:
                Button("Download") { models.install(m.id) { refresh() } }.disabled(models.needsRuntime)
            case .downloading(let p):
                ProgressView(value: p).frame(width: 110)
                Button("Cancel") { models.cancel() }
            case .ready:
                Button("Remove") {
                    state.onlyMyVoice = false
                    models.remove(m.id)
                }
                .disabled(models.working != nil)
            }
        }
        .onChange(of: models.state(m.id)) { _, now in if now == .missing || now == .ready { refresh() } }
        Text(m.note).font(T.callout).foregroundStyle(P.ink2)
        if case .failed(let why) = models.state(m.id) { Text(why).font(T.callout).foregroundStyle(.red) }
    }

    func refresh() { if state.myVoice != nil { state.session?.setMyVoice(MyVoiceSet()) } }

    @ViewBuilder var profile: some View {
        if let seconds = state.voiceSample {
            let soft = seconds >= AppState.sampleSoftFrom
            ProgressView(value: min(1, seconds / AppState.sampleSeconds))
            Text(soft ? "Now softly:" : "Read this aloud in your normal voice. Start again from the top if you finish early:")
                .font(T.callout).foregroundStyle(P.ink2)
            Text(soft ? Self.soft : Self.normal)
            Button("Cancel") { state.stopVoiceSample(keep: false) }
        } else {
            HStack {
                Text(state.learningVoice ? "Learning your voice…"
                     : state.myVoice?.profile == true ? "Freefall knows your voice." : "Freefall does not know your voice yet.")
                Spacer()
                Button(state.myVoice?.profile == true ? "Record again" : "Record my voice (1 minute)") { state.startVoiceSample() }
                    .disabled(state.learningVoice || state.canRecordVoice != nil)
                if state.myVoice?.profile == true {
                    Button("Delete") { state.forgetVoice() }.disabled(state.learningVoice)
                }
            }
            if let why = state.canRecordVoice { Text(why).font(T.callout).foregroundStyle(P.ink2) }
            if let why = state.myVoice?.failed { Text(why).font(T.callout).foregroundStyle(P.cutaway) }
            Text("The recording is never saved. Only numbers made from it stay on this Mac, in one private file, until you delete them.")
                .font(T.callout).foregroundStyle(P.ink2)
        }
    }
}
