import Foundation

// The general core (src/freefall/brain/core.py): the brain sends one tool line,
// the client looks, checks the risk, acts, looks again and answers with the
// new state. Pure rules and messages here; FreefallClient/Step.swift acts.

/// `core.step`: without a `line`, only look.
public struct CoreStep: Codable, Equatable, Sendable {
    public var query_id: String
    public var line: CoreLine?
    /// The state the line was written for: its #N and line numbers.
    public var state: String?
}

public struct CoreLine: Codable, Equatable, Sendable {
    public var verb: String  // press menu type keys text window open
    public var n: Int?
    /// menu path, or the app, file or address to open, or the window's app.
    public var target: String?
    /// type: what to type. text: the new lines; nil only selects.
    public var text: String?
    /// text: first and last line, 1-based. `to == from - 1` inserts before `from`.
    public var from: Int?
    public var to: Int?
    public var keys: [String]?
    public var times: Int?
    /// window: x y w h as parts of the screen.
    public var rect: [Double]?
    /// press on a point of screenshot `frame_seq` (after `look`).
    public var x: Int?
    public var y: Int?
    public var frame_seq: UInt32?
    /// The model says this needs a yes.
    public var risky: Bool?
    /// What the user said yes to: the `ask` of the refusal, word for word.
    public var approved: String?
    public init(verb: String) { self.verb = verb }
}

public struct CoreResult: Codable, Equatable, Sendable {
    public var query_id: String
    public var ok: Bool
    public var error: String?
    /// Needs a yes first; nothing was done. What it is about, for the question.
    public var ask: String?
    /// It acted, but the app shows too little to check it.
    public var unchecked: Bool?
    /// The menu item had its tick before and after: that choice was already on.
    public var already: Bool?
    public var state: CoreState?
    public var ms: Int?
    public var phases_ms: [String: Int]?
    public init(_ id: String, ok: Bool, error: String? = nil, ask: String? = nil, state: CoreState? = nil) {
        query_id = id
        self.ok = ok
        self.error = error
        self.ask = ask
        self.state = state
    }
}

public struct CoreElement: Codable, Equatable, Sendable {
    public var n: Int
    public var role: String
    public var name: String
    public var value: String?
    public var selected: Bool?
    public var disabled: Bool?
    public init(n: Int, role: String, name: String, value: String? = nil, selected: Bool? = nil, disabled: Bool? = nil) {
        self.n = n
        self.role = role
        self.name = name
        self.value = value
        self.selected = selected
        self.disabled = disabled
    }
}

public struct CoreWindow: Codable, Equatable, Sendable {
    public var app: String
    public var title: String
    public var rect: [Double]  // parts of the screen
    public init(app: String, title: String, rect: [Double]) {
        self.app = app
        self.title = title
        self.rect = rect
    }
}

public struct CoreText: Codable, Equatable, Sendable {
    public var first: Int  // number of the first line in `lines`
    public var total: Int
    public var caret: Int
    /// Where the caret is in its line, from 1.
    public var column: Int?
    /// First and last selected line; nil without a selection.
    public var selected: [Int]?
    public var selection: String?
    public var lines: [String]
    public init(first: Int, total: Int, caret: Int, column: Int? = nil, selected: [Int]? = nil, selection: String? = nil, lines: [String]) {
        self.first = first
        self.total = total
        self.caret = caret
        self.column = column
        self.selected = selected
        self.selection = selection
        self.lines = lines
    }
}

public struct CoreState: Codable, Equatable, Sendable {
    public var id: String
    public var app: String
    public var window: String
    public var windows: [CoreWindow]
    public var focus: CoreElement?
    public var text: CoreText?
    /// menu, sheet, dialog, popover: only its elements are listed then.
    public var layer: String?
    public var layer_text: String?
    public var elements: [CoreElement]
    public var more: Bool?
    public var menus: [CoreMenu]
    public var thin: Bool?
    /// Goes up with every copy: the only sign of one. Never what was copied.
    public var copies: Int?
    /// When the file of the window was last written: the sign of a save.
    public var saved: Double?
    public init(id: String, app: String, window: String) {
        self.id = id
        self.app = app
        self.window = window
        windows = []
        elements = []
        menus = []
    }
}

public struct CoreMenu: Codable, Equatable, Sendable {
    public var title: String
    public var items: [String]
    public init(title: String, items: [String]) {
        self.title = title
        self.items = items
    }
}

/// What asks first. The only word list of the core.
public enum StepRisk {
    static let words: Set<String> = [
        "close", "closes", "quit", "delete", "deletes", "discard", "erase", "remove", "removes", "trash", "uninstall",
        "send", "sends", "submit", "post", "publish", "tweet", "reply", "commit", "push", "merge", "deploy",
        "pay", "buy", "purchase", "checkout", "transfer", "donate", "subscribe", "unsubscribe",
        "revert", "rollback", "reset", "logout", "shutdown", "restart", "terminate", "kill",
        "force", "revoke", "deactivate", "overwrite",
    ]
    static let phrases = ["log out", "sign out", "shut down", "place order", "place your order", "don t save", "dont save", "move to bin", "empty bin"]
    /// Only on a button of a dialog: "Replace" in a menu opens a search.
    static let dialogWords: Set<String> = ["replace", "allow", "accept", "agree", "authorize", "install"]
    static let terminals = ["terminal", "iterm", "warp", "alacritty", "ghostty", "kitty", "wezterm", "console", "shell"]

    public static func words(in text: String) -> [String] {
        text.lowercased().split { !($0.isLetter || $0.isNumber) }.map(String.init)
    }

    /// The word that makes `text` risky, nil when none does.
    public static func word(in text: String, dialog: Bool = false) -> String? {
        let said = words(in: text)
        if let hit = said.first(where: { words.contains($0) || (dialog && dialogWords.contains($0)) }) { return hit }
        if said == ["exit"] { return "exit" }  // not "Exit Full Screen"
        let line = " " + said.joined(separator: " ") + " "
        return phrases.first { line.contains(" \($0) ") }
    }

    /// A menu item says what it does by its name, so more words count there
    /// than on a button, where "Clear" empties a search box.
    static let menuWords: Set<String> = ["empty", "clear", "wipe", "destroy", "forget", "drop", "unpair"]

    public static func inMenu(_ path: [String]) -> Bool {
        word(in: path.joined(separator: " > ")) != nil || words(in: path.last ?? "") == ["exit"]
            || words(in: path.last ?? "").contains { menuWords.contains($0) }
    }

    /// Whether a name says by itself that nothing is lost or sent. Only then
    /// does the model's own mark not count; any other name keeps it.
    static let harmlessVerbs: Set<String> = [
        "new", "open", "save", "show", "hide", "view", "sort", "group", "find", "search", "undo", "redo", "copy", "paste",
        "select", "zoom", "actual", "go", "back", "forward", "as", "bookmark", "rename", "duplicate", "next", "previous",
        "make", "bold", "italic", "underline", "align", "fill", "center", "minimize", "enter",
    ]

    public static func harmless(_ path: [String]) -> Bool {
        guard !inMenu(path), let first = words(in: path.last ?? "").first else { return false }
        return harmlessVerbs.contains(first)
    }

    /// A terminal, by its own name or its panel's: Return there runs a command.
    public static func isTerminal(app: String, focus: String) -> Bool {
        let said = words(in: app) + words(in: focus)
        return said.contains { w in terminals.contains { w == $0 || w.hasPrefix($0) } }
    }
}

/// Finding a menu item by a name the model wrote.
public enum StepNames {
    /// "Undo Typing" is "Undo Paste" a moment later; the list is read less often.
    public static func lasting(_ title: String) -> String {
        for word in ["Undo", "Redo"] where title.hasPrefix(word + " ") { return word }
        return title
    }

    public static func plain(_ s: String) -> String { StepRisk.words(in: s).joined(separator: " ") }

    public enum Match: Equatable, Sendable {
        case one(Int)
        case many([Int])
        case none
    }

    /// The same name, else the only one that starts with it, else the only
    /// one that contains it, else the only one with all of its words.
    public static func find(_ wanted: String, in names: [String]) -> Match {
        let w = plain(wanted)
        guard !w.isEmpty else { return .none }
        let n = names.map(plain)
        let tests: [(String) -> Bool] = [
            { $0 == w }, { $0.hasPrefix(w + " ") || $0.hasPrefix(w) }, { $0.contains(w) },
            { name in let have = Set(name.split(separator: " ")); return w.split(separator: " ").allSatisfy(have.contains) },
        ]
        for t in tests {
            let hits = n.indices.filter { !n[$0].isEmpty && t(n[$0]) }
            if hits.count == 1 { return .one(hits[0]) }
            // The same name twice in one menu: either would do nothing wrong
            // only when they are the same item, which nobody can tell.
            if hits.count > 1 { return .many(hits) }
        }
        return .none
    }

    /// "File > Open Recent > interview", also with › or →.
    public static func path(_ s: String) -> [String] {
        s.replacingOccurrences(of: "›", with: ">").replacingOccurrences(of: "→", with: ">").replacingOccurrences(of: "->", with: ">")
            .split(separator: ">").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }
}

/// The lines of a text, in UTF-16 units as Accessibility counts them.
public struct StepLines: Equatable, Sendable {
    public let text: String
    public let starts: [Int]  // offset of each line
    public let length: Int

    public init(_ text: String) {
        self.text = text
        var starts = [0]
        var i = 0
        for u in text.utf16 {
            i += 1
            if u == 10 { starts.append(i) }
        }
        self.starts = starts
        length = i
    }

    public var count: Int { starts.count }

    /// Line `n` (1-based) without its line break.
    public func range(_ n: Int) -> NSRange {
        let from = starts[n - 1]
        let to = n < count ? starts[n] - 1 : length
        return NSRange(location: from, length: to - from)
    }

    public func line(_ n: Int) -> String { (text as NSString).substring(with: range(n)) }

    public func number(at offset: Int) -> Int {
        var lo = 0, hi = starts.count - 1
        while lo < hi {
            let mid = (lo + hi + 1) / 2
            if starts[mid] <= offset { lo = mid } else { hi = mid - 1 }
        }
        return lo + 1
    }

    public struct Edit: Equatable, Sendable {
        public var range: NSRange
        public var text: String
    }

    /// Lines `from`...`to` become `new`. Empty text takes the lines away
    /// with their break; `to == from - 1` puts new lines before `from`.
    public func edit(from: Int, to: Int, new: String) -> Edit? {
        guard from >= 1, to >= from - 1, to <= count, from <= count + 1 else { return nil }
        if to == from - 1 {
            if from > count { return Edit(range: NSRange(location: length, length: 0), text: "\n" + new) }
            return Edit(range: NSRange(location: starts[from - 1], length: 0), text: new + "\n")
        }
        let start = starts[from - 1], last = range(to), end = last.location + last.length
        if new.isEmpty {
            if to < count { return Edit(range: NSRange(location: start, length: starts[to] - start), text: "") }
            let before = max(0, start - 1)  // the last lines: take the break before them
            return Edit(range: NSRange(location: before, length: end - before), text: "")
        }
        return Edit(range: NSRange(location: start, length: end - start), text: new)
    }

    public func applying(_ e: Edit) -> String { (text as NSString).replacingCharacters(in: e.range, with: e.text) }

    /// How much of a line the state shows: a paragraph can be one long line, and
    /// near the caret it is the one being edited.
    public static func shown(_ n: Int, caret: Int) -> Int { abs(n - caret) <= 2 ? 3000 : 240 }

    /// The first of these lines that the state only showed the start of.
    public func cut(_ lines: ClosedRange<Int>, caret: Int) -> Int? {
        lines.first { $0 <= count && line($0).count > Self.shown($0, caret: caret) }
    }

    /// About `span` lines around the caret, for the state.
    public func around(caret: Int, selected: NSRange, span: Int = 40) -> CoreText {
        let c = number(at: min(caret, length))
        let first = max(1, min(c - span / 2, count - span + 1)), last = min(count, first + span - 1)
        // Bridge once for the whole excerpt, and never count all of a long line.
        let source = text as NSString
        let excerpt = (first...last).map { n -> String in
            let line = source.substring(with: range(n))
            guard let end = line.index(line.startIndex, offsetBy: Self.shown(n, caret: c), limitedBy: line.endIndex), end < line.endIndex else { return line }
            return line[..<end] + "…"
        }
        var t = CoreText(first: first, total: count, caret: c, column: min(caret, length) - starts[c - 1] + 1, lines: excerpt)
        if selected.length > 0, selected.location + selected.length <= length {
            t.selected = [number(at: selected.location), number(at: selected.location + selected.length)]
            t.selection = String(source.substring(with: selected).prefix(200))
        }
        return t
    }
}
