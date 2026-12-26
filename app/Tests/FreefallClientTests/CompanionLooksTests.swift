import CoreGraphics
import Foundation
import Testing

@testable import FreefallClient

/// What the user reads and where it goes, without a screen.
@MainActor @Suite struct CompanionLooksTests {
    let screen = CGSize(width: 1280, height: 800)

    @Test func theQuestionKeepsItsWholeText() {
        let long = "Menu File > Move to Trash in Finder: ideas.txt and 3 more?"
        #expect(ConfirmPill.question(long, who: false) == long)
        #expect(ConfirmPill.question("Press Send", who: false) == "Press Send?")
        #expect(ConfirmPill.question("Press Send.", who: false) == "Press Send?")
        #expect(ConfirmPill.question("save the file", who: true) == "Was that you? I heard: “save the file”")
    }

    @Test func theHintNeverOffersAVoiceYesWhenOnlyAClickCounts() {
        #expect(!ConfirmPill.hint(who: false, listening: false).contains("Say"))
        #expect(ConfirmPill.hint(who: false, listening: false).contains("No answer means no"))
        #expect(ConfirmPill.hint(who: false, listening: true).contains("Yes, please go ahead"))
    }

    /// At every edge the question, its buttons and the bubble stay on screen
    /// and apart.
    @Test func pillAndBubbleStayOnScreenAndApart() {
        for pill in [CGSize(width: 340, height: 100), CGSize(width: 340, height: 220), CGSize(width: 150, height: 26)] {
            for bubble in [CGSize(width: 120, height: 34), CGSize(width: 244, height: 137)] {
                for x in stride(from: 10.0, through: 1290, by: 64) {
                    for y in stride(from: 13.0, through: 830, by: 41) {
                        let body = CGPoint(x: x, y: y)
                        let p = CompanionPlaces.pill(body: body, size: pill, screen: screen)
                        let spot = CompanionPlaces.bubble(body: body, pill: true, screen: screen)
                        let b = CompanionPlaces.bubbleFrame(body: body, size: bubble, spot: spot, pill: p, screen: screen)
                        let all = CGRect(origin: .zero, size: screen)
                        #expect(all.contains(p) && all.contains(b), "\(body) \(p) \(b)")
                        #expect(!p.intersects(b), "\(body) \(p) \(b)")
                    }
                }
            }
        }
    }

    @Test func atRestNothingIsDrawnAgain() {
        let m = BuddyModel()
        let pointer = CGPoint(x: 400, y: 300)
        var t = BuddyModel.now + 1
        for _ in 0..<600 { t += 1.0 / 60; m.advance(pointer: pointer, now: t) }
        var draws = 0
        let watch = m.objectWillChange.sink { draws += 1 }
        for _ in 0..<600 { t += 1.0 / 60; m.advance(pointer: pointer, now: t) }
        #expect(draws == 0)
        m.advance(pointer: CGPoint(x: 500, y: 300), now: t + 1.0 / 60)
        #expect(draws > 0)  // the pointer moved
        watch.cancel()
    }

    @Test func aStopAndOldWordsDoNotStayUp() {
        let m = BuddyModel()
        m.setLabel("Paused")
        m.transcript("open notes")
        let t = BuddyModel.now
        m.advance(pointer: .zero, now: t + 3)
        #expect(m.state == .paused && m.bubble != nil)
        m.advance(pointer: .zero, now: t + 4.5)
        #expect(m.state == .idle)
        m.advance(pointer: .zero, now: t + 12)
        #expect(m.bubble == nil)
    }

    @Test func aProblemStaysLongerThanDone() {
        #expect(BuddyModel.staysFor(.error)! > BuddyModel.staysFor(.done)!)
        #expect(BuddyModel.staysFor(.working) == nil && BuddyModel.staysFor(.waiting) == nil)
    }

    @Test func aStepIsNeverCutInsideAWord() {
        let m = BuddyModel()
        m.setLabel("Working", detail: "Typing in the Search field of Notes on the left")
        #expect(m.labelText == "Typing in the Search field of Notes on…")
    }

    @Test func voiceOverHearsTheWholeQuestionAndHowToAnswer() {
        let m = BuddyModel()
        m.requestConfirm(id: "a", summary: "Move to Trash in Finder: ideas.txt", countdown: 30)
        #expect(BuddyModel.spokenQuestion(m.confirm!) == "Move to Trash in Finder: ideas.txt? Say or press yes or no. No answer in 30 seconds means no.")
        #expect(BuddyModel.spoken(.paused, "Stopped") == "Freefall: Stopped")
    }

    @Test func aQuestionNobodyAnsweredSaysItWasNotDone() {
        let m = BuddyModel()
        var replies = [Bool]()
        m.onConfirm = { _, ok in replies.append(ok) }
        m.requestConfirm(id: "a", summary: "Press Send", countdown: 5)
        m.advance(pointer: .zero, now: BuddyModel.now + 6)
        #expect(replies == [false] && m.confirm == nil && m.bubble?.text == BuddyModel.noAnswer)
    }
}
