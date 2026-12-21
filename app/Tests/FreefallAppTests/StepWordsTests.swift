import Testing
@testable import FreefallApp

/// History labels say what really happened: a dry run or a failed step never
/// reads as done ("Opened system settingsd" for an app that was not found).
@Suite struct StepWordsTests {
    @Test func doneStepsKeepThePastTense() {
        #expect(Step.words(for: "open \"Notes\"", ok: true, via: "workspace") == "Opened Notes")
        #expect(Step.words(for: "click 10 20", ok: true, via: "hid-events") == "Clicked")
        #expect(Step.words(for: "type \"hi\"", ok: true, via: "ax-insert") == "Typed \"hi\"")
    }

    @Test func dryRunStepsSayWhatWouldHappen() {
        #expect(Step.words(for: "open \"System Settings\"", ok: true, via: "dry-run") == "Would open System Settings")
        #expect(Step.words(for: "click 10 20", ok: true, via: "dry-run") == "Would click")
        #expect(Step.words(for: "press cmd+w", ok: true, via: "dry-run") == "Would press cmd+w")
    }

    @Test func failedStepsSayTheyDidNotHappen() {
        #expect(Step.words(for: "open \"intellj\"", ok: false, via: "none") == "Could not open intellj")
        #expect(Step.words(for: "type \"12*34=\"", ok: false, via: "none") == "Could not type \"12*34=\"")
        #expect(Step.words(for: "click 10 20", ok: false, via: "none") == "Could not click")
    }

    @Test func notesAndAnswersAreUnchanged() {
        #expect(Step.words(for: "done \"Opened Wi-Fi\"", ok: true, via: "noop") == "Opened Wi-Fi")
        #expect(Step.words(for: "say \"hello\"", ok: true, via: "noop") == "Said \"hello\"")
    }
}
