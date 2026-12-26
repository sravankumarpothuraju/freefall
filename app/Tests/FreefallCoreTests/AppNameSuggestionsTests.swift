import Testing
@testable import FreefallCore

/// "did you mean" names for an `open` that matched nothing.
@Suite struct AppNameSuggestionsTests {
    let installed = ["IntelliJ IDEA Ultimate", "IntelliJ IDEA CE", "JetBrains Toolbox", "System Settings",
                     "Google Chrome", "Safari", "Notes", "Numbers", "TextEdit", "Calculator", "Finder"]

    @Test func typosAndMisheardNames() {
        #expect(AppNameSuggestions.closest(to: "intellj", among: installed) == ["IntelliJ IDEA CE", "IntelliJ IDEA Ultimate"])
        #expect(AppNameSuggestions.closest(to: "system settingsd", among: installed) == ["System Settings"])
        #expect(AppNameSuggestions.closest(to: "Claude Code", among: ["Claude Code URL Handler", "Claude"]).first == "Claude")
        #expect(AppNameSuggestions.closest(to: "Calculater", among: installed) == ["Calculator"])
        #expect(AppNameSuggestions.closest(to: "text edit", among: installed) == ["TextEdit"])
    }

    @Test func oneWordOfALongerName() {
        #expect(AppNameSuggestions.closest(to: "chrome", among: installed) == ["Google Chrome"])
        #expect(AppNameSuggestions.closest(to: "toolbox", among: installed) == ["JetBrains Toolbox"])
    }

    @Test func nothingCloseMeansNoSuggestion() {
        #expect(AppNameSuggestions.closest(to: "Nonexistent", among: installed).isEmpty)
        #expect(AppNameSuggestions.closest(to: "Photoshop", among: installed).isEmpty)
        #expect(AppNameSuggestions.closest(to: "xy", among: installed).isEmpty)  // too short to rank
        #expect(AppNameSuggestions.closest(to: "intellj", among: []).isEmpty)
    }

    @Test func atMostThreeClosestFirstNoDuplicates() {
        let many = ["Note", "Notes", "Notez", "Nodes", "notes"]
        let out = AppNameSuggestions.closest(to: "notes", among: many)
        #expect(out.count == 3 && out.first == "Notes")
        #expect(Set(out.map { $0.lowercased() }).count == out.count)
    }

    @Test func editDistance() {
        #expect(AppNameSuggestions.editDistance("intellj", "intelli") == 1)
        #expect(AppNameSuggestions.editDistance("", "abc") == 3)
        #expect(AppNameSuggestions.editDistance("kitten", "sitting") == 3)
        #expect(AppNameSuggestions.normalized("IntelliJ IDEA CE") == "intellijideace")
    }
}
