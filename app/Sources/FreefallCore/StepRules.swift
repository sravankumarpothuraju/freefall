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
    public var verb: String  // press drag menu type keys text window open scroll read
    public var n: Int?
    /// menu path, or the app, file or address to open, or the window's app. text: the words of the line beside which new lines go; `to` -1 is above it, 0 below.
    public var target: String?
    /// type: what to type. text: the new lines; nil only selects.
    public var text: String?
    /// drag: n is dropped on the element `to`. text: first and last line, 1-based. `to == from - 1` inserts before `from`.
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
    /// drag: the points of that screenshot it goes through, x y x y …
    public var way: [Int]?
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
    /// read: the text of all that is in front, from its beginning to its end.
    public var lines: [String]?
    /// read: it goes on after these lines.
    public var more: Bool?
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
    /// The row it stands in.
    public var inside: Int?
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
    /// First and last line in sight; nil when all are, or the app does not say.
    public var seen: [Int]?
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
    /// The first element of the page that lies free beside the dialog.
    public var beside: Int?
    public var elements: [CoreElement]
    public var more: Bool?
    /// A list goes on out of sight after (before) these elements; 0 is the page itself.
    public var below: [Int]?
    public var above: [Int]?
    public var left: [Int]?
    public var right: [Int]?
    public var menus: [CoreMenu]
    public var thin: Bool?
    /// The address of the page a browser has open, from the browser itself. For
    /// the check of links, not for the model.
    public var page: String?
    /// The button Return presses here.
    public var returns: String?
    /// Goes up with every copy: the only sign of one. Never what was copied.
    public var copies: Int?
    /// When the file of the window was last written: the sign of a save.
    public var saved: Double?
    /// Signs of where the elements stand and how large they are. Only whether
    /// they are the same again counts: a page that moved, a view that was zoomed.
    public var places: Int?
    public var sizes: Int?
    /// How loud the Mac is; nil when its speaker has no volume of its own.
    public var sound: CoreSound?
    public init(id: String, app: String, window: String) {
        self.id = id
        self.app = app
        self.window = window
        windows = []
        elements = []
        menus = []
    }
}

public struct CoreSound: Codable, Equatable, Sendable {
    public var level: Int  // 0-100
    public var muted: Bool
    public init(level: Int, muted: Bool) {
        self.level = level
        self.muted = muted
    }

    /// What the line `sound` or a volume key makes of it. A key moves it by a
    /// sixteenth, as on the keyboard.
    public func after(_ word: String, times: Int = 1) -> CoreSound? {
        switch word {
        case "off": CoreSound(level: level, muted: true)
        case "on": CoreSound(level: level, muted: false)
        case "mute": CoreSound(level: level, muted: !muted)
        case "volumeup", "volumedown":
            CoreSound(level: min(100, max(0, Int((Double(level) + (word == "volumeup" ? 6.25 : -6.25) * Double(times)).rounded()))), muted: false)
        default: Int(word).flatMap { (0...100).contains($0) ? CoreSound(level: $0, muted: false) : nil }
        }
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

/// What asks first. The only word lists of the core. A name is read as a
/// command: its verb comes first, or after "and"; the rest is what it acts on.
/// The lists were measured on the menus, buttons and dialogs of real apps.
public enum StepRisk {
    /// These count anywhere in a name, except behind a verb that only looks.
    static let words: Set<String> = [
        "close", "closes", "quit", "delete", "deletes", "discard", "erase", "remove", "removes", "trash", "uninstall",
        "send", "sends", "submit", "post", "publish", "tweet", "reply", "commit", "push", "merge", "deploy",
        "pay", "buy", "purchase", "checkout", "transfer", "donate", "subscribe", "unsubscribe",
        "revert", "rollback", "reset", "logout", "signout", "logoff", "shutdown", "restart", "reboot", "terminate", "kill",
        "force", "revoke", "deactivate", "overwrite", "wipe", "purge", "destroy", "wastebasket",
    ]
    static let phrases = [
        "log out", "log off", "sign out", "sign off", "shut down", "power off", "roll back", "hang up", "place order", "place your order",
        "without saving", "to bin", "to the bin", "to recycle bin", "to the recycle bin", "go live", "start over", "pre order", "make public", "create pull request",
    ]
    /// These are names of things as often as commands: only as the verb.
    static let losing: Set<String> = [
        "abandon", "abort", "forget", "unpair", "eject", "unmount", "disconnect", "leave", "relaunch", "unshare",
        "unpublish", "unregister", "deregister", "deauthorize", "unfriend", "unfollow", "decline", "reject", "amend", "rebase", "squash", "stash",
        "shelve", "prune", "truncate", "evict", "unsend", "unlink", "undeploy", "invalidate", "recreate", "reinstall",
    ]
    static let sending: Set<String> = [
        "approve", "redeem", "renew", "withdraw", "refund", "retweet", "repost", "broadcast", "dial", "redial", "burn", "resend",
    ]
    /// A verb that is only a risk with one of these after it.
    static let withObject: [String: Set<String>] = [
        "cancel": ["order", "subscription", "meeting", "event", "booking", "reservation", "membership", "plan", "account", "payment",
                   "transfer", "appointment", "request", "invitation", "invite", "upload", "download", "downloads", "job", "build", "ticket", "call"],
        "end": ["call", "meeting", "session", "task", "process", "chat", "conversation", "all", "now", "subscription", "webinar", "poll"],
        "stop": ["sharing", "server", "process", "processes", "container", "instance", "service", "machine", "vm", "syncing", "sync", "backup", "task", "tasks", "all"],
        "replace": ["all", "existing", "original", "file", "files", "folder", "subfolders", "database", "permissions", "selected", "both"],
        "drop": ["commit", "commits", "changes", "table", "tables", "key", "index", "schema", "database", "all"], "dismiss": ["draft"], "move": ["shared"],
        "block": ["person", "number", "user", "contact", "caller", "sender", "app"], "turn": ["security", "firewall", "encryption", "filevault", "protection"],
        "upload": ["to", "all", "now", "anyway"], "share": ["location", "screen", "eta", "anyway", "indefinitely", "github", "gitlab", "publicly"],
        "call": ["me", "back", "number", "contact", "now", "voicemail"], "start": ["call"],
        "restore": ["default", "defaults", "original", "factory", "backup", "version", "settings"],
        "format": ["disk", "drive", "volume", "partition"],
        "empty": ["trash", "bin", "cache", "caches", "junk", "spam", "deleted", "all", "folder"],
        "confirm": ["order", "payment", "booking", "deletion", "removal", "transaction"],
        "accept": ["invitation", "invite", "request", "terms", "offer", "call", "yours", "theirs"],
        "complete": ["order", "booking", "payment"], "order": ["now"], "book": ["now"], "report": ["spam", "junk", "abuse", "phishing"],
    ]
    /// A button with only this on it. "Clear" is not here: it empties a search box.
    static let alone: Set<String> = ["exit", "empty", "confirm", "accept", "call", "block"]
    /// Only on a button of a dialog: "Replace" in a menu opens a search.
    static let dialogWords: Set<String> = ["replace", "allow", "accept", "agree", "authorize", "install", "trust", "grant"]
    /// What the text of a dialog says will happen.
    static let consequences: Set<String> = [
        "deleted", "deleting", "erased", "erasing", "erases", "removed", "removing", "replaced", "replacing", "overwritten", "overwriting", "overwrites",
        "discarded", "discarding", "closing", "quitting", "restarting", "reverting", "reverted", "resetting", "uninstalling", "merging",
        "sending", "publishing", "submitting", "pushing", "lose", "lost", "losing", "unsaved", "undone", "irreversible", "permanently", "charged", "canceled",
    ]
    static let aboutSaving: Set<String> = ["unsaved", "lose", "lost", "closing", "quitting"]
    static let terminals = ["terminal", "iterm", "warp", "alacritty", "ghostty", "kitty", "wezterm", "console", "shell"]

    /// These only look or take back, whatever they are about: "Show Deleted", "Undo Send".
    static let looking: Set<String> = [
        "show", "hide", "view", "find", "search", "undo", "redo", "copy", "select", "deselect", "sort", "group", "filter", "preview", "expand", "collapse",
        "highlight", "jump", "reveal", "navigate", "browse", "compare", "about", "learn", "open", "reopen", "configure", "customize", "edit", "unhide",
    ]
    /// Taking these away loses nothing: they are how something is shown.
    static let marks: Set<String> = ["search", "selection", "filter", "filters", "formatting", "format", "formats", "sort", "sorting", "grouping", "highlight", "highlights",
                                     "highlighting", "underline", "bold", "italic", "sidebar", "toolbar", "zoom"]
    /// "Reset Column Width" is about the view, "Remove Column" is not.
    static let sizes: Set<String> = ["view", "size", "position", "layout", "scale", "rotation", "width", "widths", "height", "camera", "window"]
    static let fillers: Set<String> = ["the", "all", "current", "actual", "from", "text", "font", "column", "columns", "field", "to"]
    static let closers: Set<String> = ["sidebar", "menu", "search", "find", "bar", "toolbar", "popover", "the", "tooltip", "inspector"]
    /// "Exit Full Screen" leaves a way of showing, "Exit Excel" the app.
    static let modes: Set<String> = ["full", "fullscreen", "mode", "view", "presentation", "show", "slideshow", "preview", "focus", "group", "search", "selection", "zoom", "tour", "picture", "screen", "node", "nodes", "code"]
    /// "Commit Details" and "Push Notifications" are things, not commands.
    static let nouns: Set<String> = ["commit", "push", "merge", "purchase", "trash", "post", "force", "transfer"]
    static let nounEnds: Set<String> = ["notification", "notifications", "details", "history", "options", "settings", "preferences", "info", "information", "template", "tool", "tools", "log",
                                        "processing", "touch", "status", "type", "id", "hash", "date", "author"]
    /// Words before the verb that do not change what it does.
    static let before: Set<String> = ["yes", "ok", "please", "always", "permanently", "immediately", "automatically", "just", "now", "then", "git"]

    /// "Reply" opens the box to write in, or sends what is in it. With nothing
    /// written anywhere there is nothing to send. nil: a field that can not be read.
    public static func onlyOpens(_ name: String, written: [String?]) -> Bool {
        let all = words(in: name)
        guard all.contains("reply"), word(in: all.filter { $0 != "reply" }.joined(separator: " ")) == nil else { return false }
        return written.allSatisfy { $0?.allSatisfy(\.isWhitespace) == true }
    }

    public static func words(in text: String) -> [String] {
        text.lowercased().split { !($0.isLetter || $0.isNumber) }.map(String.init)
    }

    /// The word that makes `text` risky, nil when none does.
    /// Something dropped on this is thrown away, sent or the like.
    public static func onto(_ place: String) -> Bool {
        !Set(words(in: place)).isDisjoint(with: ["trash", "bin", "upload", "uploads", "attach", "share", "airdrop"]) || word(in: place) != nil
    }

    public static func word(in text: String, dialog: Bool = false) -> String? {
        if dialog, isSentence(text) { return inSentences(text) }
        return command(text, dialog: dialog, menu: false)
    }

    /// The text of a dialog, not the name of a button.
    static func isSentence(_ text: String) -> Bool {
        text.contains("?") || text.contains(". ") || (text.hasSuffix(".") && !text.hasSuffix("..")) || words(in: text).count > 8
    }

    private static func inSentences(_ text: String) -> String? {
        let whole = " " + words(in: text).joined(separator: " ") + " "
        // Asked whether to save: the button that loses it says so by its name.
        let offersSave = ["save changes", "save your changes", "save the changes", "save them", "save it"].contains { whole.contains(" \($0) ") }
        for sentence in text.split(whereSeparator: { "?!.\n".contains($0) }) {
            let said = words(in: String(sentence)), line = " " + said.joined(separator: " ") + " "
            // "Your changes will be lost if you don't save them": the button for that says so itself.
            if line.contains(" if you don t ") || line.contains(" if you do not ") { continue }
            if let hit = said.first(where: { words.contains($0) || ($0 != "trust" && dialogWords.contains($0))
                || (consequences.contains($0) && !(offersSave && aboutSaving.contains($0))) || losing.contains($0) }) { return hit }
            if let hit = (phrases + ["do you trust", "already exists", "don t save", "signed out", "logged out", "can t undo", "cannot undo"]).first(where: { line.contains(" \($0) ") }) { return hit }
        }
        return nil
    }

    private static func command(_ text: String, dialog: Bool, menu: Bool) -> String? {
        let all = words(in: text.replacingOccurrences(of: "&", with: " and "))
        guard let first = all.first else { return nil }
        if first == "undo" || first == "redo" { return nil }
        // "Git: Push" is about the push.
        if let colon = text.range(of: ": ", options: .backwards), let hit = command(String(text[colon.upperBound...]), dialog: dialog, menu: menu) { return hit }
        for part in all.split(whereSeparator: { $0 == "and" || $0 == "then" }) {
            if let hit = clause(Array(part), only: part.count == all.count, dialog: dialog, menu: menu) { return hit }
        }
        return nil
    }

    private static func clause(_ part: [String], only: Bool, dialog: Bool, menu: Bool) -> String? {
        let said = Array(part.drop { before.contains($0) })
        guard let verb = said.first else { return nil }
        let rest = said.dropFirst()
        // "Go to Trash" looks, "Go Live" does not.
        if looking.contains(verb) || (verb == "go" && rest.first == "to") { return nil }
        // "Couldn't Send" tells, it does nothing.
        if ["could", "couldn", "cannot", "can"].contains(verb) { return nil }
        // "Don't Delete" is the way out; "Don't Save" is the way to lose it.
        let not = verb == "dont" || (verb == "don" && rest.first == "t") || (verb == "do" && rest.first == "not")
        if not || verb == "never" { return rest.contains("save") || rest.contains("keep") ? "discard" : nil }
        if !rest.isEmpty {
            if only, ["reset", "clear", "remove"].contains(verb) {
                let light = verb == "reset" ? marks.union(sizes) : marks
                if rest.contains(where: light.contains), rest.allSatisfy({ light.contains($0) || fillers.contains($0) }) { return nil }
            }
            if verb == "close", rest.allSatisfy(closers.contains) { return nil }
            if verb == "send", rest.first == "backward" || rest.first == "backwards" || rest.first == "behind" || (rest.first == "to" && rest.last == "back") { return nil }
            if let end = rest.first, end == "button" || end == "buttons" { return nil }
            if verb == "exit" || verb == "leave" { return rest.contains(where: modes.contains) ? nil : verb == "exit" ? "exit" : "discard" }
            if verb == "clear" { return "discard" }
        }
        // In a menu "Reply" opens a draft; on a page it may send one.
        for (i, w) in said.enumerated() where (words.contains(w) && !(menu && w == "reply")) || (dialog && dialogWords.contains(w)) {
            let next = i + 1 < said.count ? said[i + 1] : ""
            if !(nouns.contains(w) && nounEnds.contains(next)), !(w == "commit" && next == "message") { return w }
        }
        if losing.contains(verb) { return "discard" }  // not a way to send, for who asks which button does
        if sending.contains(verb) { return verb }
        // "Replace in Files…" opens a search, "Replace Files" replaces them.
        if let objects = withObject[verb], rest.contains(where: objects.contains), verb != "replace" || rest.first != "in" { return ["confirm", "accept", "complete", "order", "book", "upload", "share", "call", "start"].contains(verb) ? verb : "discard" }
        if rest.isEmpty, only || verb == "exit", alone.contains(verb) { return verb }
        let line = " " + said.joined(separator: " ") + " "
        if let hit = phrases.first(where: { line.contains(" \($0) ") }) { return hit }
        guard menu else { return nil }
        if verb == "drop" { return rest.first.map { ["cap", "caps", "shadow", "shadows", "down", "zone"].contains($0) } == true ? nil : "drop" }
        return verb == "clear" || (verb == "empty" && rest.isEmpty) ? verb : nil
    }

    /// A menu item says what it does by its name, so more counts there than on
    /// a button. The menus above it count too: "Push > origin".
    public static func inMenu(_ path: [String]) -> Bool {
        path.indices.contains { i in
            command(path[i], dialog: false, menu: true) != nil && (i == path.count - 1 || !(path.last.map { command($0, dialog: false, menu: true) == nil && looks($0) } ?? false))
        }
    }

    private static func looks(_ name: String) -> Bool { words(in: name).first.map(looking.contains) ?? false }

    /// Whether a name says by itself that nothing is lost or sent. Only then
    /// does the model's own mark not count; any other name keeps it.
    static let harmlessVerbs: Set<String> = [
        "new", "open", "save", "show", "hide", "view", "sort", "group", "find", "search", "undo", "redo", "copy", "paste",
        "select", "zoom", "actual", "go", "back", "forward", "as", "bookmark", "rename", "duplicate", "next", "previous",
        "bold", "italic", "underline", "align", "center", "minimize",
    ]

    public static func harmless(_ path: [String]) -> Bool {
        guard !inMenu(path) else { return false }
        let said = words(in: path.last ?? "")
        guard let first = said.first, harmlessVerbs.contains(first) else { return false }
        return ["show", "hide", "undo", "redo"].contains(first) || !said.contains(where: words.contains)
    }

    /// A terminal, by its own name or its panel's: Return there runs a command.
    public static func isTerminal(app: String, focus: String) -> Bool {
        let said = words(in: app) + words(in: focus)
        return said.contains { w in terminals.contains { w == $0 || w.hasPrefix($0) } }
    }
}

/// Finding a menu item by a name the model wrote.
public enum StepNames {
    /// Whether a window's title is this name (true), begins with it (false), or neither.
    public static func titled(_ title: String, _ name: String) -> Bool? {
        let t = plain(title), n = plain(name)
        guard n.count > 2 else { return nil }
        if t == n { return true }
        guard t.hasPrefix(n), let next = t.dropFirst(n.count).first else { return nil }
        return next.isLetter || next.isNumber ? nil : false
    }

    /// The words a person reads as the name of a switch or a field that has none:
    /// the nearest on its line; for a field those before it, or right above it.
    public static func label(for f: CGRect, field: Bool, texts: [(frame: CGRect, name: String)], controls: [CGRect]) -> String? {
        func sameLine(_ t: CGRect) -> Bool { min(t.maxY, f.maxY) - max(t.minY, f.minY) >= 0.4 * min(t.height, f.height) }
        func gap(_ t: CGRect) -> CGFloat { t.midX < f.midX ? f.minX - t.maxX : t.minX - f.maxX }
        // Another control between them: the words belong to that one.
        func free(_ t: CGRect) -> Bool {
            let from = min(t.maxX, f.maxX), to = max(t.minX, f.minX)
            return !controls.contains { $0 != f && sameLine($0) && $0.midX > from && $0.midX < to }
        }
        let beside = texts.filter { sameLine($0.frame) && gap($0.frame) > -4 && (!field || $0.frame.midX < f.midX) && free($0.frame) }
        if let best = beside.min(by: { (gap($0.frame), $0.frame.minY) < (gap($1.frame), $1.frame.minY) }) { return best.name }
        guard field else { return nil }
        return texts.filter { abs($0.frame.minX - f.minX) < 14 && f.minY - $0.frame.maxY > -2 && f.minY - $0.frame.maxY < 14 }
            .max { $0.frame.maxY < $1.frame.maxY }?.name
    }

    /// A text to read, whole: half a post without a sign that it is half made
    /// wrong answers. `left` is what the state can still hold.
    public static func reading(_ text: String, left: inout Int) -> String {
        let one = text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        let most = max(160, min(3000, left))
        left -= min(one.count, most)
        return one.count > most ? one.prefix(most) + "…" : one
    }

    /// Where to press something, the best place first: the middle, then other
    /// parts along it. The very left can hold an arrow that opens a row.
    public static func points(in f: CGRect) -> [CGPoint] {
        let x = [0.5, 0.25, 0.75, 0.1].map { f.minX + f.width * $0 }, y = [0.5, 0.25, 0.75].map { f.minY + f.height * $0 }
        return x.map { CGPoint(x: $0, y: y[0]) } + (f.height > 30 ? [CGPoint(x: x[0], y: y[1]), CGPoint(x: x[0], y: y[2])] : [])
    }

    /// "Undo Typing" is "Undo Paste" a moment later; the list is read less often.
    public static func lasting(_ title: String) -> String {
        for word in ["Undo", "Redo"] where title.hasPrefix(word + " ") { return word }
        return title
    }

    /// The first words of some lines, for a question: `: "Thank you."`
    public static func quote(_ lines: [String]) -> String {
        let all = lines.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        guard let first = all.first else { return "" }
        return ": \"\(first.prefix(60))\(first.count > 60 || all.count > 1 ? "…" : "")\""
    }

    /// Which row a button stands in, by its first words: ` for "Hema, Viewer"`.
    public static func whose(_ row: [String], besides own: String) -> String {
        let all = row.filter { p in p != own && p.contains { $0.isLetter || $0.isNumber } }
        // "Select Hema" beside "Hema" is the name of its tick box.
        let parts = all.filter { p in !all.contains { $0 != p && $0.count > 2 && p.contains($0) } }.prefix(2)
        return parts.isEmpty ? "" : " for \"\(parts.joined(separator: ", ").prefix(60))\""
    }

    /// A field in a row: what stands in it, and its name. An empty cell of a
    /// sheet has only its address, which says nothing.
    public static func cell(_ name: String, _ value: String) -> String {
        let v = value.trimmingCharacters(in: .whitespacesAndNewlines)
        if v.isEmpty { return name.range(of: #"^[A-Z]{1,3}\d+$"#, options: .regularExpression) == nil ? name : "" }
        return name.isEmpty || name == v ? v : "\(name): \(v)"
    }

    /// Where a slider should go: "70", or "70%" of its way. A slider that runs
    /// from 0 to 1 means a part of it by a larger number too.
    public static func place(_ text: String, min low: Double?, max high: Double?) -> Double? {
        let t = text.trimmingCharacters(in: .whitespaces)
        guard let m = t.range(of: #"^-?\d+(\.\d+)?"#, options: .regularExpression), var n = Double(t[m]) else { return nil }
        if let low, let high, high > low {
            if t.contains("%") || high <= 1 && n > 1 { n = low + (high - low) * n / 100 }
            n = Swift.min(Swift.max(n, low), high)
        }
        return n
    }

    /// The points a drag goes through: small steps at first, so that the app sees it begin.
    /// A line that is drawn through points: small steps, so that it stays a line.
    public static func way(through points: [CGPoint]) -> [CGPoint] {
        zip(points, points.dropFirst()).enumerated().flatMap { i, p -> [CGPoint] in
            if i == 0 { return way(from: p.0, to: p.1) }
            let n = max(2, min(12, Int(hypot(p.1.x - p.0.x, p.1.y - p.0.y) / 12)))
            return (1...n).map { k in
                let t = CGFloat(k) / CGFloat(n)
                return CGPoint(x: p.0.x + (p.1.x - p.0.x) * t, y: p.0.y + (p.1.y - p.0.y) * t)
            }
        }
    }

    public static func way(from a: CGPoint, to b: CGPoint) -> [CGPoint] {
        let dx: CGFloat = b.x - a.x, dy: CGFloat = b.y - a.y, long: CGFloat = hypot(dx, dy)
        let begin: CGFloat = long > 0 ? min(0.4, 6 / long) : 0
        var parts: [CGFloat] = [begin / 2, begin]
        for i in 1...12 { parts.append(begin + (1 - begin) * CGFloat(i) / 12) }
        return parts.map { t in CGPoint(x: a.x + dx * t, y: a.y + dy * t) }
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
        let exact = names.indices.filter { names[$0] == wanted }  // "Empty Trash" beside "Empty Trash…"
        if exact.count == 1 { return .one(exact[0]) }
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
/// Some boxes of web pages (mail, chats) show line breaks in their text and
/// leave them out where they count characters. This turns one count into the
/// other. nil: the two texts differ in more than breaks.
public struct TextPlaces: Equatable, Sendable {
    private let box: [Int]  // for each place in the text, the box's own
    private let first: [Int], last: [Int]  // for each place of the box, those of the text
    public let same: Bool

    public init?(text: String, box counted: String) {
        let a = Array(text.utf16), b = Array(counted.utf16)
        var box: [Int] = [], j = 0
        for u in a {
            box.append(j)
            if j < b.count, b[j] == u { j += 1 } else if u != 10 { return nil }
        }
        guard j == b.count else { return nil }
        box.append(j)
        var first = [Int](repeating: 0, count: j + 1), last = first
        for (i, p) in box.enumerated().reversed() { first[p] = i }
        for (i, p) in box.enumerated() { last[p] = i }
        self.box = box; self.first = first; self.last = last
        same = a.count == b.count
    }

    public func inBox(_ r: NSRange) -> NSRange? {
        guard r.location >= 0, NSMaxRange(r) < box.count else { return nil }
        return NSRange(location: box[r.location], length: box[NSMaxRange(r)] - box[r.location])
    }

    /// Before or after a break is one place in the box: a selection takes no
    /// break at its ends, and a caret stands at the start of the lower line.
    public func inText(_ r: NSRange) -> NSRange? {
        guard r.location >= 0, NSMaxRange(r) < last.count else { return nil }
        let from = last[r.location]
        return NSRange(location: from, length: r.length == 0 ? 0 : max(0, first[NSMaxRange(r)] - from))
    }
}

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

    /// The line that reads `words`: all of it, else a part of it, else one that
    /// was written out longer. Found in the text as it is now; a number can be old.
    public func find(_ words: String) -> [Int] {
        func plain(_ s: String) -> String { s.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ") }
        let want = plain(words)
        guard !want.isEmpty else { return [] }
        let all = text.components(separatedBy: "\n").map(plain)
        for same in [{ $0 == want }, { $0.contains(want) }, { $0.count > 5 && want.contains($0) }] as [(String) -> Bool] {
            let hits = all.indices.filter { same(all[$0]) }.map { $0 + 1 }
            if !hits.isEmpty { return hits }
        }
        return []
    }

    public struct Edit: Equatable, Sendable {
        public var range: NSRange
        public var text: String
    }

    /// The same edit over whole lines that begin and end with words, for a box
    /// that can not say "before the break" or "after it".
    public func whole(_ e: Edit) -> Edit {
        var from = number(at: e.range.location), to = number(at: NSMaxRange(e.range))
        while from > 1, range(from).length == 0 { from -= 1 }
        while to < count, range(to).length == 0 { to += 1 }
        while to > from, range(to).length == 0 { to -= 1 }  // nothing below it: up to the last words
        let start = starts[from - 1], end = max(NSMaxRange(range(to)), NSMaxRange(e.range))
        let s = text as NSString
        return Edit(range: NSRange(location: start, length: end - start),
                    text: s.substring(with: NSRange(location: start, length: e.range.location - start)) + e.text
                        + s.substring(with: NSRange(location: NSMaxRange(e.range), length: end - NSMaxRange(e.range))))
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

    /// The lines between two heights, counted from a line whose place is known.
    public func inSight(top: Double, bottom: Double, caretLine: Int, at y: Double, height: Double) -> NSRange? {
        guard height > 1, bottom > top else { return nil }
        let first = max(1, caretLine + Int(((top - y) / height).rounded(.up))), last = min(count, caretLine + Int(((bottom - y) / height).rounded(.down)) - 1)
        guard first <= last else { return nil }
        return NSRange(location: starts[first - 1], length: max(1, NSMaxRange(range(last)) - starts[first - 1]))
    }

    /// How much of a line the state shows: a paragraph can be one long line, and
    /// near the caret it is the one being edited.
    public static func shown(_ n: Int, caret: Int, selected: ClosedRange<Int>? = nil) -> Int {
        abs(n - caret) <= 2 || selected?.contains(n) == true ? 3000 : 240
    }

    /// The first of these lines that the state only showed the start of.
    public func cut(_ lines: ClosedRange<Int>, caret: Int, selected: ClosedRange<Int>? = nil) -> Int? {
        lines.first { $0 <= count && line($0).count > Self.shown($0, caret: caret, selected: selected) }
    }

    /// About `span` lines around the caret, for the state. When the user has
    /// scrolled away from it, what they see.
    public func around(caret: Int, selected: NSRange, span: Int = 40, visible: NSRange? = nil) -> CoreText {
        let c = number(at: min(caret, length))
        var seen: ClosedRange<Int>?
        if let v = visible, v.length > 0, v.location >= 0, v.location < length, v.length < length {
            seen = number(at: v.location)...number(at: min(NSMaxRange(v), length) - 1)
        }
        let middle = seen.map { $0.contains(c) ? c : ($0.lowerBound + $0.upperBound) / 2 } ?? c
        let first = max(1, min(middle - span / 2, count - span + 1)), last = min(count, first + span - 1)
        let inside = selected.length > 0 && NSMaxRange(selected) <= length ? number(at: selected.location)...number(at: NSMaxRange(selected)) : nil
        // Bridge once for the whole excerpt, and never count all of a long line.
        let source = text as NSString
        let excerpt = (first...last).map { n -> String in
            let line = source.substring(with: range(n)), most = Self.shown(n, caret: c, selected: inside)
            guard let end = line.index(line.startIndex, offsetBy: most, limitedBy: line.endIndex), end < line.endIndex else { return line }
            return line[..<end] + "…"
        }
        var t = CoreText(first: first, total: count, caret: c, column: min(caret, length) - starts[c - 1] + 1, lines: excerpt)
        t.seen = seen.map { [$0.lowerBound, $0.upperBound] }
        if selected.length > 0, selected.location + selected.length <= length {
            t.selected = [number(at: selected.location), number(at: selected.location + selected.length)]
            t.selection = String(source.substring(with: selected).prefix(200))
        }
        return t
    }
}

public enum StepScroll {
    /// One number for many, the same for the same ones in the same order.
    public static func sign(_ values: [Double], from start: Int? = nil) -> Int {
        // Two points are no move: an app can round its places anew each time.
        values.reduce(start ?? 17) { ($0 &* 31 &+ Int(($1.isFinite ? max(-1e6, min(1e6, $1)) : 0) / 3)) & 0x1F_FFFF_FFFF_FFFF }
    }

    /// One page in turns of the wheel, in points. A little stays in sight, so
    /// nothing is passed over.
    public static func page(_ room: Double) -> [Int] {
        var left = max(20, Int(room * 0.85)), out: [Int] = []
        while left > 0 {
            out.append(min(left, 120))
            left -= 120
        }
        return out
    }
}

/// The sides on which a list or a page goes on out of sight.
public struct Edges: OptionSet, Sendable {
    public let rawValue: Int
    public init(rawValue: Int) { self.rawValue = rawValue }
    public static let up = Edges(rawValue: 1), down = Edges(rawValue: 2), left = Edges(rawValue: 4), right = Edges(rawValue: 8)

    public init(up: Bool, down: Bool) { self = [up ? .up : [], down ? .down : []] }

    /// Parts of one text: most go on in the line where the one before ends.
    /// Items of a list each start below the one before.
    public static func flows(_ parts: [CGRect]) -> Bool {
        guard parts.count > 1 else { return true }
        return zip(parts, parts.dropFirst()).filter { $1.minY < $0.maxY - 2 && $1.maxY > $0.minY + 2 }.count * 2 >= parts.count - 1
    }

    /// Nothing or one point high or wide, as Chrome draws what is out of sight.
    public static func isFlat(_ f: CGRect) -> Bool { f.height < 1.5 || f.width < 1.5 }

    /// Chrome shrinks what is out of sight to nothing, at the edge it is behind.
    /// One such child can be a hidden label; the two first or last are a list. At
    /// the end of the window one is enough: the page goes on below.
    public static func flat(_ first: [CGRect], _ last: [CGRect], in f: CGRect, window: CGRect? = nil) -> Edges {
        func all(_ r: [CGRect], _ is_: (CGRect) -> Bool) -> Bool { r.count == 2 && r.allSatisfy(is_) }
        var out: Edges = []
        if all(first, { $0.height < 1.5 && $0.width > 1.5 && $0.maxY <= f.minY + 1.5 }) { out.insert(.up) }
        if all(last, { $0.height < 1.5 && $0.width > 1.5 && $0.minY >= f.maxY - 1.5 }) { out.insert(.down) }
        if let w = window, abs(f.maxY - w.maxY) < 2, let k = last.last, k.height < 1.5, k.width > 1.5, k.minY >= f.maxY - 1.5 { out.insert(.down) }
        if all(first, { $0.width < 1.5 && $0.maxX <= f.minX + 1.5 }) { out.insert(.left) }
        if all(last, { $0.width < 1.5 && $0.minX >= f.maxX - 1.5 }) { out.insert(.right) }
        return out
    }
}
