import AppKit
import ApplicationServices
import FreefallCore

/// The general core's hands and eyes: `look` reads what is in front, `run`
/// does one tool line. Knows no app, job or request; asks first by what the
/// control itself says (StepRisk). Everything runs on the executor's queue.
final class CoreStepper {
    private let executor: Executor
    private var states: [Seen] = []
    /// The question waiting for an answer, and what it was asked about.
    private var asked: Asked?
    /// Where the model was told that delete keys act on the text.
    private var toldText: String?
    private struct Asked: Equatable {
        let what: String, pid: pid_t, window: AXUIElement?, context: String, focus: AXUIElement?, at: NSRange?
        static func == (a: Asked, b: Asked) -> Bool {
            a.what == b.what && a.pid == b.pid && a.context == b.context && a.at == b.at && same(a.window, b.window) && same(a.focus, b.focus)
        }
        private static func same(_ a: AXUIElement?, _ b: AXUIElement?) -> Bool {
            a.flatMap { x in b.map { CFEqual(x, $0) } } ?? (a == nil && b == nil)
        }
    }
    private var woken: Set<pid_t> = [], roused: [CFHashCode: Int] = [:]
    private var menuCache: [pid_t: (at: Date, items: [MenuItem])] = [:]
    private var nameCache: [pid_t: (at: Date, window: String, menus: [CoreMenu])] = [:]
    private var alive: () -> Bool = { true }  // only during run, on the executor queue
    private var stop = DispatchSemaphore(value: 0)
    private var count = 0
    private var ownCopies = 0  // clipboard changes made to paste, and taken back
    private var owed: (copy: Int, restore: () -> Int)?  // after a stop: the old clipboard, still to give back
    private let queue: DispatchQueue  // `run` is called here
    private var quick = false  // `open` of the app already in front: little to wait for
    private var ticked: AXNode?  // the menu item just chosen, if it was on already

    init(executor: Executor, queue: DispatchQueue = .main) {
        self.executor = executor
        self.queue = queue
        // Accessibility knows who is in front at once; NSWorkspace can lag by
        // seconds, and an app that had come forward was reported as still behind.
        // Without it every element waits up to 6 s for an app that hangs.
        AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 1.5)
        executor.frontmostPID = {
            if let p = Apps.keyboardFocus, NSRunningApplication(processIdentifier: p)?.activationPolicy == .regular { return p }
            return Apps.frontmost?.processIdentifier
        }
    }

    /// What the numbers of one state stand for.
    private struct Seen {
        let id: String
        let pid: pid_t
        let nodes: [Int: (node: AXNode, role: String, name: String, inDialog: Bool)]
        let focus: AXNode?
        let lines: StepLines?
        var window: AXUIElement?
        var caret = 0  // its line
        var selected: ClosedRange<Int>?  // lines
    }

    struct MenuItem {
        var path: [String]
        var char: String  // lowercased key of its shortcut, "" without one
        var mods: Int  // AXMenuItemCmdModifiers
    }

    enum Refused: Error {
        case failed(String)
        case ask(String)
        case already  // it was so before
    }

    // MARK: - reading

    private static func attributes(_ n: AXNode, _ names: [String]) -> [AnyObject]? {
        var out: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(n.element, names as CFArray, [], &out) == .success,
              let values = out as? [AnyObject], values.count == names.count else { return nil }
        return values
    }

    private static func frame(_ position: AnyObject, _ size: AnyObject) -> CGRect? {
        var p = CGPoint.zero, z = CGSize.zero
        guard CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID(),
              AXValueGetValue(position as! AXValue, .cgPoint, &p), AXValueGetValue(size as! AXValue, .cgSize, &z) else { return nil }
        return CGRect(origin: p, size: z)
    }

    /// Several attributes in one call: one app answer instead of ten.
    struct Read {
        var role = "", subrole = "", title = "", label = "", placeholder = "", help = ""
        var enabled = true, selected = false
        var frame: CGRect?
        var children: [AXNode] = []

        static let names = [kAXRoleAttribute, kAXSubroleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, "AXPlaceholderValue",
                            kAXHelpAttribute, kAXEnabledAttribute, kAXSelectedAttribute,
                            kAXPositionAttribute, kAXSizeAttribute, kAXChildrenAttribute]

        init?(_ n: AXNode) {
            guard let v = CoreStepper.attributes(n, Self.names) else { return nil }
            func s(_ i: Int) -> String { (v[i] as? String) ?? "" }
            role = s(0); subrole = s(1); title = s(2); label = s(3); placeholder = s(4); help = s(5)
            enabled = (v[6] as? Bool) ?? true
            selected = (v[7] as? Bool) ?? false
            frame = CoreStepper.frame(v[8], v[9])
            children = ((v[10] as? [AXUIElement]) ?? []).map(AXNode.init)
            // The columns of an Open or Save window call themselves empty and
            // name what they hold elsewhere.
            if role == "AXScrollArea", children.isEmpty { children = n.contents }
            // The choices of a list in a web page have their words only as a value.
            if role == "AXMenuItem", name.isEmpty { title = n.value ?? "" }
        }

        var name: String {
            let n = [title, label, placeholder, help].first { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty } ?? ""
            return String(n.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(120))
        }
    }

    /// The app in front, never Freefall: its own panel can take focus.
    private func frontApp() -> NSRunningApplication? {
        let own = ProcessInfo.processInfo.processIdentifier
        // Accessibility knows at once; NSWorkspace can lag behind.
        if let p = Apps.keyboardFocus, p != own, let f = NSRunningApplication(processIdentifier: p), f.activationPolicy == .regular { return f }
        if let f = Apps.frontmost, f.processIdentifier != own { return f }
        return screenWindows().first.flatMap { NSRunningApplication(processIdentifier: $0.pid) }
    }

    private func screenWindows() -> [(pid: pid_t, app: String, title: String, frame: CGRect)] {
        let own = ProcessInfo.processInfo.processIdentifier
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else { return [] }
        return info.compactMap { w in
            guard w[kCGWindowLayer as String] as? Int == 0, let pid = w[kCGWindowOwnerPID as String] as? pid_t, pid != own,
                  (w[kCGWindowAlpha as String] as? Double ?? 1) > 0, let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { return nil }
            let f = CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0)
            guard f.width > 80, f.height > 60 else { return nil }
            return (pid, w[kCGWindowOwnerName as String] as? String ?? "", w[kCGWindowName as String] as? String ?? "", f)
        }
    }

    private static func isVault(_ app: NSRunningApplication, title: String = "") -> Bool {
        PasswordManagers.matches(bundleID: app.bundleIdentifier, appName: app.localizedName, title: title)
    }

    /// Chromium and Electron apps show their controls only when asked.
    private func wake(_ root: AXNode, _ pid: pid_t) {
        guard woken.insert(pid).inserted else { return }
        root.set("AXManualAccessibility", kCFBooleanTrue)
        if root.string("AXEnhancedUserInterface") == nil { return }
        // Only where the app has it. It can slow window moves, so `window` turns it off for a moment.
        root.set("AXEnhancedUserInterface", kCFBooleanTrue)
    }

    /// Some apps draw what is in a window themselves and tell of it only after
    /// somebody asked what the words in the middle are. Once for each window;
    /// one that is still being filled gets a few more looks.
    private func rouse(_ window: AXNode, _ root: AXNode) {
        let key = CFHash(window.element), tries = roused[key, default: 0]
        guard tries < 6, let f = window.frame, f.width > 200, f.height > 200 else { return }
        roused[key] = tries + 1
        guard let n = root.element(at: CGPoint(x: f.midX, y: f.midY)), n.role == "AXUnknown" else { return }
        roused[key] = 6
        let was = root.focused?.role
        _ = n.title; _ = n.value
        let end = Date().addingTimeInterval(0.6)
        while alive(), Date() < end, root.focused?.role == was { Thread.sleep(forTimeInterval: 0.03) }
    }

    static func short(_ role: String, _ subrole: String) -> String {
        if role == "AXTextField", subrole == "AXSearchField" { return "search field" }
        if role == "AXRadioButton", subrole == "AXTabButton" { return "tab" }
        let known = ["AXTextField": "text field", "AXTextArea": "text area", "AXStaticText": "text", "AXCheckBox": "checkbox",
                     "AXRadioButton": "radio", "AXPopUpButton": "popup", "AXMenuItem": "menu item", "AXMenuButton": "menu button",
                     "AXComboBox": "combo box", "AXDisclosureTriangle": "disclosure", "AXMenuBarItem": "menu bar item"]
        return known[role] ?? role.replacingOccurrences(of: "AX", with: "").lowercased()
    }

    private static let listed: Set<String> = AXNode.textRoles.union(AXNode.pressRoles)
        .union(["AXStaticText", "AXHeading", "AXCell", "AXRow", "AXImage", "AXSlider", "AXIncrementor", "AXSwitch", "AXToggle"])
    private static let controls: Set<String> = ["AXCheckBox", "AXRadioButton", "AXSwitch", "AXToggle", "AXSlider", "AXPopUpButton", "AXIncrementor"]
    private static let rows: Set<String> = ["AXRow", "AXCell"]

    /// The words inside a row, for a row without a name of its own.
    private func words(in n: AXNode, read: Read? = nil, limit: Int = 36) -> String {
        var out: [String] = [], stack = [n], seen = 0
        while let x = stack.popLast(), seen < limit, out.count < 10, alive() {
            seen += 1
            guard let r = (seen == 1 ? read : nil) ?? Read(x), !ElementContext.isSecure(role: r.role, subrole: r.subrole) else { continue }
            if AXNode.textRoles.contains(r.role), Executor.mayBeSecure(x) { continue }
            let own = r.role == "AXStaticText" || r.role == "AXTextField" ? (x.value ?? r.name)
                : r.role == "AXTextArea" || (r.role == "AXCell" && r.children.isEmpty) ? StepNames.cell(r.name, x.value ?? "") : r.name
            if !own.isEmpty, !out.contains(own) { out.append(String(own.prefix(80))) }
            stack.append(contentsOf: r.children.reversed())
        }
        return out.joined(separator: " · ") + (stack.isEmpty ? "" : " …")
    }

    /// The page, the document or the longest list in front, from its beginning
    /// to its end, also what is out of sight. A long one comes in parts: `after`
    /// is how many lines were read before.
    private func wholeText(_ app: NSRunningApplication, after: Int = 0) throws -> (lines: [String], more: Bool) {
        let root = AXNode.application(pid: app.processIdentifier)
        guard let window = root.node(kAXFocusedWindowAttribute) ?? root.windows.first else { return ([], false) }
        // Asked again for this very window: another one may have come in front since the look.
        guard !Self.isVault(app, title: window.title ?? "") else { throw Refused.failed("this app holds passwords; it is not read") }
        let end = Date().addingTimeInterval(after > 0 ? 8 : 4), most = 15_000
        if let f = root.focused, f.role == "AXTextArea", !f.isInPage, !Executor.mayBeSecure(f), let v = f.value, !v.isEmpty {
            if after == 0 { return (String(v.prefix(most)).components(separatedBy: "\n"), v.utf16.count > most && v.count > most) }
            let rest = v.split(separator: "\n", maxSplits: after, omittingEmptySubsequences: false)
            guard rest.count > after else { return ([], false) }
            return (String(rest[after].prefix(most)).components(separatedBy: "\n"), rest[after].count > most)
        }
        // The largest page, else the largest panel that scrolls.
        // A sheet has no panel around it.
        var pages: [(AXNode, CGFloat)] = [], panels = pages, tables = pages, search = [window], seen = 0
        let sight = window.frame ?? .infinite
        while let n = search.popLast(), seen < 700, Date() < end, alive() {
            seen += 1
            guard let r = Read(n) else { continue }
            let size = r.frame.map { $0.width * $0.height } ?? 0
            if r.role == "AXWebArea" { pages.append((n, size)); continue }
            if r.role == "AXScrollArea" { panels.append((n, size)) }
            if r.role == "AXTable", let f = r.frame?.intersection(sight), !f.isNull { tables.append((n, f.width * f.height)) }
            if r.role != "AXRow" { search.append(contentsOf: r.children.prefix(80).reversed()) }
        }
        if let s = root.focused?.sheet, let f = s.frame?.intersection(sight), !f.isNull { tables.append((s, f.width * f.height)) }
        guard let from = pages.max(by: { $0.1 < $1.1 })?.0 ?? (panels + tables).max(by: { $0.1 < $1.1 })?.0 else { return ([], false) }
        var out: [String] = [], count = 0, last = -1, stack = [(from, 0)], groups = 0
        func add(_ s: String, _ group: Int) {
            let t = s.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            guard !t.isEmpty else { return }
            if out.count >= after { count += t.count }
            // The words of one paragraph come in pieces, one for each link in it.
            if group >= 0, group == last, !out.isEmpty, out[out.count - 1].count < 600 { out[out.count - 1] += " " + t } else { out.append(t) }
            last = group
        }
        while let (n, group) = stack.popLast(), count < most, Date() < end, alive() {
            guard let r = Read(n), !ElementContext.isSecure(role: r.role, subrole: r.subrole) else { continue }
            switch r.role {
            case "AXStaticText": add(n.value ?? r.name, group)
            case "AXRow": add(words(in: n, read: r, limit: 60), -1)
            case "AXButton", "AXMenuButton", "AXScrollBar", "AXMenu", "AXImage", "AXColumn": continue  // a column has the cells of the rows again
            case "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXTextField", "AXTextArea", "AXComboBox":
                if AXNode.textRoles.contains(r.role), Executor.mayBeSecure(n) { continue }
                let v = n.value ?? (n.attr(kAXValueAttribute) as? NSNumber).map { $0.intValue == 0 ? "off" : "on" } ?? ""
                add(r.name + (v.isEmpty || v == r.name ? "" : ": " + String(v.prefix(500))), -1)
            default:
                if r.children.isEmpty { if r.role == "AXLink" || r.role == "AXHeading" { add(r.name, group) }; continue }
                // A link or a bold word stands in the sentence around it.
                let inline = r.role == "AXLink" || (r.role == "AXGroup" && r.children.count == 1 && group != 0)
                if !inline { groups += 1 }
                let own = inline ? group : groups
                stack.append(contentsOf: r.children.reversed().map { ($0, own) })
            }
        }
        return (Array(out.dropFirst(after)), !stack.isEmpty)
    }

    static func notInDock(_ w: AXNode) -> Bool { w.attr(kAXMinimizedAttribute) as? Bool != true }

    func look() -> (CoreState?, String?) {
        guard AXPermission.trusted else { return (nil, "no_accessibility_permission") }
        guard let app = frontApp() else { return (nil, "no_front_app") }
        let pid = app.processIdentifier
        count += 1
        let id = "s\(count)"
        var state = CoreState(id: id, app: app.localizedName ?? "", window: "")
        state.copies = NSPasteboard.general.changeCount - ownCopies
        state.sound = executor.sound()
        for w in screenWindows() where state.windows.count < 12 {
            guard let owner = NSRunningApplication(processIdentifier: w.pid), owner.activationPolicy == .regular, !Self.isVault(owner, title: w.title) else { continue }
            let a = screen(for: w.frame)
            let parts: [CGFloat] = [(w.frame.minX - a.minX) / a.width, (w.frame.minY - a.minY) / a.height,
                                    w.frame.width / a.width, w.frame.height / a.height]
            state.windows.append(CoreWindow(app: owner.localizedName ?? w.app, title: String(w.title.prefix(120)),
                                            rect: parts.map { (Double($0) * 100).rounded() / 100 }))
        }
        let root = AXNode.application(pid: pid)
        AXUIElementSetMessagingTimeout(root.element, 1.0)
        // A window in the Dock can still be the focused one; nobody sees it.
        let window = [root.node(kAXFocusedWindowAttribute), root.node(kAXMainWindowAttribute)].compactMap { $0 }.first(where: Self.notInDock)
            ?? root.windows.first(where: Self.notInDock)
        state.window = String((window?.title ?? "").prefix(160))
        state.saved = Self.lastWritten(window)
        // A vault is never read.
        if Self.isVault(app, title: state.window) {
            state.window = ""
            state.thin = true
            remember(Seen(id: id, pid: pid, nodes: [:], focus: nil, lines: nil))
            return (state, nil)
        }
        wake(root, pid)
        if let window { rouse(window, root) }

        let focus = root.typing
        var lines: StepLines?
        if let focus, let r = Read(focus) {
            let secure = focus.isSecure
            let isText = AXNode.textRoles.contains(r.role)
            state.focus = CoreElement(n: 0, role: secure && isText ? "password field" : Self.short(r.role, r.subrole),
                                      name: secure && isText ? "" : r.name)
            if let cell = focus.cell { state.focus = CoreElement(n: 0, role: "cell", name: words(in: cell)) }
            if isText, !secure, let v = focus.value, v.utf16.count < 4_000_000 {
                let sel = Executor.AXTextField.ofPage(focus).field.readRange() ?? NSRange(location: 0, length: 0)
                let l = StepLines(v)
                lines = l
                state.text = l.around(caret: sel.location + sel.length, selected: sel, visible: Self.visible(focus, l, near: sel.location))
            }
        }

        // Another window of the app can call itself a dialog too: only the one in use counts.
        var layers = AXSearch.transientRoots(root, windows: window.map { [$0] } ?? []).filter { l in
            l.node.role != "AXWindow" || window.map { CFEqual($0.element, l.node.element) } ?? true
        }
        if let top = layers.last, top.layer == "menu" { layers.append((Self.innermost(top.node), "menu")) }
        var nodes: [Int: (node: AXNode, role: String, name: String, inDialog: Bool)] = [:]
        paragraphs = []
        if let top = layers.last {
            state.layer = top.layer
            if top.layer != "menu" {
                let text = AXSearch.dialogText(top.node, title: top.node.title)
                state.layer_text = text.isEmpty ? nil : text
            }
            walk(top.node, bounds: nil, dialog: top.layer != "menu", focus: focus, into: &state, nodes: &nodes)
            // A draft or a list of offers in a page calls itself a dialog and closes nothing off.
            if top.layer == "dialog", let window, let page = Self.page(beside: top.node, window, root) {
                let first = state.elements.count + 1, ends = (state.above, state.below, state.left, state.right)
                walk(page, bounds: window.frame, dialog: false, focus: focus, without: top.node, into: &state, nodes: &nodes)
                let both = { (a: [Int]?, b: [Int]?) in a == nil ? b : Set((a ?? []) + (b ?? [])).sorted() }
                state.above = both(ends.0, state.above); state.below = both(ends.1, state.below)
                state.left = both(ends.2, state.left); state.right = both(ends.3, state.right)
                if state.elements.count >= first { state.beside = first }
            }
        } else if let window {
            walk(window, bounds: window.frame, dialog: false, focus: focus, into: &state, nodes: &nodes)
            // The sheet in use can hang from its cell before the window tells of it.
            if let sheet = focus?.sheet, !nodes.values.contains(where: { Self.rows.contains($0.role) }) {
                walk(sheet, bounds: window.frame, dialog: false, focus: focus, into: &state, nodes: &nodes)
            }
        }
        if state.elements.count < 4, state.text == nil, state.layer == nil { state.thin = true }
        if let s = window?.attr(kAXDocumentAttribute) as? String, s.hasPrefix("http") { state.page = s }
        trueSelection(nodes, &state)
        insides(&nodes, &state)
        if let focus, let k = nodes.first(where: { CFEqual($0.value.node.element, focus.element) })?.key {
            state.focus?.n = k
            if state.focus?.name.isEmpty == true, let e = state.elements.first(where: { $0.n == k }) { state.focus?.name = e.name }
        }
        if state.layer != "menu", let b = (layers.last?.node ?? window)?.node(kAXDefaultButtonAttribute) ?? window?.node(kAXDefaultButtonAttribute),
           let r = Read(b), !r.name.isEmpty { state.returns = String(r.name.prefix(60)) }
        guard alive() else { return (nil, "stopped") }
        state.menus = menuNames(root, pid, window: state.window)
        guard alive() else { return (nil, "stopped") }
        remember(Seen(id: id, pid: pid, nodes: nodes, focus: focus, lines: lines, window: window?.element, caret: state.text?.caret ?? 0,
                      selected: state.text?.selected.flatMap { $0.count == 2 && $0[0] <= $0[1] ? $0[0]...$0[1] : nil }))
        return (state, nil)
    }

    /// A line in a column that is scrolled away: moves the columns until it shows.
    private func reveal(_ line: AXNode) {
        var at = line.parent, column: AXNode?
        for _ in 0..<4 { if at?.role == "AXScrollArea" { column = at; break }; at = at?.parent }
        guard let column, let c = column.frame, let view = column.parent, view.role == "AXScrollArea", let v = view.frame,
              c.minX < v.minX - 2 || c.maxX > v.maxX + 2, let bar = view.node(kAXHorizontalScrollBarAttribute) else { return }
        let places = view.children.filter { $0.role == "AXScrollArea" }.compactMap(\.frame)
        guard let from = places.map(\.minX).min(), let to = places.map(\.maxX).max(), to - from > v.width else { return }
        let want = min(max((c.midX - from - v.width / 2) / (to - from - v.width), 0), 1)
        guard bar.set(kAXValueAttribute, NSNumber(value: Double(want))) else { return }
        let end = Date().addingTimeInterval(0.5)
        while alive(), Date() < end, let now = column.frame, now.minX < v.minX - 2 || now.maxX > v.maxX + 2 { Thread.sleep(forTimeInterval: 0.02) }
    }

    /// The lists of a web page take the choice when it is pressed, but stay
    /// open. Escape closes them and keeps it; Return would take the line that
    /// is lit on the screen, which can be another one. The field then says
    /// what it holds, and only that counts.
    private func finish(_ item: AXNode, _ root: AXNode) throws {
        guard let field = item.parent?.parent, field.role == "AXPopUpButton", let want = Read(item)?.name, !want.isEmpty else { return }
        func open() -> Bool { root.focused?.role == "AXMenuItem" }
        func wait(_ s: Double, while busy: () -> Bool) {
            let end = Date().addingTimeInterval(s)
            while alive(), busy(), Date() < end { Thread.sleep(forTimeInterval: 0.02) }
        }
        wait(0.15, while: open)
        guard alive(), open() else { return }  // most lists close by themselves
        for _ in 0..<3 where alive() && open() {
            let out = executor.execute(.press(keys: ["escape"]), mapping: nil, confirmed: false, stillAimed: { [self] in alive() && open() })
            if !out.ok, open() { throw Refused.failed(out.error ?? "the list stays open") }
            wait(0.4, while: open)
        }
        func plain(_ s: String?) -> String { (s ?? "").split(whereSeparator: \.isWhitespace).joined(separator: " ") }
        wait(0.5) { !plain(field.value).hasPrefix(want) }
        let now = plain(field.value)
        if alive(), !now.isEmpty, !now.hasPrefix(want) { throw Refused.failed("the list shows \"\(now.prefix(80))\" now, not \"\(want)\"") }
    }

    /// The open submenu of an open menu, as deep as it goes.
    private static func innermost(_ menu: AXNode) -> AXNode {
        var m = menu
        for _ in 0..<5 {
            guard let on = m.children.first(where: { ($0.attr(kAXSelectedAttribute) as? Bool) == true }),
                  let sub = on.children.first, let f = sub.frame, f.width > 1, f.height > 1, !sub.children.isEmpty else { break }
            m = sub
        }
        return m
    }

    /// When the file this window shows was last written. Only its date is read.
    private static func lastWritten(_ window: AXNode?) -> Double? {
        guard let s = window?.attr(kAXDocumentAttribute) as? String, let url = URL(string: s), url.isFileURL else { return nil }
        var st = stat()
        guard stat(url.path, &st) == 0, st.st_mode & S_IFMT == S_IFREG else { return nil }
        return Double(st.st_mtimespec.tv_sec) + Double(st.st_mtimespec.tv_nsec) / 1e9
    }

    private func remember(_ s: Seen) {
        states.append(s)
        if states.count > 16 { states.removeFirst() }
    }

    /// Java apps call every row of a tree selected. A click that worked then
    /// looked like nothing had changed. The tree itself knows which ones are.
    private func trueSelection(_ nodes: [Int: (node: AXNode, role: String, name: String, inDialog: Bool)], _ state: inout CoreState) {
        let rows = nodes.filter { $0.value.role == "AXRow" }
        guard rows.count > 1, rows.keys.allSatisfy({ state.elements[$0 - 1].selected == true }) else { return }
        var known: [(tree: AXNode, places: [CGRect])] = []
        for (k, row) in rows {
            guard let tree = row.node.parent, let f = row.node.frame else { continue }
            if !known.contains(where: { CFEqual($0.tree.element, tree.element) }) {
                guard let on = tree.attr(kAXSelectedRowsAttribute) as? [AXUIElement] else { continue }
                known.append((tree, on.compactMap { AXNode($0).frame }))
            }
            let places = known.first { CFEqual($0.tree.element, tree.element) }?.places ?? []
            state.elements[k - 1].selected = places.contains { abs($0.minX - f.minX) < 1.5 && abs($0.minY - f.minY) < 1.5 } ? true : nil
        }
    }

    private var paragraphs: Set<Int> = []  // of the state being made

    /// The words of texts and links that run on, or nil when something else is among them.
    private func inline(_ kids: [AXNode], depth: Int = 0) -> (text: String, links: Int, plain: Int)? {
        var text = "", links = 0, plain = 0, parts: [CGRect] = []
        for k in kids {
            guard alive(), let r = Read(k) else { return nil }
            if let f = r.frame {
                if Edges.isFlat(f) { continue }  // out of sight
                parts.append(f)
            }
            switch r.role {
            case "AXStaticText":
                let v = k.value ?? r.name
                text += v
                plain += v.filter(\.isLetter).count
            case "AXLink":
                text += r.name
                links += 1
            case "AXImage": continue
            case "AXGroup" where depth < 3 && r.name.isEmpty:
                guard let more = inline(r.children, depth: depth + 1) else { return nil }
                text += " " + more.text
                links += more.links
                plain += more.plain
            default: return nil
            }
            if text.count > 6000 { break }
        }
        guard Edges.flows(parts) else { return nil }
        return (text.trimmingCharacters(in: .whitespacesAndNewlines), links, plain)
    }

    /// A row is one element, with all its words. What can be pressed in it comes
    /// after everything else: the comments of a story, the star of a mail.
    private func insides(_ nodes: inout [Int: (node: AXNode, role: String, name: String, inDialog: Bool)], _ state: inout CoreState) {
        let deadline = Date().addingTimeInterval(0.25)
        for k in nodes.filter({ Self.rows.contains($0.value.role) || paragraphs.contains($0.key) }).keys.sorted() {
            guard let row = nodes[k] else { continue }
            var stack = Array(row.node.children.reversed()), seen = 0, found = 0
            while let x = stack.popLast(), seen < 40, found < 8 {
                guard alive(), Date() < deadline, state.elements.count < 240 else { return }
                seen += 1
                guard let r = Read(x), !r.role.isEmpty, !ElementContext.isSecure(role: r.role, subrole: r.subrole) else { continue }
                if AXNode.pressRoles.contains(r.role) {
                    // Named as its row: the row is it.
                    guard !r.name.isEmpty, r.name != row.name, let f = r.frame, f.width > 2, f.height > 2 else { continue }
                    if paragraphs.contains(k), !r.name.contains(where: \.isLetter) { continue }  // [12], a footnote
                    found += 1
                    let n = state.elements.count + 1
                    var e = CoreElement(n: n, role: Self.short(r.role, r.subrole), name: r.name, selected: r.selected ? true : nil, disabled: r.enabled ? nil : true)
                    e.inside = k
                    state.elements.append(e)
                    nodes[n] = (x, r.role, r.name, row.inDialog)
                } else { stack.append(contentsOf: r.children.reversed()) }
            }
        }
    }

    private func goesOn(_ places: [(k: Int, frame: CGRect)], _ panes: [(frame: CGRect, on: Edges)], _ page: Edges, _ state: inout CoreState) {
        var up: [Int] = [], down: [Int] = [], left: [Int] = [], right: [Int] = []
        for p in panes where !p.on.isEmpty {
            let mine = places.filter { p.frame.contains(CGPoint(x: $0.frame.midX, y: $0.frame.midY)) }
                // A list inside this pane has its own bar.
                .filter { e in !panes.contains { $0.frame != p.frame && p.frame.contains($0.frame) && $0.frame.contains(CGPoint(x: e.frame.midX, y: e.frame.midY)) } }
            if p.on.contains(.up), let k = mine.min(by: { $0.frame.minY < $1.frame.minY })?.k { up.append(k) }
            if p.on.contains(.down), let k = mine.max(by: { $0.frame.maxY < $1.frame.maxY })?.k { down.append(k) }
            if p.on.contains(.left), let k = mine.min(by: { $0.frame.minX < $1.frame.minX })?.k { left.append(k) }
            if p.on.contains(.right), let k = mine.max(by: { $0.frame.maxX < $1.frame.maxX })?.k { right.append(k) }
        }
        if panes.allSatisfy({ $0.on.isDisjoint(with: [.up, .down]) }) {  // a page without a bar of its own
            if page.contains(.up) { up.append(0) }
            if page.contains(.down) { down.append(0) }
        }
        // A part inside a part ends on the same element.
        up = Set(up).sorted(); down = Set(down).sorted(); left = Set(left).sorted(); right = Set(right).sorted()
        state.above = up.isEmpty ? nil : up
        state.below = down.isEmpty ? nil : down
        state.left = left.isEmpty ? nil : left
        state.right = right.isEmpty ? nil : right
    }

    /// The page around a dialog, when the links and buttons beside the dialog
    /// can be clicked. Under a cover they can not.
    private static func page(beside dialog: AXNode, _ window: AXNode, _ root: AXNode) -> AXNode? {
        var at = dialog.parent, page: AXNode?
        for _ in 0..<60 {
            guard let n = at else { break }
            if n.role == "AXWebArea" { page = n }
            at = n.parent
        }
        guard let page, let own = dialog.frame, let sight = window.frame.flatMap({ w in page.frame.map { $0.intersection(w) } }), !sight.isNull else { return nil }
        let ask: [String: Any] = ["AXSearchKey": ["AXLinkSearchKey", "AXButtonSearchKey", "AXTextFieldSearchKey", "AXCheckBoxSearchKey"],
                                  "AXResultsLimit": 60, "AXDirection": "AXDirectionNext", "AXVisibleOnly": true, "AXImmediateDescendantsOnly": false]
        var out: AnyObject?
        guard AXUIElementCopyParameterizedAttributeValue(page.element, "AXUIElementsForSearchPredicate" as CFString, ask as CFDictionary, &out) == .success,
              let all = out as? [AXUIElement] else { return nil }
        var free = 0, tried = 0
        for n in all.map(AXNode.init) where tried < 7 {
            guard let f = n.frame, f.width > 3, f.height > 3, case let p = CGPoint(x: f.midX, y: f.midY),
                  sight.contains(p), !own.contains(p), !dialog.holds(n) else { continue }
            tried += 1
            if let hit = root.element(at: p), hit.isRelated(to: n) { free += 1 }
        }
        return free * 2 > tried ? page : nil
    }

    private func walk(_ start: AXNode, bounds: CGRect?, dialog: Bool, focus: AXNode?, without: AXNode? = nil, into state: inout CoreState,
                      nodes: inout [Int: (node: AXNode, role: String, name: String, inDialog: Bool)]) {
        var stack: [(AXNode, String, Bool)] = [(start, "", dialog)]
        var seen = 0
        var reading = 9000  // signs of running text in one state
        let deadline = Date().addingTimeInterval(0.7)
        // Where a list or the page goes on out of sight: nobody can ask for what they do not know of.
        var places: [(k: Int, frame: CGRect)] = [], panes: [(frame: CGRect, on: Edges)] = [], page: Edges = []
        defer {
            goesOn(places, panes, page, &state)
            let zero = bounds?.origin ?? .zero
            state.places = StepScroll.sign(places.flatMap { [$0.frame.minX - zero.x, $0.frame.minY - zero.y] }, from: state.places)
            state.sizes = StepScroll.sign(places.flatMap { [$0.frame.width, $0.frame.height] }, from: state.sizes)
        }
        // Switches and fields without a name, and the words around them.
        var bare: [(k: Int, frame: CGRect)] = [], texts: [(frame: CGRect, name: String)] = [], controls: [CGRect] = []
        defer {
            for b in bare {
                guard let node = nodes[b.k], let i = state.elements.firstIndex(where: { $0.n == b.k }),
                      let name = StepNames.label(for: b.frame, field: AXNode.textRoles.contains(node.role), texts: texts, controls: controls) else { continue }
                state.elements[i].name = name
                nodes[b.k] = (node.node, node.role, name, node.inDialog)
            }
        }
        while let (n, near, inDialog) = stack.popLast() {
            guard alive() else { return }
            // A list of countries is longer than a screen, and every choice counts.
            if seen >= 3000 || state.elements.count >= (state.layer == "menu" ? 400 : 170) || Date() > deadline { state.more = true; break }
            seen += 1
            if let without, CFEqual(n.element, without.element) { continue }
            guard let r = Read(n), !r.role.isEmpty else { continue }
            if let f = r.frame, let b = bounds, f.width > 0, f.height > 0, !f.intersects(b) {
                if f.height > 4, f.width > 4, f.minX < b.maxX, f.maxX > b.minX {
                    if f.minY >= b.maxY { page.insert(.down) } else if f.maxY <= b.minY { page.insert(.up) }
                }
                continue
            }
            // Chrome lays what is out of sight flat at the edge. Forty hidden screens used
            // up the looks before the one that shows. The box of the whole page can lie
            // flat as well: what is in it tells.
            if let f = r.frame, Edges.isFlat(f), !r.children.isEmpty, r.children.count <= 80,
               r.children.allSatisfy({ $0.frame.map(Edges.isFlat) ?? false }) { continue }
            if r.role == "AXScrollArea", let f = r.frame, f.height > 90, panes.count < 12, let v = (n.node(kAXVerticalScrollBarAttribute)?.attr(kAXValueAttribute) as? NSNumber)?.doubleValue {
                panes.append((f, Edges(up: v > 0.01, down: v < 0.99)))
            }
            let first = state.elements.count
            defer { if state.elements.count > first, let f = r.frame { places.append((first + 1, f)) } }
            if ElementContext.isSecure(role: r.role, subrole: r.subrole) {
                let k = state.elements.count + 1
                state.elements.append(CoreElement(n: k, role: "password field", name: ""))
                nodes[k] = (n, "AXSecureTextField", "", inDialog)
                continue
            }
            let own = r.name
            let nowDialog = inDialog || ElementContext.isDialog(role: r.role, subrole: r.subrole, title: own)
            var down = true
            if Self.listed.contains(r.role), let f = r.frame, f.width > 1, f.height > 1 {
                var name = own
                var value: String?
                switch r.role {
                case "AXStaticText", "AXHeading":
                    let v = n.value ?? ""
                    if name.isEmpty { name = StepNames.reading(v, left: &reading) }
                    // A label beside what it shows, like a display that reads "Total" and "576".
                    else if !v.isEmpty, StepNames.plain(v) != StepNames.plain(name) {
                        value = StepNames.reading(v, left: &reading)
                    }
                    down = r.role == "AXHeading" && name.isEmpty
                case "AXRow", "AXCell":
                    if name.isEmpty { name = words(in: n, read: r) }
                case "AXTextField" where focus.map({ CFEqual($0.element, n.element) }) != true && n.actions.contains("AXOpen"):
                    // The name of a file or folder in columns or icons: a thing to choose, not a place to write in.
                    guard let v = n.value, !v.isEmpty, let whole = n.parent, whole.role == "AXGroup" else { break }
                    let k = state.elements.count + 1
                    state.elements.append(CoreElement(n: k, role: "row", name: String(v.prefix(120)), selected: r.selected ? true : nil))
                    nodes[k] = (whole, "AXGroup", v, nowDialog)
                    continue
                case _ where AXNode.textRoles.contains(r.role):
                    // The focused text is in `text`, with its lines.
                    if focus.map({ CFEqual($0.element, n.element) }) != true, !Executor.mayBeSecure(n), let v = n.value, !v.isEmpty {
                        value = String(v.replacingOccurrences(of: "\n", with: " ").prefix(100))
                    }
                    down = false
                case "AXCheckBox", "AXRadioButton", "AXSwitch", "AXToggle", "AXSlider", "AXPopUpButton", "AXIncrementor":
                    value = n.value.map { String($0.prefix(60)) }
                    // On and off, but a list that shows "1" shows a 1.
                    if !["AXSlider", "AXIncrementor", "AXPopUpButton"].contains(r.role) {
                        // Of tabs and choices one is on; a switch says that it is off.
                        let off = r.role == "AXRadioButton" ? nil : "off"
                        value = value == "1" ? "on" : value == "0" ? off : value == "2" ? "partly on" : value
                    }
                default: break
                }
                if r.subrole == "AXCloseButton" { name = "close this window" }
                if r.subrole == "AXMinimizeButton" { name = "minimize this window" }
                if r.subrole == "AXFullScreenButton" || r.subrole == "AXZoomButton" { name = "zoom this window" }
                let control = Self.controls.contains(r.role) || AXNode.textRoles.contains(r.role)
                if control { controls.append(f) }
                if r.role == "AXStaticText", !name.isEmpty, name.count <= 80 { texts.append((f, name)) }
                let useful = !name.isEmpty || control || (AXNode.pressRoles.contains(r.role) && !near.isEmpty)
                if useful, !(r.role == "AXImage" && name.isEmpty) {
                    let k = state.elements.count + 1
                    let shown = name.isEmpty ? (near.isEmpty ? "" : "(no name, in \(near))") : name
                    state.elements.append(CoreElement(n: k, role: Self.short(r.role, r.subrole), name: shown, value: value,
                                                      selected: r.selected ? true : nil, disabled: r.enabled ? nil : true))
                    nodes[k] = (n, r.role, name, nowDialog)
                    if control, name.isEmpty { bare.append((k, f)) }
                    if Self.rows.contains(r.role) || AXNode.pressRoles.contains(r.role) { down = r.role == "AXRow" && name.isEmpty }
                }
            }
            // An open branch of a web page's tree has its leaves inside its own row.
            if r.role == "AXRow", r.subrole == "AXOutlineRow", !down {
                let leaves = r.children.prefix(12).filter { $0.role == "AXGroup" || $0.role == "AXList" }.flatMap { $0.children.prefix(150) }.filter { $0.role == "AXRow" }
                stack.append(contentsOf: leaves.reversed().map { ($0, own, nowDialog) })
            }
            // A line of a page can be a heading with buttons in it. A link that is the title itself stands for the heading.
            if r.role == "AXHeading", !down, n.isInPage || r.children.count > 1 {
                var inner: [AXNode] = [], left = 40, queue = r.children
                while !queue.isEmpty, left > 0 {
                    let kid = queue.removeFirst(); left -= 1
                    let role = kid.role
                    if AXNode.pressRoles.contains(role) || Self.controls.contains(role) || AXNode.textRoles.contains(role) {
                        if kid.words.isEmpty || StepNames.plain(kid.words) != StepNames.plain(own.isEmpty ? n.words : own) { inner.append(kid) }
                        // The heading is as wide as the page, its link only as wide as the words: a click in the middle missed it.
                        else if state.elements.count == first + 1, nodes[first + 1].map({ CFEqual($0.node.element, n.element) }) == true {
                            state.elements[first].role = Self.short(role, kid.subrole)
                            nodes[first + 1] = (kid, role, state.elements[first].name, nowDialog)
                        }
                    } else { queue += kid.children }
                }
                stack.append(contentsOf: inner.reversed().map { ($0, own, nowDialog) })
            }
            guard down else { continue }
            // A paragraph with links in it is one text; its links come at the end.
            if state.elements.count < 165, r.role == "AXGroup", own.isEmpty, (3...120).contains(r.children.count), let f = r.frame, f.height > 8,
               n.attr("AXDOMClassList") != nil, let whole = inline(r.children), whole.links > 0, whole.plain > 10, whole.text.count > 20 {
                let k = state.elements.count + 1
                state.elements.append(CoreElement(n: k, role: "text", name: StepNames.reading(whole.text, left: &reading)))
                nodes[k] = (n, r.role, whole.text, nowDialog)
                paragraphs.insert(k)
                continue
            }
            // Long lists: only what shows.
            var kids = r.children
            // A part of a web page has no bar to ask. What is out of sight in it lies flat at its edge.
            if kids.count > 1, r.role != "AXScrollArea", panes.count < 12, let f = r.frame, f.width > 90, f.height > 20 {
                let on = Edges.flat(kids.prefix(2).compactMap(\.frame), kids.suffix(2).compactMap(\.frame), in: f, window: bounds)
                if !on.isEmpty { panes.append((f, on)) }
            }
            // An Open window has several lists side by side, each with a folder in it.
            if kids.count > (bounds == nil && state.layer != "menu" ? 20 : 60) {
                for a in ["AXVisibleRows", "AXVisibleChildren"] {
                    if let v = n.attr(a) as? [AXUIElement], !v.isEmpty { kids = v.map(AXNode.init); break }
                }
            }
            // In a view with columns: those that show, and the last one. It is
            // the folder they are in, wherever the view is scrolled to.
            if r.role == "AXScrollArea", let f = r.frame, kids.count < 40, kids.contains(where: { $0.role == "AXScrollArea" }) {
                let last = kids.last { $0.role == "AXScrollArea" && !($0.contents.first?.children.isEmpty ?? true) }
                kids = kids.filter { k in
                    k.role != "AXScrollArea" || k.frame.map { $0.intersection(f).width > 20 } ?? true || last.map { CFEqual($0.element, k.element) } == true
                }
            }
            let inner = r.role == "AXWindow" || own.isEmpty ? near : own
            stack.append(contentsOf: kids.reversed().map { ($0, inner, nowDialog) })
        }
    }

    // MARK: - menus

    private static let codes: [Int: String] = Dictionary(Keys.codes.map { (Int($0.value), $0.key) }, uniquingKeysWith: { a, b in min(a, b) })
    private static func key(for code: Int) -> String { codes[code] ?? "" }

    /// The menus of the app, without the Apple menu (sleep, restart, log out): it belongs to no app.
    private func menuBar(_ root: AXNode) -> [(title: String, menu: AXNode)] {
        (root.node(kAXMenuBarAttribute)?.children.dropFirst() ?? []).compactMap { top in
            guard let a = Self.attributes(top, [kAXTitleAttribute, kAXChildrenAttribute]), let t = a[0] as? String, !t.isEmpty,
                  let m = (a[1] as? [AXUIElement])?.first else { return nil }
            return (t, AXNode(m))
        }
    }

    /// What the state shows of them: the first level. Read anew when the window
    /// is another one or a command ran, for names follow both.
    private func menuNames(_ root: AXNode, _ pid: pid_t, window: String) -> [CoreMenu] {
        if let c = nameCache[pid], c.window == window, Date().timeIntervalSince(c.at) < 120 { return c.menus }
        let deadline = Date().addingTimeInterval(1.5)
        var out: [CoreMenu] = []
        for (title, menu) in menuBar(root) {
            var items: [String] = []
            for item in menu.children where items.count < 60 && Date() < deadline && alive() {
                guard let a = Self.attributes(item, [kAXTitleAttribute, kAXChildrenAttribute]), let t = a[0] as? String, !t.isEmpty else { continue }
                items.append(StepNames.lasting(t) + ((a[1] as? [AXUIElement] ?? []).isEmpty ? "" : " ▸"))
            }
            if !items.isEmpty { out.append(CoreMenu(title: title, items: items)) }
        }
        if alive() { nameCache[pid] = (Date(), window, out) }
        return out
    }

    /// Every item with its shortcut, two levels down. Slow: only a shortcut needs it.
    private func menuItems(_ root: AXNode, _ pid: pid_t) -> [MenuItem] {
        if let c = menuCache[pid], Date().timeIntervalSince(c.at) < 120 { return c.items }
        var out: [MenuItem] = []
        let deadline = Date().addingTimeInterval(1.5)
        func visit(_ menu: AXNode, _ path: [String]) {
            for item in menu.children where Date() < deadline && out.count < 900 && alive() {
                guard let a = Self.attributes(item, [kAXTitleAttribute, kAXChildrenAttribute, kAXMenuItemCmdCharAttribute,
                                                     kAXMenuItemCmdModifiersAttribute, kAXMenuItemCmdVirtualKeyAttribute]),
                      let title = a[0] as? String, !title.isEmpty else { continue }
                var char = ((a[2] as? String) ?? "").lowercased()
                if char.isEmpty, let k = a[4] as? Int { char = Self.key(for: k) }
                out.append(MenuItem(path: path + [title], char: char, mods: (a[3] as? Int) ?? 0))
                if path.count < 3, let sub = (a[1] as? [AXUIElement])?.first { visit(AXNode(sub), path + [title]) }
            }
        }
        for (title, menu) in menuBar(root) { visit(menu, [title]) }
        if alive() { menuCache[pid] = (Date(), out) }
        return out
    }

    /// The menu item a shortcut runs, nil when no menu lists it.
    private func menuItem(for keys: [String], _ root: AXNode, _ pid: pid_t) -> MenuItem? {
        let mods = Set(keys.dropLast()), key = keys.last ?? ""
        // AXMenuItemCmdModifiers: 1 shift, 2 option, 4 control, 8 no command.
        var want = 0
        if mods.contains("shift") { want |= 1 }
        if mods.contains("option") { want |= 2 }
        if mods.contains("control") { want |= 4 }
        if !mods.contains("cmd") { want |= 8 }
        let names: Set<String> = [key, Keys.normalize(key) ?? key]
        func named(_ c: String) -> String {
            switch c {
            case "\u{8}", "\u{7f}", "⌫": return "delete"
            case "\r", "\u{3}", "↩": return "return"
            case "\u{1b}", "⎋": return "escape"
            case " ": return "space"
            case "\t": return "tab"
            default: return c
            }
        }
        return menuItems(root, pid).first { !$0.char.isEmpty && ($0.mods & 15) == want && names.contains(named($0.char)) }
    }

    // MARK: - one line

    /// What can be the only thing that changes: a label, a switch, a row.
    static func watches(_ role: String) -> Bool {
        ["AXStaticText", "AXHeading", "AXCheckBox", "AXRadioButton", "AXSwitch", "AXToggle",
         "AXSlider", "AXPopUpButton", "AXIncrementor", "AXRow", "AXCell"].contains(role)
    }

    /// The pressed one and a few of each kind from the last look, also when a long list comes first.
    private func watch(_ line: CoreLine, _ state: String?) -> [(node: AXNode, role: String)] {
        if line.verb == "scroll", line.times == nil, let last = states.last {
            // Some from all over the window: where they stand is what changes.
            let all = last.nodes.sorted { $0.key < $1.key }.map(\.value)
            return stride(from: 0, to: all.count, by: max(1, all.count / 12)).map { (all[$0].node, all[$0].role) }
        }
        guard ["press", "drag", "keys", "menu"].contains(line.verb), let last = states.last else { return [] }
        // `n` counts in the state the line was written for, which can be an older one.
        let pressed = line.n.flatMap { n in states.last { $0.id == state }?.nodes[n] }
        var counts: [String: Int] = [:], out: [(node: AXNode, role: String)] = []
        for e in (pressed.map { [$0] } ?? []) + last.nodes.sorted(by: { $0.key < $1.key }).map(\.value)
        where out.count < 12 && Self.watches(e.role) && counts[e.role, default: 0] < 6 {
            counts[e.role, default: 0] += 1
            out.append((e.node, e.role))
        }
        return out
    }

    struct Glance: Equatable {
        var pid: pid_t = 0
        var window = "", focus = "", layer = "", value = 0, windows = 0, copies = 0
        var range = NSRange(location: 0, length: 0)
        struct Sample: Equatable {
            var name: String
            var value: Int?
            var position: CGPoint?

            func changed(from old: Sample) -> Bool {
                if !name.isEmpty, !old.name.isEmpty, name != old.name { return true }
                if let value, let was = old.value, value != was { return true }
                if let position, let was = old.position, position != was { return true }
                return false
            }
        }
        var content: [Int: Sample] = [:]
        var frame: Glance { var g = self; g.content = [:]; return g }  // all but the content

        // A failed probe or a disappearing reference is not evidence.
        func changed(from before: Glance) -> Bool {
            frame != before.frame || content.contains { n, sample in
                before.content[n].map { sample.changed(from: $0) } ?? false
            }
        }
    }

    private func glance(_ watch: [(node: AXNode, role: String)]) -> Glance {
        var g = Glance()
        guard let app = frontApp() else { return g }
        g.pid = app.processIdentifier
        g.copies = NSPasteboard.general.changeCount - ownCopies
        g.windows = Self.hash(screenWindows().map { ($0.pid, $0.title, $0.frame) }, front: g.pid)
        let root = AXNode.application(pid: g.pid)
        AXUIElementSetMessagingTimeout(root.element, 0.5)
        if let w = root.node(kAXFocusedWindowAttribute) ?? root.node(kAXMainWindowAttribute) {
            let a = Self.attributes(w, [kAXTitleAttribute, kAXPositionAttribute, kAXSizeAttribute])
            let title = a?[0] as? String ?? ""
            g.window = title + "\(a.flatMap { Self.frame($0[1], $0[2]) } ?? .zero)"
            guard !Self.isVault(app, title: title), alive() else { return g }
            g.layer = AXSearch.transientRoots(root, windows: [w]).map { "\($0.layer)\($0.node.frame ?? .zero)\($0.node.children.count)" }.joined()
            if !watch.isEmpty, let window = states.last?.window, CFEqual(w.element, window) {
                for (n, e) in watch.enumerated() {
                    guard alive() else { return g }
                    guard let attrs = Self.attributes(e.node, [kAXRoleAttribute, kAXSubroleAttribute, kAXTitleAttribute,
                                                              kAXDescriptionAttribute, kAXPositionAttribute, kAXSizeAttribute]),
                          attrs[0] as? String == e.role,
                          !ElementContext.isSecure(role: e.role, subrole: attrs[1] as? String ?? "") else { continue }
                    // A sort can move the same rows without changing their names.
                    let row = Self.rows.contains(e.role) || scrolling
                    let name = (attrs[2] as? String ?? "") + (attrs[3] as? String ?? "")
                    g.content[n] = Glance.Sample(name: name, value: row ? nil : e.node.value?.hashValue,
                                                 position: row ? Self.frame(attrs[4], attrs[5])?.origin : nil)
                }
            }
        }
        guard alive() else { return g }
        if let f = root.focused, let a = Self.attributes(f, [kAXRoleAttribute, kAXTitleAttribute, kAXDescriptionAttribute,
                                                           kAXPositionAttribute, kAXSizeAttribute, kAXSelectedTextRangeAttribute]) {
            g.focus = (a[0] as? String ?? "") + (a[1] as? String ?? "") + (a[2] as? String ?? "") + "\(Self.frame(a[3], a[4]) ?? .zero)"
            if !f.isSecure { g.value = (f.value ?? "").hashValue }
            g.range = Self.range(a[5]) ?? g.range
        }
        return g
    }

    /// A title counts only in the app in front: a terminal or a page behind changes its own at any time.
    static func hash(_ windows: [(pid: pid_t, title: String, frame: CGRect)], front: pid_t) -> Int {
        var h = Hasher()
        for w in windows {
            h.combine(w.pid)
            if w.pid == front { h.combine(w.title) }
            h.combine(w.frame.minX); h.combine(w.frame.minY); h.combine(w.frame.width); h.combine(w.frame.height)
        }
        return h.finalize()
    }

    /// The part of a text in sight. Java does not name it, but tells where a sign stands.
    private static func visible(_ text: AXNode, _ lines: StepLines, near caret: Int) -> NSRange? {
        if let r = text.attr(kAXVisibleCharacterRangeAttribute).flatMap(range), r.length > 0 { return r }
        guard lines.count > 1, let whole = text.frame, let box = text.bounds(at: min(caret, max(0, lines.length - 1))) else { return nil }
        let window = text.shown(whole), here = lines.number(at: min(caret, lines.length))
        guard window.height > box.height, window.height < whole.height else { return nil }
        // Lines stand further apart than a sign is high.
        let other = here > 1 ? 1 : min(lines.count, 40)
        let gap = text.bounds(at: min(lines.starts[other - 1], lines.length - 1)).map { ($0.minY - box.minY) / Double(other - here) } ?? 0
        return lines.inSight(top: window.minY, bottom: window.maxY, caretLine: here, at: box.minY, height: max(gap, box.height))
    }

    static func range(_ raw: AnyObject) -> NSRange? {
        var r = CFRange()
        guard CFGetTypeID(raw) == AXValueGetTypeID(), AXValueGetValue(raw as! AXValue, .cfRange, &r) else { return nil }
        return NSRange(location: r.location, length: r.length)
    }

    /// A transient change that reverts (e.g. a button highlight) cannot
    /// shorten the first-change wait. Keep two quiet intervals after a change.
    /// A clock or a playing slider never gets quiet: it cannot make the wait longer.
    struct Settlement {
        let before: Glance
        let first: Double
        private var last: Glance?
        private var same = 0
        private var moved = false

        init(_ before: Glance, first: Double) {
            self.before = before
            self.first = first
        }

        mutating func ready(_ now: Glance, elapsed: Double) -> Bool {
            let quiet = elapsed < first ? now == last : now.frame == last?.frame
            same = quiet ? same + 1 : 0
            last = now
            let changed = now.changed(from: before)
            moved = moved || changed
            if !moved { return elapsed >= first }
            return (same >= 2 && (changed || elapsed >= first)) || elapsed >= first + 2.5
        }
    }

    private var scrolling = false, jumped = false  // of the step that runs

    private func settle(from before: Glance, watch: [(node: AXNode, role: String)], first: Double) {
        let start = ProcessInfo.processInfo.systemUptime
        var wait = Settlement(before, first: first)
        while alive() {
            let next = DispatchTime.now() + 0.05
            let now = glance(watch)
            if wait.ready(now, elapsed: ProcessInfo.processInfo.systemUptime - start) { return }
            guard alive(), stop.wait(timeout: max(next, .now() + 0.01)) == .timedOut else { return }
        }
    }

    func run(_ q: CoreStep, areas: [CGRect], mapping: Mapping?, stop: DispatchSemaphore, alive: @escaping () -> Bool) -> CoreResult {
        let t0 = ProcessInfo.processInfo.systemUptime
        var mark = t0
        func phase() -> Int {
            let now = ProcessInfo.processInfo.systemUptime
            defer { mark = now }
            return Int((now - mark) * 1000)
        }
        self.stop = stop
        self.alive = alive
        defer { self.alive = { true } }
        executor.visibleAreas = areas
        var r = CoreResult(q.query_id, ok: true)
        r.phases_ms = [:]
        if let line = q.line, line.verb != "read" {
            scrolling = line.verb == "scroll"
            defer { scrolling = false }
            let watched = watch(line, q.state)
            let before = glance(watched)
            r.phases_ms?["before"] = phase()
            guard alive() else { return CoreResult(q.query_id, ok: false, error: "stopped") }
            executor.injected.begin()
            defer { executor.injected.end() }
            ticked = nil
            quick = false
            jumped = false
            do {
                r.unchecked = try act(line, state: q.state, mapping: mapping) ? nil : true
                r.phases_ms?["act"] = phase()
                if line.verb == "menu" || (line.keys?.count ?? 0) > 1 { nameCache = [:] }  // Show Sidebar is Hide Sidebar now
                let wait = ["open": quick ? 0.5 : 2.5, "window": 0.2, "text": 0.2, "type": 0.35][line.verb] ?? 0.7
                // A page turned with the wheel shows its elements late and in parts: the full time.
                let late = scrolling && !jumped && watched.contains { $0.node.page != nil }
                settle(from: before, watch: late ? [] : watched, first: wait)
                r.phases_ms?["settle"] = phase()
                if alive(), let ticked, Self.isTicked(ticked) { r.already = true }
            } catch Refused.already {
                r.already = true
            } catch Refused.ask(let what) {
                r.ok = false
                r.ask = what
                r.ms = Int((ProcessInfo.processInfo.systemUptime - t0) * 1000)
                return r  // nothing moved: the brain has the state
            } catch Refused.failed(let why) {
                r.ok = false
                r.error = why
            } catch {
                r.ok = false
                r.error = "\(error)"
            }
        }
        guard alive() else {
            r.ok = false
            r.error = "stopped"
            return r
        }
        mark = ProcessInfo.processInfo.systemUptime
        let (s, why) = look()
        r.phases_ms?["look"] = phase()
        r.state = s
        if s == nil { r.ok = false; r.error = r.error ?? why }
        // After the look: it says no to password managers and to a locked screen.
        if s != nil, q.line?.verb == "read" {
            do {
                guard let app = frontApp(), app.processIdentifier == states.last?.pid else { throw Refused.failed("another app came to the front") }
                let after = max(0, q.line?.from ?? 0)
                let all = try wholeText(app, after: after)
                guard !all.lines.isEmpty else { throw Refused.failed(after > 0 ? "the rest of it could not be read" : "there is no text to read here") }
                r.lines = all.lines
                r.more = all.more ? true : nil
            } catch Refused.failed(let why) { r.ok = false; r.error = why } catch { r.ok = false; r.error = "\(error)" }
            r.phases_ms?["read"] = phase()
        }
        r.ms = Int((ProcessInfo.processInfo.systemUptime - t0) * 1000)
        return r
    }

    /// What stands in the fields of the window, on a web page also of those out
    /// of sight. The address bar is not one of them.
    private func written(_ seen: Seen?, button: AXNode, root: AXNode) -> [String?] {
        guard let seen else { return [nil] }
        var fields = seen.nodes.values.filter { AXNode.textRoles.contains($0.role) }.map(\.node)
        if let f = root.focused, AXNode.textRoles.contains(f.role) { fields.append(f) }
        var out: [String?] = fields.filter { !$0.isInToolbar }.map(\.value)
        if let page = button.page {
            if case .value(let all) = SecureFieldMask.searchTextFields(page.element), all.count < SecureFieldMask.searchLimit {
                out += all.map { AXNode($0).value }
            } else { out.append(nil) }
        } else if seen.nodes.count >= 165 { out.append(nil) }  // the list was cut: a field may be missing
        return out
    }

    /// The whole page was searched, as it is loaded now.
    private struct Nowhere: Error {}

    /// A list that loads more when its end comes in sight: from end to end, until
    /// the words are there or nothing more comes.
    private func loadMore(to words: String, from: AXNode, around: [AXNode], in window: CGRect, pid: pid_t, go: () throws -> Void) throws -> Bool {
        guard let list = scroller(around: from, in: window) else { return false }
        // Some draw only what shows (a calendar of many months): scrolled like a
        // hand does it, until the words come or it stands still. The number may
        // be of something beside the list, so the others in sight are tried too.
        // Kept as places: scrolling can put new elements there.
        var lists: [CGRect] = []
        let until = Date().addingTimeInterval(2)
        for n in [from] + around where lists.count < 4 && Date() < until {
            guard var l = scroller(around: n, in: window) else { continue }
            // The last month may show by a finger's width: the list is around it.
            for _ in 0..<4 where (l.frame?.intersection(window).height ?? 0) < 100 { if let up = l.parent, up.role != "AXWindow" { l = up } }
            if let r = l.frame?.intersection(window), !r.isNull, !lists.contains(r) { lists.append(r) }
        }
        func last() -> AXNode {
            var n = list
            for _ in 0..<40 { guard let k = n.children.last else { break }; n = k }
            return n
        }
        let end = Date().addingTimeInterval(15)
        var was = last()
        while Date() < end {
            try go()
            guard was.perform("AXScrollToVisible") else { break }
            let wait = Date().addingTimeInterval(1.5)  // it asks its server first
            var now = was
            while Date() < wait, CFEqual(now.element, was.element) { try pause(0.05); now = last() }
            guard !CFEqual(now.element, was.element) else { break }
            if !from.holding(words, until: Date().addingTimeInterval(1)).found.isEmpty {
                do { return try jump(to: words, from: from, in: window, down: true, pid: pid) } catch is Nowhere {}
            }
            was = now
        }
        for l in lists { if try turn(l, to: words, in: window, pid: pid, until: end, go: go) { return true } }
        return false
    }

    /// The wheel over one list, page after page, until the words show.
    private func turn(_ shown: CGRect, to words: String, in window: CGRect, pid: pid_t, until end: Date, go: () throws -> Void) throws -> Bool {
        guard shown.height > 60 else { return false }
        let p = CGPoint(x: shown.midX, y: shown.midY), root = AXNode.application(pid: pid)
        // Months and rows look alike at five points: the words of the whole part.
        func sight() -> [String] {
            var out: [String] = [], queue = [scroller(around: root.element(at: p), in: window)].compactMap { $0 }, left = 150
            while !queue.isEmpty, left > 0 {
                let n = queue.removeFirst(); left -= 1
                let kids = n.children
                if kids.isEmpty { out.append("\(n.words) \(Int(n.frame?.minY ?? 0))") } else { queue += kids.count > 24 ? Array(kids.prefix(12) + kids.suffix(12)) : kids }
            }
            return out
        }
        var before = sight(), still = 0
        while Date() < end, still < 2 {
            for part in StepScroll.page(shown.height) {
                try go()
                guard executor.windowInTheWay(at: p, pid: pid) == nil else { return false }
                var turn = OSEvent(.scroll, x: p.x, y: p.y, dx: 0, dy: -part)
                turn.points = true
                do { try executor.postAll([turn, OSEvent(.sleep, ms: 10)], to: .system) } catch { return false }
            }
            try pause(0.12)
            // The parts from before may be gone: from what stands there now.
            if let here = root.element(at: p), !here.holding(words, until: Date().addingTimeInterval(1)).found.isEmpty {
                do { if try jump(to: words, from: here, in: window, down: true, pid: pid) { return true } } catch is Nowhere {}
                // Drawn anew under way: in sight is enough.
                try pause(0.1)
                if let now = root.element(at: p), now.holding(words, until: Date().addingTimeInterval(1)).found
                    .contains(where: { n in n.frame.map { n.shown($0).intersection(shown) }.map { !$0.isNull && $0.height > 4 } ?? false }) { return true }
            }
            let now = sight()
            if now == before { still += 1; if still < 2 { try pause(0.5) } } else { still = 0 }  // it may still load
            before = now
        }
        return false
    }

    /// Straight to the words, when the app knows where they are.
    private func jump(to words: String, from: AXNode, in window: CGRect, down: Bool, pid: pid_t) throws -> Bool {
        var (all, whole) = from.holding(words, until: Date().addingTimeInterval(1))
        // A row has the words of its cells, joined by us: the row with all of them.
        let parts = words.components(separatedBy: " · ").map(StepNames.plain).filter { !$0.isEmpty }
        if parts.count > 1, all.isEmpty {
            for part in Set(parts).sorted(by: { $0.count > $1.count }).prefix(4) where all.isEmpty && alive() {
                all = from.holding(part, until: Date().addingTimeInterval(1)).found.filter { n in
                    guard let row = n.row else { return false }
                    let own = " \(StepNames.plain(self.words(in: row, limit: 60))) "
                    return parts.allSatisfy { own.contains(" \($0) ") }
                }
            }
        }
        if all.isEmpty, whole { throw Nowhere() }
        // A document is one element: its line is brought into sight.
        if let text = all.first(where: { $0.role == "AXTextArea" }), !text.isSecure, let value = text.value {
            let lines = StepLines(value), whole = value as NSString
            let here = Self.visible(text, lines, near: 0) ?? NSRange(location: 0, length: 0)
            let after = NSRange(location: min(here.upperBound, whole.length), length: max(0, whole.length - here.upperBound))
            let before = NSRange(location: 0, length: min(here.location, whole.length))
            for part in down ? [after, before] : [before, after] {
                let r = whole.range(of: words, options: down ? .caseInsensitive : [.caseInsensitive, .backwards], range: part)
                guard r.location != NSNotFound, let line = lines.starts.lastIndex(where: { $0 <= r.location }) else { continue }
                try bring(lines, line: line + 1, in: text, pid: pid)
                return true
            }
        }
        // What is cut off lies flat at the edge.
        let view = from.shown(window)
        func out(_ below: Bool) -> [AXNode] {
            let there = all.filter { n in
                guard let r = n.frame, !["AXWebArea", "AXScrollArea"].contains(n.role) else { return false }
                if Edges.isFlat(r), let box = Self.box(around: n) { return below == (abs(r.midY - box.maxY) < abs(r.midY - box.minY)) }
                return below ? r.midY >= view.maxY - 3 : r.midY <= view.minY + 3
            }
            return below ? there : there.reversed()
        }
        // That way first; the model may not know which way it is.
        let near = out(down) + out(!down)
        // The words alone, like a heading, before a sentence they are in.
        let same = near.first { n in [n.title, n.label, n.value ?? ""].contains { StepNames.plain($0) == StepNames.plain(words) } }
        guard let to = same ?? near.first, to.actions.contains("AXScrollToVisible"), alive() else { return false }
        let was = to.frame
        guard to.perform("AXScrollToVisible") else { return false }
        for _ in 0..<12 {
            try pause(0.05)
            if to.frame != was { jumped = true; return true }
        }
        return false
    }

    /// What it is in that can be seen: the panel at whose edge it lies flat.
    private static func box(around node: AXNode) -> CGRect? {
        var at = node.parent
        for _ in 0..<30 {
            guard let n = at, let f = n.frame else { return nil }
            if !Edges.isFlat(f) { return f }
            at = n.parent
        }
        return nil
    }

    /// The part that scrolls. What holds something longer than itself is that
    /// part; else it is the page.
    private func scroller(around node: AXNode?, in window: CGRect, sideways: Bool = false) -> AXNode? {
        func size(_ r: CGRect) -> CGFloat { sideways ? r.width : r.height }
        var at = node, inner: CGFloat = 0
        for _ in 0..<40 {
            guard let n = at, n.role != "AXWindow", let r = n.frame else { break }
            // Chrome cuts what sticks out: the children out of sight end at the edge.
            func out(_ k: AXNode?) -> Bool { k?.frame.map { size($0) <= 1 || !$0.intersects(r.insetBy(dx: 1, dy: 1)) } ?? false }
            if n.role == "AXScrollArea" || n.role == "AXWebArea" || size(r) + 1 < inner || out(n.children.first) || out(n.children.last),
               size(r.intersection(window)) > 1 { return n }
            inner = max(inner, size(r))
            at = n.parent
        }
        return nil
    }

    /// How much of it is in sight; of the window when nothing scrolls.
    private func panel(from node: AXNode?, in window: CGRect, sideways: Bool) -> CGFloat {
        let shown = scroller(around: node, in: window, sideways: sideways)?.frame?.intersection(window) ?? window
        return sideways ? shown.width : shown.height
    }

    private func pause(_ seconds: Double) throws {
        guard alive(), stop.wait(timeout: .now() + seconds) == .timedOut, alive() else { throw Refused.failed("stopped") }
    }

    /// Does the line. True: what it did was read back, or its effect will show in the next state.
    private func act(_ l: CoreLine, state: String?, mapping: Mapping?) throws -> Bool {
        let seen = states.last { $0.id == state }
        guard let app = frontApp() else { throw Refused.failed("no app in front") }
        let pid = app.processIdentifier, name = app.localizedName ?? "this app"
        let root = AXNode.application(pid: pid)
        AXUIElementSetMessagingTimeout(root.element, 1.5)
        if !["open", "window", "sound"].contains(l.verb) {
            guard state == nil || seen != nil else { throw Refused.failed("the screen it was written for is too old") }
            guard seen == nil || seen!.pid == pid else { throw Refused.failed("another app came to the front") }
            // The executor holds keys to the app it opened last. This line was
            // written, judged and maybe approved for the app in front.
            if let held = executor.openedApp, held.pid != pid { executor.forgetOpenedApp() }
            if Self.isVault(app, title: root.node(kAXFocusedWindowAttribute)?.title ?? "") { throw Refused.failed("this app holds passwords; the user must do it") }
        }
        // Read before a menu opens and takes the focus.
        let erases = ["delete", "forwarddelete"].contains(l.keys?.last.flatMap(Keys.normalize) ?? "")
        // What keys do depends on where the cursor is: a yes is for that place.
        let spot = l.verb != "keys" ? nil : root.focused.map { f in
            (node: f, at: f.isSecure ? nil : f.attr(kAXSelectedTextRangeAttribute).flatMap(Self.range))
        }
        let aim = l.verb == "menu" || (l.verb == "keys" && ((l.keys?.count ?? 0) > 1 || erases)) ? target(root) : ""
        // A yes is good once, for this question on this window and dialog.
        // The model marks far too much as risky (New Folder, Save, Escape). Its
        // mark only counts where the action does not say itself what it does.
        func ask(_ what: String, risk: Bool, context: String, clear: Bool = false) throws {
            guard risk || (l.risky == true && !clear) else { return }
            let what = what + aim
            let w = root.node(kAXFocusedWindowAttribute)
            let now = Asked(what: what, pid: pid, window: w?.element,
                            context: (w?.attr(kAXDocumentAttribute) as? String ?? "") + "\n" + Self.folders(in: w?.title ?? "") + "\n" + context, focus: spot?.node.element, at: spot?.at)
            let yes = l.approved == what && asked == now
            asked = yes ? nil : now
            if !yes { throw Refused.ask(what) }
        }
        func gate(_ what: String, risk: Bool) throws { try ask(what, risk: risk, context: "") }
        func named(_ what: String, risk: Bool, clear: Bool) throws { try ask(what, risk: risk, context: "", clear: clear) }
        func go() throws { if !alive() { throw Refused.failed("stopped") } }

        switch l.verb {
        case "press":
            if l.n == nil { return try pressPoint(l, root: root, pid: pid, app: name, mapping: mapping, gate: { try ask($0, risk: $1, context: $2) }, go: go) }
            let (node, role, own, inDialog, r) = try same(l.n, seen)
            let around = inDialog ? Self.dialogText(node) : ""
            let content = AXNode.textRoles.contains(role) || role == "AXGroup" || (Self.rows.contains(role) || r.subrole == "AXTabButton") && !inDialog
            let item = role == "AXMenuItem"
            // A web page's own words: a title with "delete" in it deletes nothing.
            let title = !inDialog && (["AXStaticText", "AXHeading"].contains(role) || role == "AXLink" && StepRisk.words(in: own).count > 4)
            let loses = inDialog && Self.loses(own, around)
            let opens = !inDialog && !item && StepRisk.word(in: own) == "reply" && StepRisk.onlyOpens(own, written: written(seen, button: node, root: root))
            let risk = !content && !title && !opens && (loses || StepRisk.word(in: own, dialog: inDialog) != nil || (item && StepRisk.inMenu([own]))
                || (inDialog && !Self.isWayOut(own, around) && StepRisk.word(in: around, dialog: true) != nil)
                || (inDialog && own.isEmpty && AXNode.pressRoles.contains(role)))
            // "Delete" stands in every row: the question says in which.
            let whose = (risk || l.risky == true) && !inDialog && !Self.rows.contains(role)
                ? node.row.map { StepNames.whose(words(in: $0).components(separatedBy: " · "), besides: own) } ?? "" : ""
            try ask("Press \"\(own.isEmpty ? "a button without a name" : own)\"\(whose)\(around.isEmpty ? "" : " (\(around.prefix(90)))") in \(name)", risk: risk, context: around,
                    clear: Self.isWayOut(own, around) || (item && StepRisk.harmless([own])) || ["done", "save", "hide", "show", "undo"].contains(StepNames.plain(own)))
            try go()
            if role == "AXGroup" { reveal(node) }
            // With cmd or shift only a real click adds to what is selected.
            if let held = l.keys, !held.isEmpty { try click(node, root, pid, held: held); return true }
            if r.role.isEmpty == false, AXNode.textRoles.contains(r.role) {
                if !node.set(kAXFocusedAttribute, kCFBooleanTrue) || root.focused.map({ $0.isRelated(to: node) }) != true { try click(node, root, pid) }
                return true
            }
            // A list in an Open or Save window: it can be chosen where a click is not possible.
            if l.times == nil, Self.rows.contains(role) || item == false && role == "AXStaticText" && inDialog {
                // "Selected" is only proof when it was not so before: Java apps say it of every row.
                let before = node.row?.attr(kAXSelectedAttribute) as? Bool ?? false
                do { try click(node, root, pid); return true } catch let e as Refused {
                    guard case .failed = e, !before, let row = node.row, row.set(kAXSelectedAttribute, kCFBooleanTrue) else { throw e }
                    // A folder that opens its contents beside it says so a moment later.
                    // Its column can be drawn anew for that, and the old row is no more.
                    for _ in 0..<12 {
                        if row.attr(kAXSelectedAttribute) as? Bool == true || row.role.isEmpty { return true }
                        try pause(0.04)
                    }
                    throw e
                }
            }
            // Icons in a list have a press too, but only a real double click opens them.
            if l.times == 2, !AXNode.pressRoles.contains(role), !item { try click(node, root, pid, times: 2); return true }
            // A hand is over what it presses, and pages open menus for that alone.
            if ["AXButton", "AXLink", "AXStaticText", "AXGroup"].contains(role), !inDialog, node.isInPage, let p = try? free(node, root, pid) {
                try go()
                try? executor.postAll([OSEvent(.mouseMove, x: p.x, y: p.y)], to: .system)
                try pause(0.03)
            }
            if node.actions.contains(kAXPressAction), node.press() {
                if item { try finish(node, root) }
                // Twice on a button is two presses ("+" for one more). Never twice for what was asked about.
                if l.times == 2, role == "AXButton", !risk, l.risky != true, l.approved == nil, !inDialog {
                    Thread.sleep(forTimeInterval: 0.15)
                    if alive() { _ = node.press() }
                }
                return true
            }
            try click(node, root, pid, times: 1)
            return true

        case "drag":
            if l.way != nil { return try dragPoints(l, root: root, pid: pid, app: name, mapping: mapping, gate: { try ask($0, risk: $1, context: $2) }, go: go) }
            let (a, _, what, _, _) = try same(l.n, seen), (b, _, place, inDialog, _) = try same(l.to, seen)
            guard !CFEqual(a.element, b.element) else { throw Refused.failed("it is dragged onto itself") }
            guard !a.isSecure, !b.isSecure else { throw Refused.failed("that is a password field") }
            // An empty part of a row is the list itself, for the hand and for what is dropped: its name or icon counts.
            // Looked for before the question: nobody says yes to what can not be reached.
            let from = try free(a.handle ?? a, root, pid), to = try free(b.handle ?? b, root, pid)
            let all = taken(a)  // with a selected row go all the others that are selected
            // The question says a row's name, not its date and size as well.
            let short = { (name: String) in name.components(separatedBy: " · ")[0] }
            let load = all.count > 1 ? "\(all.count) things (\(all.prefix(5).map { "\"\($0.prefix(40))\"" }.joined(separator: ", "))\(all.count > 5 ? " …" : ""))"
                : "\"\(what.isEmpty ? "something without a name" : short(what))\""
            try ask("Drag \(load) to \"\(place.isEmpty ? "a place without a name" : short(place))\" in \(name)",
                    risk: StepRisk.onto(place) || inDialog && place.isEmpty, context: (all.isEmpty ? [what] : all).joined(separator: "\n") + "\n" + place)
            try go()
            try drag(StepNames.way(from: from, to: to), from: from)
            return true

        case "menu":
            let path = StepNames.path(l.target ?? "")
            guard !path.isEmpty else { throw Refused.failed("menu needs a path like File > Save") }
            return try menu(path, root: root, app: name, gate: named, go: go)

        case "scroll":
            guard let w = root.node(kAXFocusedWindowAttribute), let f = w.frame, f.width > 0 else { throw Refused.failed("no window to scroll") }
            // Where the pointer is, when that scrolls: a page beside a list. Not on a tab or a toolbar.
            let at = CGEvent(source: nil)?.location ?? .zero
            let sideways = l.target == "left" || l.target == "right"
            let sign = l.target == "up" || l.target == "left" ? 1 : -1, slow = l.times ?? 0
            let middle = CGPoint(x: f.midX, y: f.midY)
            var p = f.contains(at) && executor.ownWindowOnTop(at: at, pid: pid) && root.element(at: at)?.isInScroller == true ? at : middle
            // The pointer may rest on a list that is at its end, while they mean
            // the page beside it. Its scroll bar tells before anything moves.
            if p != middle, executor.ownWindowOnTop(at: middle, pid: pid), let under = root.elementOrDeepest(at: p), under.scrolls(up: sign > 0, sideways: sideways) == false { p = middle }
            if let n = l.n {  // the list that holds this one
                // Scrolled out of sight, it still tells which list or page is meant.
                var at: AXNode? = try element(l.n, seen).0, there: CGPoint?
                for i in 0..<40 where there == nil {
                    guard let x = at, x.role != "AXWindow" else { break }
                    if i == 0 || x.role == "AXScrollArea" || x.role == "AXWebArea", let r = x.frame.map({ x.shown($0).intersection(f) }), r.height > 1, r.width > 1 {
                        there = CGPoint(x: r.midX, y: r.midY)
                    }
                    at = x.parent
                }
                guard let there else { throw Refused.failed("#\(n) is not in sight") }
                p = there
            }
            if let other = executor.windowInTheWay(at: p, pid: pid) { throw Refused.failed("not scrolled: \(other) is at that point") }
            if let words = l.text, !words.isEmpty, slow == 0, !sideways {
                let from = l.n == nil ? root.element(at: p) : try element(l.n, seen).0
                try go()
                do { if let from, try jump(to: words, from: from, in: f, down: sign < 0, pid: pid) { return true } } catch is Nowhere {
                    if sign < 0, let from, try loadMore(to: words, from: from, around: seen.map { s in s.nodes.keys.sorted().compactMap { s.nodes[$0]?.node }.filter(\.isInPage) } ?? [], in: f, pid: pid, go: go) { return true }
                    throw Refused.failed("\"\(words)\" is nowhere on this page, above or below\(sign < 0 ? ", also not after its end was loaded" : " as it is loaded now"); it may have another name")
                }
                try go()
            }
            // Points, not lines of the wheel: a line is 40 points in one app and 10 in
            // the next, and a "page" then passed over what was never in sight.
            let room = slow > 0 ? 0 : panel(from: l.n == nil ? root.element(at: p) : try element(l.n, seen).0, in: f, sideways: sideways)
            let parts = slow > 0 ? Array(repeating: 10, count: min(slow, 20) * 20) : StepScroll.page(room)
            // A page at its end stays where it is, and nothing else says so. What
            // moves along with the screen (a fixed bar) can look the same: the brain
            // compares the screens then and goes on.
            func marks() -> [(AXNode, CGPoint)] {
                [-0.25, 0, 0.25].compactMap { part in
                    let q = CGPoint(x: p.x, y: p.y + f.height * part)
                    guard f.contains(q), let n = root.element(at: q), !["AXWebArea", "AXScrollArea", "AXWindow"].contains(n.role) else { return nil }  // between two paragraphs
                    return n.frame.map { (n, $0.origin) }
                }
            }
            var was = slow > 0 ? marks() : [], still = 0
            for (i, part) in parts.enumerated() {
                try go()
                if slow > 0, i > 0, i % 20 == 0 {
                    if !was.isEmpty { still = was.allSatisfy { $0.0.frame?.origin == $0.1 } ? still + 1 : 0 }
                    if still >= 2 { return true }
                    was = marks()
                }
                let by = sign * part
                var turn = OSEvent(.scroll, x: p.x, y: p.y, dx: sideways ? by : 0, dy: sideways ? 0 : by)
                turn.points = true
                do { try executor.postAll([turn, OSEvent(.sleep, ms: slow > 0 ? 50 : 15)], to: .system) } catch { throw Refused.failed("the scroll did not go out") }
            }
            return true

        case "keys":
            let keys = (l.keys ?? []).map { k -> String in
                let n = Keys.normalize(k) ?? k
                return Keys.isModifier(n) && n.hasPrefix("right") ? String(n.dropFirst(5)) : n
            }
            guard !keys.isEmpty, keys.allSatisfy({ Keys.codes[$0] != nil }) else { throw Refused.failed("unknown key in \(l.keys ?? [])") }
            let ordered = keys.filter { Keys.isModifier($0) } + keys.filter { !Keys.isModifier($0) }
            // One key at a time: the risk check reads one.
            guard let main = ordered.last, keys.filter({ !Keys.isModifier($0) }).count == 1 else { throw Refused.failed("one key per line, with its modifiers") }
            if Set(ordered).isDisjoint(with: ["cmd", "control"]), main.count == 1 || ["space", "delete", "forwarddelete"].contains(main),
               let f = root.typing, f.isSecure { throw Refused.failed("a password field has focus; the user must type it") }
            // Finder: it always runs. Asking the user for a quit that can not be is worse than saying so.
            if ordered == ["cmd", "q"], let bar = root.node(kAXMenuBarAttribute), bar.children.count > 2, menuShortcut(ordered, root, pid) == nil {
                throw Refused.failed("\(name) has no Quit; close or minimize its windows")
            }
            // The menu's "Safe Delete" is for a file, but with the cursor in a
            // text the same keys delete text. Tell the model first; when it
            // sends them again, the question says what they do.
            if erases, l.approved == nil, let other = deletesText(ordered, root, pid) {
                let place = "\(pid) \(root.node(kAXFocusedWindowAttribute)?.title ?? "") \(ordered)"
                if toldText != place {
                    toldText = place
                    throw Refused.failed("the cursor is in a text, so these keys delete text there, not \"\(other)\". For that, select the item first or use the menu. Send it again only if the text is meant")
                }
            }
            let what = keyRisk(ordered, root: root, pid: pid, app: name)
            let times = max(1, min(l.times ?? 1, 30))
            try named(what.text + (times > 1 ? ", \(times) times" : ""), risk: what.risk, clear: what.clear)
            for _ in 0..<times {
                try go()
                let out = executor.execute(.press(keys: ordered), mapping: nil, confirmed: false, stillAimed: alive)
                guard out.ok else {
                    throw Refused.failed(out.error == "secure_field" ? "a password field has focus; the user must type it" : out.error ?? "the keys did not go out")
                }
            }
            return true

        case "type":
            guard let text = l.text, !text.isEmpty else { throw Refused.failed("nothing to type") }
            if let n = l.n {
                let (node, _, _, _) = try element(n, seen)
                guard !node.isSecure else { throw Refused.failed("that is a password field; the user must type it") }
                // Clicking anything else would press it.
                // The day of a date is a number box: a click only puts the focus there.
                if node.role == "AXSlider" {
                    try go()
                    try slide(node, to: text, root, pid)
                    return true
                }
                let number = node.role == "AXIncrementor"
                guard node.isText || number else { throw Refused.failed("#\(n) is not a text box; press it first if that is meant") }
                try go()
                let was = root.focused
                if was?.isRelated(to: node) != true { node.set(kAXFocusedAttribute, kCFBooleanTrue) }
                try pause(0.05)
                if root.typing.map({ $0.isRelated(to: node) }) != true { try click(node, root, pid) }
                // The click may open another box (a search field); the box from before is the wrong one.
                func arrived() -> Bool {
                    guard let f = root.typing else { return false }
                    return f.isRelated(to: node) || was.map { !CFEqual($0.element, f.element) } ?? true
                }
                for _ in 0..<12 where !arrived() { try pause(0.05) }
                guard arrived() else { throw Refused.failed("#\(n) did not take the focus, so nothing was typed") }
                // One line is filled in anew. The caret of a click stands somewhere in the
                // old words, and an address became two.
                // The search box of some pages is a box of many lines.
                if !number, let f = root.typing, f.role != "AXTextArea" || f.isInPage && Read(f).map(Self.searches) == true && f.value?.contains("\n") == false, !f.isSecure, let old = f.value, !old.isEmpty {
                    let field = Executor.AXTextField(f), all = NSRange(location: 0, length: old.utf16.count)
                    if !field.setRange(all) || { Thread.sleep(forTimeInterval: 0.03); return field.readRange() != all }() {
                        try go()
                        _ = executor.execute(.press(keys: ["cmd", "a"]), mapping: nil, stillAimed: alive)
                        try pause(0.05)
                    }
                }
            }
            return try type(text, root: root, pid: pid, risky: l, app: name, gate: gate, go: go)

        case "text":
            let sure = try editText(l, seen: seen, root: root, gate: gate, go: go)
            if let f = root.focused, let v = f.value { try bring(StepLines(v), line: l.from ?? 1, in: f, pid: pid) }
            return sure

        case "window":
            return try place(l, front: app, go: go)

        case "sound":
            guard let was = executor.sound() else { throw Refused.failed("this speaker has no volume the Mac can change") }
            guard let next = was.after(l.target ?? "") else { throw Refused.failed("sound takes 0 to 100, on or off") }
            if next == was { throw Refused.already }
            try go()
            guard executor.setSound(next) else { throw Refused.failed("this speaker has no volume the Mac can change") }
            return true

        case "open":
            guard let what = l.target, !what.isEmpty else { throw Refused.failed("open what?") }
            try gate("Open \(what)", risk: false)
            try go()
            let was = app.processIdentifier
            let out = executor.execute(.open(target: what), mapping: nil)
            if out.ok {
                var app: String?
                if let url = try? OpenTarget.linkURL(what) {
                    app = (OpenTarget.claudeAppURL(url) != nil ? executor.claudeApp() : nil)?.path ?? executor.defaultHandler(url)?.path
                }
                else if case .app(let p)? = executor.resolveOpen(what) { app = p }
                if let app {
                    let cold = executor.runningPID(app) == nil
                    for _ in 0..<60 where executor.runningPID(app) == nil { try pause(0.1) }
                    if cold, let id = executor.runningPID(app) {
                        for _ in 0..<80 where !isShown(id) { try pause(0.1) }
                    }
                }
                if let app, let id = executor.runningPID(app), !front(id) { throw Refused.failed("\(what) opened, but it did not come to the front") }
                quick = app.flatMap { executor.runningPID($0) } == was && (try? OpenTarget.linkURL(what)) == nil
                return true
            }
            // macOS can keep an app behind; Accessibility can bring it forward.
            if out.error?.hasPrefix("open_not_frontmost") == true, case .app(let p)? = executor.resolveOpen(what), let id = executor.runningPID(p), front(id) { return true }
            // No app and no folder has the name: a file or page whose window is open.
            if out.error?.hasPrefix("open_not_found") == true, let (pid, window) = titled(what) {
                try go()
                if window.attr(kAXMinimizedAttribute) as? Bool == true { window.set(kAXMinimizedAttribute, kCFBooleanFalse) }
                window.perform(kAXRaiseAction)
                guard front(pid) else { throw Refused.failed("\(what) is open, but it did not come to the front") }
                window.perform(kAXRaiseAction)
                return true
            }
            throw Refused.failed(out.error ?? "could not open it")

        default: throw Refused.failed("unknown tool \(l.verb)")
        }
    }

    private static let path = #"(?<![^\s\[(])~?/(?:[^/\[\]|–—]+/)+"#

    /// What the question leaves out of a title; a yes is still only for these.
    static func folders(in title: String) -> String {
        var out = "", at = title.startIndex
        while let r = title.range(of: path, options: .regularExpression, range: at..<title.endIndex) { out += title[r] + " "; at = r.upperBound }
        return out
    }

    /// What a menu item or shortcut would act on, for the question: the selected
    /// things, else the window. A yes is good only while this stays the same.
    private func target(_ root: AXNode) -> String {
        var names: [String] = [], more = 0
        if let f = root.focused, !f.isText,
           let on = [kAXSelectedRowsAttribute, kAXSelectedChildrenAttribute].lazy.compactMap({ f.attr($0) as? [AXUIElement] }).first(where: { !$0.isEmpty }) {
            names = on.prefix(3).map { String(words(in: AXNode($0)).components(separatedBy: " · ")[0].prefix(80)) }.filter { !$0.isEmpty }
            more = names.isEmpty ? 0 : on.count - names.count
        }
        if names.isEmpty, let w = root.node(kAXFocusedWindowAttribute) {
            // Some titles animate a sign or count: "(3) Chat", "build 12s".
            // Of a path only the last name: IntelliJ has whole paths in its titles.
            let title = w.title.replacingOccurrences(of: Self.path, with: "", options: .regularExpression).split { !$0.isLetter && !$0.isNumber && !"._-".contains($0) }.filter { !$0.contains(where: \.isNumber) || $0.contains(where: \.isLetter) }
                .joined(separator: " ").replacingOccurrences(of: #"\b\d+(s|m|h|ms|min)\b"#, with: "", options: .regularExpression)
            if !title.isEmpty { names = [String(title.prefix(80))] }
        }
        return names.isEmpty ? "" : ": " + names.joined(separator: ", ") + (more > 0 ? " and \(more) more" : "")
    }

    /// The button that leaves a dialog without doing anything.
    /// "No" to "Save changes?" loses them.
    private static func loses(_ name: String, _ around: String) -> Bool {
        StepNames.plain(name) == "no" && !Set(StepRisk.words(in: around)).isDisjoint(with: ["save", "saved", "saving", "lost", "unsaved"])
    }

    private static func isWayOut(_ name: String, _ around: String) -> Bool {
        let own = StepNames.plain(name)
        return (own == "no" && !loses(name, around)) || ["cancel", "not now", "back", "keep", "keep editing"].contains(own)
    }

    private func element(_ n: Int?, _ seen: Seen?) throws -> (AXNode, String, String, Bool) {
        guard let n, let seen, let e = seen.nodes[n] else { throw Refused.failed("there is no #\(n ?? 0) in that state") }
        // Pages swap an element for another one: what has no role any more is no password field.
        if e.node.role.isEmpty { throw Refused.failed("#\(n) is not there any more; see the new STATE") }
        return (e.node, e.role, e.name, e.inDialog)
    }

    /// In front, with a window of it on the desktop being shown. An app can
    /// be active while the screen still shows another desktop (full screen).
    private func isShown(_ pid: pid_t) -> Bool {
        guard frontApp()?.processIdentifier == pid else { return false }
        return screenWindows().contains { $0.pid == pid } || AXNode.application(pid: pid).windows.isEmpty
    }

    @discardableResult
    private func front(_ pid: pid_t) -> Bool {
        guard alive() else { return false }
        if isShown(pid) { return true }
        func wait(_ s: Double) -> Bool {
            let end = Date().addingTimeInterval(s)
            while alive(), Date() < end {
                if isShown(pid) { return true }
                Thread.sleep(forTimeInterval: 0.05)
            }
            return false
        }
        AXNode.application(pid: pid).set("AXFrontmost", kCFBooleanTrue)
        if wait(0.5) { return true }
        // Its Dock icon: what a person would click. It also changes desktops.
        guard let app = NSRunningApplication(processIdentifier: pid), let dock = Apps.find("com.apple.dock"), let url = app.bundleURL?.standardizedFileURL
        else { return false }
        let item = AXNode.application(pid: dock.processIdentifier).children.flatMap(\.children).first {
            ($0.attr(kAXURLAttribute) as? URL)?.standardizedFileURL == url
        }
        guard alive() else { return false }
        item?.perform(kAXPressAction)
        return wait(2.0)
    }

    /// The names of all that is selected, when `node` is one of them.
    private func taken(_ node: AXNode) -> [String] {
        var at: AXNode? = node
        for _ in 0..<8 {
            guard let n = at else { return [] }
            for key in [kAXSelectedRowsAttribute, kAXSelectedChildrenAttribute] {
                guard let on = (n.attr(key) as? [AXUIElement])?.map(AXNode.init), !on.isEmpty else { continue }
                guard on.contains(where: { CFEqual($0.element, node.element) || $0.isRelated(to: node) }) else { return [] }
                return on.map { words(in: $0).components(separatedBy: " · ")[0] }
            }
            at = n.parent
        }
        return []
    }

    /// A slider goes to a number, or to a part of its way ("70%").
    private func slide(_ node: AXNode, to text: String, _ root: AXNode, _ pid: pid_t) throws {
        func at(_ key: String) -> Double? { (node.attr(key) as? NSNumber)?.doubleValue }
        guard let was = at(kAXValueAttribute) else { throw Refused.failed("this slider does not say where it is; use the arrow keys") }
        guard let want = StepNames.place(text, min: at(kAXMinValueAttribute), max: at(kAXMaxValueAttribute)) else { throw Refused.failed("a slider takes a number") }
        func near(_ v: Double) -> Bool { abs(v - want) < Swift.max(1e-6, abs(want) * 1e-3) }
        if near(was) { throw Refused.already }
        if node.isSettable(kAXValueAttribute), node.set(kAXValueAttribute, NSNumber(value: want)) {
            for _ in 0..<5 {
                try pause(0.04)
                if let v = at(kAXValueAttribute), near(v) { return }
            }
        }
        // As a hand does it: there on its way, when that is far; then step by
        // step, as with its arrow keys, to the nearest place it has.
        var v = at(kAXValueAttribute) ?? was
        if let low = at(kAXMinValueAttribute), let high = at(kAXMaxValueAttribute), high > low, abs(v - want) > (high - low) / 20,
           let f = node.frame, f.width > f.height, node.shown(f).width > f.width - 2 {
            let p = CGPoint(x: Swift.min(Swift.max(f.minX + f.width * (want - low) / (high - low), f.minX + 4), f.maxX - 4), y: f.midY)
            if (try? click(p, pid, onTop: { self.executor.onTop(node, at: $0, of: root) })) != nil {
                for _ in 0..<12 { try pause(0.025); if let now = at(kAXValueAttribute), now != v { v = now; break } }
            }
        }
        // Past the goal once can be the click, seen late; twice, it is between two places.
        var passes = 0
        let end = Date().addingTimeInterval(8)
        while !near(v), Date() < end {
            guard node.perform(v < want ? kAXIncrementAction : kAXDecrementAction) else { throw Refused.failed("the slider did not take that; press it and use the arrow keys") }
            var now = v
            for _ in 0..<12 where now == v { try pause(0.025); now = at(kAXValueAttribute) ?? v }
            if now == v { break }
            let passed = (now < want) != (v < want)
            if passed { passes += 1 }
            if passes > 1, abs(now - want) > abs(v - want) { _ = node.perform(now < want ? kAXIncrementAction : kAXDecrementAction); try pause(0.1); return }
            v = now
            if passes > 1 { return }
        }
        // Some take only their arrow keys: one tells how far a step goes.
        func key(_ up: Bool, _ times: Int) throws {
            for _ in 0..<times {
                guard alive() else { throw Refused.failed("stopped") }
                _ = executor.execute(.press(keys: [up ? "right" : "left"]), mapping: nil, stillAimed: alive)
            }
            try pause(0.12)
        }
        if !near(v), node.set(kAXFocusedAttribute, kCFBooleanTrue) || root.focused.map({ $0.isRelated(to: node) }) == true {
            try pause(0.05)
            guard root.focused.map({ $0.isRelated(to: node) }) == true else { throw Refused.failed("the slider did not take the focus") }
            var right = want > v
            try key(right, 1)
            var now = at(kAXValueAttribute) ?? v
            // At its end that key does nothing where the slider runs the other way.
            if now == v { right.toggle(); try key(right, 1); now = at(kAXValueAttribute) ?? v }
            let step = abs(now - v)
            if step > 0 {
                let raises = (now > v) == right  // the right key makes it more
                let left = Swift.min((abs(want - now) / step).rounded(), 120)
                if left >= 1 { try key((want > now) == raises, Int(left)) }
                let end = at(kAXValueAttribute) ?? now
                if abs(end - want) < step * 1.01 { return }
                throw Refused.failed("the slider is at \(String(format: "%g", end)) now, not at \(String(format: "%g", want))")
            }
        }
        if v == was { throw Refused.failed("the slider does not move") }
    }

    /// The element of that state, if it still is what it was then.
    private func same(_ n: Int?, _ seen: Seen?) throws -> (AXNode, String, String, Bool, Read) {
        let (node, role, own, inDialog) = try element(n, seen)
        guard let r = Read(node), r.role == role || role == "AXSecureTextField" else { throw Refused.failed("#\(n!) is gone") }
        if Self.listed.contains(role), !own.isEmpty, !r.name.isEmpty, r.name != own, r.role != "AXRow", r.role != "AXCell",
           r.subrole != "AXCloseButton", !own.hasSuffix("this window"), role != "AXStaticText" { throw Refused.failed("#\(n!) changed to \"\(r.name)\"") }
        // A list that was sorted anew has another row in this place.
        if Self.rows.contains(role), !own.isEmpty {
            let now = r.name.isEmpty ? words(in: node) : r.name
            func first(_ s: String) -> String { s.components(separatedBy: " · ")[0] }
            if first(now) != first(own) { throw Refused.failed("#\(n!) changed to \"\(now.prefix(80))\"") }
        }
        return (node, role, own, inDialog, r)
    }

    private func click(_ node: AXNode, _ root: AXNode, _ pid: pid_t, times: Int = 1, held: [String] = []) throws {
        // The empty part of a page's row can do nothing: its name does what the row is for.
        // Where the name is no element of its own, it stands at the start; the
        // middle of an open branch of a tree is one of its leaves.
        var hand: CGPoint?
        if Self.rows.contains(node.role), node.isInPage, let f = node.frame {
            let p = CGPoint(x: f.minX + min(12, f.width / 4), y: f.minY + min(10, f.height / 2))
            hand = node.handle.flatMap { try? free($0, root, pid) }
                ?? (inTheWay(p, pid) { self.executor.onTop(node, at: $0, of: root) } == nil ? p : nil)
        }
        try send(try hand ?? free(node, root, pid), times: times, held: held)
    }

    /// A point of it that nothing covers.
    private func free(_ node: AXNode, _ root: AXNode, _ pid: pid_t) throws -> CGPoint {
        guard var f = node.frame, f.width > 0, f.height > 0 else { throw Refused.failed("it has no place on the screen") }
        var seen = node.shown(f)
        if seen.width <= 1 || seen.height <= 1 {
            // Scrolled away in its list or column: a hand brings it into sight first.
            reveal(node)
            if node.shown(node.frame ?? f).height <= 1 { _ = [node, node.handle, node.row].compactMap { $0 }.first { $0.perform("AXScrollToVisible") } }
            for _ in 0..<12 where seen.width <= 1 || seen.height <= 1 {
                try pause(0.04)
                f = node.frame ?? f; seen = node.shown(f)
            }
            try pause(0.08)
            f = node.frame ?? f; seen = node.shown(f)
        }
        guard seen.width > 1, seen.height > 1 else { throw Refused.failed("it is scrolled out of sight; scroll to it first") }
        // A row can be wider than its panel, and something small can lie on its
        // middle: any point of it that is free will do, as for a person.
        // Not one of its own buttons, though: that would do something else.
        var first: String?
        for (i, p) in StepNames.points(in: seen).enumerated() {
            guard let why = inTheWay(p, pid, { self.executor.onTop(node, at: $0, of: root) && (i == 0 || !node.hasButton(at: $0)) }) else {
                return p
            }
            first = first ?? why
            guard alive() else { throw Refused.failed("stopped") }
        }
        throw Refused.failed(first ?? "something covers it")
    }

    private func click(_ p: CGPoint, _ pid: pid_t, times: Int = 1, held: [String] = [], onTop: ((CGPoint) -> Bool)? = nil) throws {
        if let why = inTheWay(p, pid, onTop) { throw Refused.failed(why) }
        try send(p, times: times, held: held)
    }

    /// Why a click at `p` would not reach it; nil when it does.
    private func inTheWay(_ p: CGPoint, _ pid: pid_t, _ onTop: ((CGPoint) -> Bool)?) -> String? {
        if let other = executor.windowInTheWay(at: p, pid: pid) {
            if other.contains("SecurityAgent") { return "a password window of the Mac is in front of it, which only the user can answer or close" }
            if other.contains("UserNotificationCenter") { return "a question of the Mac is in front of it, which only the user can answer" }
            return "\(other) is in front of it"
        }
        guard onTop?(p) ?? true else {
            return "something covers it (\(AXNode.anywhere(at: p).map { Self.short($0.role, $0.subrole) } ?? "nothing"))"
        }
        return nil
    }

    /// As a hand does it: apps begin a drag after some movement, and a target
    /// has to see the pointer over it before the button is let go. A stop in
    /// the middle lets go where it began: nothing is dropped.
    private func drag(_ way: [CGPoint], from a: CGPoint) throws {
        let b = way.last ?? a
        func out(_ e: OSEvent, then ms: Int) throws {
            do { try executor.postAll([e], to: .system) } catch { throw Refused.failed("the drag did not go out") }
            for _ in 0..<max(1, ms / 25) {
                if !alive() {
                    executor.releaseAll()
                    throw Refused.failed("stopped")
                }
                Thread.sleep(forTimeInterval: 0.025)
            }
        }
        try out(OSEvent(.mouseMove, x: a.x, y: a.y), then: 25)
        try out(OSEvent(.mouseDown, x: a.x, y: a.y, clickState: 1), then: 200)
        for p in way { try out(OSEvent(.mouseDrag, x: p.x, y: p.y), then: 25) }
        try out(OSEvent(.mouseDrag, x: b.x, y: b.y), then: 500)
        try out(OSEvent(.mouseUp, x: b.x, y: b.y, clickState: 1), then: 0)
    }

    private func send(_ p: CGPoint, times: Int, held: [String]) throws {
        let flags = Keys.flags(for: held.filter { ["cmd", "shift"].contains($0) })
        var evs = [OSEvent(.mouseMove, x: p.x, y: p.y)]
        for k in 1...max(1, times) {
            evs.append(OSEvent(.mouseDown, x: p.x, y: p.y, clickState: k, flags: flags))
            evs.append(OSEvent(.mouseUp, x: p.x, y: p.y, clickState: k, flags: flags))
        }
        do { try executor.postAll(evs, to: .system) } catch { throw Refused.failed("the click did not go out") }
    }

    /// What the mouse reaches: an Open or Save window drawn by macOS is on top of the app's own.
    private func reached(at p: CGPoint, root: AXNode, pid: pid_t) -> AXNode? {
        let top = AXNode.anywhere(at: p)
        let hit = top?.pid == pid && top?.role != "AXApplication" ? top : root.elementOrDeepest(at: p)
        // Some apps answer with the whole window: the thing in it counts. Not found: nobody knows its name.
        if let h = hit, ["AXWindow", "AXSheet", "AXGroup", "AXScrollArea", "AXSplitGroup", "AXLayoutArea"].contains(h.role) {
            return h.smallest(at: p) ?? (h.role == "AXWindow" || h.role == "AXSheet" ? nil : h)
        }
        return hit
    }

    /// Through points of the screenshot: a line on a drawing, a corner that is
    /// pulled. What is drawn is mostly told in no words: the brain looks.
    private func dragPoints(_ l: CoreLine, root: AXNode, pid: pid_t, app: String, mapping: Mapping?,
                            gate: (String, Bool, String) throws -> Void, go: () throws -> Void) throws -> Bool {
        guard let w = l.way, w.count >= 4, w.count % 2 == 0, let m = mapping else { throw Refused.failed("drag needs two points, after look") }
        let points = stride(from: 0, to: w.count, by: 2).map { i in m.toGlobal(Double(w[i]), Double(w[i + 1])) }.map { CGPoint(x: $0.x, y: $0.y) }
        for p in points { if let why = inTheWay(p, pid, nil) { throw Refused.failed(why) } }
        let a = reached(at: points[0], root: root, pid: pid), b = reached(at: points[points.count - 1], root: root, pid: pid)
        guard a?.isSecure != true, b?.isSecure != true else { throw Refused.failed("that is a password field") }
        func name(_ n: AXNode?) -> String { n.flatMap(Read.init)?.name ?? "" }
        // Inside one thing it moves or draws in there. Onto another, that one
        // may throw away or send: its name counts, or what the model says of it.
        let one = a.flatMap { a in b.map { CFEqual(a.element, $0.element) } } ?? false
        let place = [name(b), l.target ?? ""].filter { !$0.isEmpty }, dialog = b.map(Self.dialogText) ?? ""
        let risk = place.contains(where: StepRisk.onto) || !one && (place.isEmpty || !dialog.isEmpty)
        try gate("Drag with the mouse to \(place.first.map { "\"\($0.prefix(60))\"" } ?? "a place without a name") in \(app)", risk, "\(points) \(dialog)")
        try go()
        try drag(StepNames.way(through: points), from: points[0])
        return false
    }

    /// A point the model saw in the screenshot after `look`.
    private func pressPoint(_ l: CoreLine, root: AXNode, pid: pid_t, app: String, mapping: Mapping?,
                            gate: (String, Bool, String) throws -> Void, go: () throws -> Void) throws -> Bool {
        guard let x = l.x, let y = l.y, let m = mapping else { throw Refused.failed("press needs #N, or a point after look") }
        let g = m.toGlobal(Double(x), Double(y)), p = CGPoint(x: g.x, y: g.y)
        let hit = reached(at: p, root: root, pid: pid)
        if hit?.isSecure == true, hit?.isText == true { throw Refused.failed("that is a password field") }
        let r = hit.flatMap(Read.init)
        let real = r.map { $0.name.isEmpty ? (hit?.value.map { String($0.prefix(80)) } ?? "") : $0.name } ?? ""
        // The app does not name it: what the model saw there is asked and judged.
        let seen = l.target ?? ""
        let own = real.isEmpty ? seen : real
        let dialog = hit.map(Self.dialogText) ?? ""
        // Nobody can tell what an unnamed place does: ask.
        let quiet = r.map { AXNode.textRoles.contains($0.role) || Self.rows.contains($0.role) } ?? false
        try gate("Press \(own.isEmpty ? "a place without a name" : "\"\(own)\"") in \(app)",
                 !quiet && (own.isEmpty || StepRisk.word(in: own, dialog: !dialog.isEmpty) != nil || StepRisk.word(in: dialog, dialog: true) != nil),
                 "\(p) \(r?.role ?? "") \(r?.frame ?? .zero) \(dialog)")
        try go()
        try click(p, pid, held: l.keys ?? [])
        return true
    }

    private func keyRisk(_ keys: [String], root: AXNode, pid: pid_t, app: String) -> (text: String, risk: Bool, clear: Bool) {
        // Escape is always the way out, never the way on.
        if keys == ["escape"] { return ("Press escape in \(app)", false, true) }
        if keys.count > 1, let item = menuShortcut(keys, root, pid) {
            if deletesText(keys, root, pid) != nil { return ("Delete text at the cursor (\(keys.joined(separator: "+"))) in \(app)", true, false) }
            let path = item.path.joined(separator: " > ")
            return ("Press \(keys.joined(separator: "+")) (\(path)) in \(app)", StepRisk.inMenu(item.path), StepRisk.harmless(item.path))
        }
        // Return in a search or address field searches, whatever buttons are around it.
        if keys == ["return"], let f = root.focused, let r = Read(f), AXNode.textRoles.contains(r.role), Self.searches(r), Self.dialogText(f).isEmpty {
            return ("Press return (search) in \(app)", false, true)
        }
        let other = plainKeyRisk(keys, root: root, pid: pid, app: app)
        return (other.text, other.risk, false)
    }

    private static func searches(_ r: Read) -> Bool {
        r.subrole == "AXSearchField" || isSearch(name: r.name)
    }

    /// "Search", "Address and search bar", "Search or enter address"; not "Search or send a message".
    static func isSearch(name: String) -> Bool {
        let w = StepRisk.words(in: name)
        return !Set(w).isDisjoint(with: ["search", "address", "find"]) && StepRisk.word(in: name) == nil
            && Set(w).isDisjoint(with: ["message", "email", "mail", "comment", "reply", "chat", "to", "street", "shipping", "billing"])
    }

    /// The menu item a shortcut stands for. Return with cmd or shift is judged as Return.
    private func menuShortcut(_ keys: [String], _ root: AXNode, _ pid: pid_t) -> MenuItem? {
        let mods = Set(keys.dropLast())
        guard !mods.isDisjoint(with: ["cmd", "control", "option"]), keys.last != "return" || !mods.isDisjoint(with: ["option", "control"]) else { return nil }
        return menuItem(for: keys, root, pid)
    }

    /// The menu item these delete keys also stand for, while the cursor is in a text.
    private func deletesText(_ keys: [String], _ root: AXNode, _ pid: pid_t) -> String? {
        guard ["delete", "forwarddelete"].contains(keys.last ?? ""), let f = root.focused, f.isText,
              let item = menuShortcut(keys, root, pid), StepRisk.inMenu(item.path) else { return nil }
        return item.path.last
    }

    /// Return in a window whose default button is not the focused one: either may be pressed.
    static func returnRisk(app: String, focused: String, standard: String, dialog: String) -> (text: String, risk: Bool) {
        let both = [standard, focused].filter { !$0.isEmpty }
        let risk = standard.isEmpty || both.contains { StepRisk.word(in: $0, dialog: !dialog.isEmpty) != nil || loses($0, dialog) }
            || (StepRisk.word(in: dialog, dialog: true) != nil && !both.allSatisfy { Self.isWayOut($0, dialog) })
        let around = dialog.isEmpty ? "" : " (\(dialog.prefix(90)))"
        return ("Press return (\(both.joined(separator: " or ")))\(around) in \(app)", risk)
    }

    private func plainKeyRisk(_ keys: [String], root: AXNode, pid: pid_t, app: String) -> (text: String, risk: Bool) {
        let shown = keys.joined(separator: "+"), key = keys.last ?? ""
        let mods = Set(keys.dropLast())
        let f = root.typing, r = f.flatMap(Read.init)
        let isText = r.map { AXNode.textRoles.contains($0.role) } ?? false
        // Deleting selected lines is deleting, not typing, with or without modifiers.
        if key == "delete" || key == "forwarddelete", isText, let field = f.map({ Executor.AXTextField.ofPage($0).field }),
           let v = field.readValue(), let range = field.readRange(), NSMaxRange(range) <= (v as NSString).length {
            let sel = (v as NSString).substring(with: range)
            if sel.contains("\n"), !sel.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return ("Press \(shown) in \(app) (deletes the selected lines)", true)
            }
        }
        if !mods.isDisjoint(with: ["cmd", "control", "option"]), key != "return" || !mods.isDisjoint(with: ["option", "control"]) {
            let moves: Set<String> = ["left", "right", "up", "down", "home", "end", "pageup", "pagedown", "tab", "space"]
            let edits: Set<String> = ["a", "c", "v", "x", "z", "f", "g", "l", "t", "r", "=", "+", "-", "0", "delete"]
            // No menu lists it, so nobody can say what it does.
            let known = moves.contains(key) || (isText && edits.contains(key)) || (mods.isSubset(of: ["cmd", "shift"]) && ["f", "l", "t", "=", "+", "-", "0"].contains(key))
            return ("Press \(shown) in \(app)", !known)
        }
        if key == "delete" || key == "forwarddelete" { return ("Press \(shown) in \(app)", !isText) }
        guard key == "return" || key == "space" else { return ("Press \(shown) in \(app)", false) }
        if key == "space", isText { return ("Press space in \(app)", false) }
        if let top = AXSearch.transientRoots(root, windows: []).last, top.layer == "menu" {
            let on = Self.innermost(top.node).children.first { ($0.attr(kAXSelectedAttribute) as? Bool) == true }?.title ?? ""
            return ("Choose \(on.isEmpty ? "the marked menu item" : "\"\(on)\"") in \(app)", on.isEmpty || StepRisk.word(in: on) != nil)
        }
        guard let f, let r else { return ("Press \(shown) in \(app)", true) }
        let own = r.name.isEmpty && !isText ? words(in: f, limit: 10) : r.name
        if key == "return", StepRisk.isTerminal(app: app, focus: r.name) {
            let last = (f.value ?? "").split(separator: "\n").last.map(String.init) ?? ""
            return ("Run \"\(last.trimmingCharacters(in: .whitespaces).suffix(100))\" in \(app)", true)
        }
        let dialog = Self.dialogText(f)
        let window = f.node(kAXWindowAttribute) ?? root.node(kAXFocusedWindowAttribute)
        var target = isText || Self.rows.contains(r.role) || r.role == "AXList" || r.role == "AXTable" || r.role == "AXOutline" ? "" : own
        if key == "return", !AXNode.pressRoles.contains(r.role) {
            // Return in a text with many lines is a new line, whatever button the window has.
            let button = r.role == "AXTextArea" && mods.isEmpty ? nil : window?.node(kAXDefaultButtonAttribute) ?? AXSearch.transientRoots(root, windows: window.map { [$0] } ?? []).last?.node.node(kAXDefaultButtonAttribute)
            if let b = button.flatMap(Read.init) { target = b.name } else if !dialog.isEmpty, StepRisk.word(in: dialog, dialog: true) != nil {
                return ("Press return in \(app) (\(dialog.prefix(90)))", true)
            }
            // Return in a message box sends it: its window has the button for that.
            // In a tall text it is a new line: a page, a letter, code.
            if target.isEmpty, isText, r.subrole != "AXSearchField", r.role != "AXTextArea" || (r.frame?.height ?? 0) < 160, let send = sendButton(near: f) { return ("Press \(shown) (\(send)) in \(app)", true) }
            // Many message boxes have no such button. They are low, and belong to no file.
            if target.isEmpty, r.role == "AXTextArea", dialog.isEmpty,
               URL(string: window?.attr(kAXDocumentAttribute) as? String ?? "")?.isFileURL != true,
               let h = r.frame?.height, h < 160 { return ("Press \(shown) in \(app) (it may send the message)", true) }
        }
        // On a Mac, Return can press the window's default button though another one has the focus: name both.
        if key == "return", AXNode.pressRoles.contains(r.role), let b = window?.node(kAXDefaultButtonAttribute).flatMap(Read.init), b.name != own {
            return Self.returnRisk(app: app, focused: own, standard: b.name, dialog: dialog)
        }
        let risk = StepRisk.word(in: target, dialog: !dialog.isEmpty) != nil || Self.loses(target, dialog) || (!dialog.isEmpty && StepRisk.word(in: dialog, dialog: true) != nil && !Self.isWayOut(target, dialog))
        return ("Press \(shown)\(target.isEmpty ? "" : " (\(target))") in \(app)", risk)
    }

    /// A Send, Post or Submit button beside this field, up to a few groups out.
    private func sendButton(near field: AXNode) -> String? {
        var at = field.parent, seen = 0
        for _ in 0..<7 {
            guard let box = at else { return nil }
            var stack = [box]
            while let n = stack.popLast(), seen < 260 {
                seen += 1
                guard let r = Read(n) else { continue }
                if r.role == "AXButton", let w = StepRisk.word(in: r.name), !["close", "remove", "delete", "discard"].contains(w) { return r.name }
                if !AXNode.textRoles.contains(r.role) { stack.append(contentsOf: r.children) }
            }
            if box.role == "AXWindow" || box.role == "AXToolbar" { return nil }  // an address bar sends nothing
            at = box.parent
        }
        return nil
    }

    // MARK: menu

    private static func isTicked(_ item: AXNode) -> Bool {
        !((item.attr(kAXMenuItemMarkCharAttribute) as? String) ?? "").isEmpty
    }

    private func menu(_ path: [String], root: AXNode, app: String, gate: (String, Bool, Bool) throws -> Void, go: () throws -> Void) throws -> Bool {
        guard let bar = root.node(kAXMenuBarAttribute) else { throw Refused.failed("\(app) has no menu bar") }
        let tops = Array(bar.children.dropFirst())
        var wanted = path
        var at: AXNode?
        let names = tops.map(\.title)
        if case .one(let i) = StepNames.find(wanted[0], in: names) {
            at = tops[i]
            wanted.removeFirst()
        } else { throw Refused.failed("no menu \"\(wanted[0])\"; there are: \(names.filter { !$0.isEmpty }.joined(separator: ", "))") }
        var full = [at!.title], opened: AXNode?
        // Submenus first: closing only the outer one can leave the inner one on screen.
        func leave() {
            guard opened != nil else { return }
            for _ in 0..<4 {
                guard let open = AXSearch.transientRoots(root, windows: []).last, open.layer == "menu" else { return }
                Self.innermost(open.node).perform(kAXCancelAction)
                Thread.sleep(forTimeInterval: 0.03)
            }
        }
        defer { if !alive() { leave() } }
        guard !wanted.isEmpty else {
            try go()
            at!.perform(kAXPressAction)
            return true
        }
        while let part = wanted.first, let parent = at {
            var items = parent.children.first?.children ?? []
            var titles = items.map(\.title)
            var hit = StepNames.find(part, in: titles)
            // Pressing an item with no submenu would do what it says.
            if full.count == 1 || !parent.children.isEmpty, hit == .none || (wanted.count > 1 && items.isEmpty) {
                // Some menus are filled only when they open.
                try go()
                if full.count == 1 || opened != nil { parent.perform(kAXPressAction) } else { tops.first { $0.title == full[0] }?.perform(kAXPressAction); parent.perform(kAXPressAction) }
                opened = parent.children.first ?? opened
                for _ in 0..<12 {
                    try pause(0.05)
                    items = parent.children.first?.children ?? []
                    titles = items.map(\.title)
                    hit = StepNames.find(part, in: titles)
                    if hit != .none { break }
                }
            }
            // A menu also holds what an item becomes while Option or Control is
            // down, often with the same name (Finder: Go > Enclosing Folder). The
            // user sees one of them: the one with the plainest shortcut.
            // Only when the menu marks them as such: with one main item, or each
            // with its own and all on one key. Two windows with one name stay a question.
            if case .many(let few) = hit, let one = few.first, few.allSatisfy({ titles[$0] == titles[one] }) {
                func mods(_ i: Int) -> Int { ((items[i].attr(kAXMenuItemCmdModifiersAttribute) as? NSNumber)?.intValue ?? 0).nonzeroBitCount }
                func main(_ i: Int) -> AXUIElement? { items[i].node("AXMenuItemPrimaryUIElement")?.element }
                func key(_ i: Int) -> String {
                    [kAXMenuItemCmdCharAttribute, kAXMenuItemCmdVirtualKeyAttribute].map { items[i].attr($0).map { "\($0)" } ?? "" }.joined()
                }
                func pair(_ i: Int, _ best: Int) -> Bool {
                    if let a = main(i), CFEqual(a, items[best].element) { return true }
                    guard let a = main(i), let b = main(best) else { return false }
                    return CFEqual(a, b) || !key(best).isEmpty && key(i) == key(best)
                }
                let best = few.min { mods($0) < mods($1) } ?? one
                if few.allSatisfy({ $0 == best || mods($0) > mods(best) && pair($0, best) }) { hit = .one(best) }
            }
            switch hit {
            case .one(let i):
                at = items[i]
                full.append(titles[i])
                wanted.removeFirst()
            case .many(let few):
                leave()
                throw Refused.failed("\"\(part)\" fits more than one in \(full.joined(separator: " > ")): \(few.prefix(12).map { titles[$0] }.joined(separator: " | "))")
            case .none:
                leave()
                let have = titles.filter { !$0.isEmpty }.prefix(50).joined(separator: " | ")
                throw Refused.failed("no \"\(part)\" in \(full.joined(separator: " > ")). It has: \(have.isEmpty ? "nothing" : have)")
            }
        }
        guard let item = at else { return false }
        let shown = full.joined(separator: " > ")
        if let sub = item.children.first {
            var inside = sub.children.map(\.title).filter { !$0.isEmpty }
            if inside.isEmpty {
                try go()
                if opened == nil { tops.first { $0.title == full[0] }?.perform(kAXPressAction) }
                item.perform(kAXPressAction)
                opened = tops.first { $0.title == full[0] }?.children.first
                for _ in 0..<10 where inside.isEmpty { try pause(0.05); inside = sub.children.map(\.title).filter { !$0.isEmpty } }
            }
            leave()
            throw Refused.failed("\(shown) holds more items, continue the path with one of: \(inside.prefix(60).joined(separator: " | "))")
        }
        if !item.enabled, Self.isTicked(item) { leave(); throw Refused.already }
        if !item.enabled { leave(); throw Refused.failed("\(shown) is greyed out: there is nothing for it to do now, or it is so already") }
        do { try gate("Menu \(shown) in \(app)", StepRisk.inMenu(full), StepRisk.harmless(full)) } catch { leave(); throw error }
        try go()
        let on = Self.isTicked(item)
        guard item.press() else { leave(); throw Refused.failed("\(shown) did not answer") }
        if on { ticked = item }
        return true
    }

    // MARK: typing and text

    /// Cells side by side and rows below each other, as a hand fills them.
    private func fill(_ text: String, root: AXNode, app: String, gate: (String, Bool) throws -> Void, go: () throws -> Void) throws -> Bool {
        let rows = text.trimmingCharacters(in: .newlines).components(separatedBy: "\n").map { $0.components(separatedBy: "\t") }
        guard rows.reduce(0, { $0 + $1.count }) <= 200 else { throw Refused.failed("at most 200 cells at once") }
        try gate("Type \"\(text.prefix(60))\" in \(app)", false)
        try go()
        for row in rows {
            for (i, part) in row.enumerated() {
                guard alive(), let at = root.focused, at.cell != nil || at.role == "AXCell" else { throw Refused.failed("the focus left the cells; look at what is filled in") }
                if !part.isEmpty {
                    let out = executor.execute(.type(text: part), mapping: nil, stillAimed: alive)
                    guard out.ok else { throw Refused.failed(out.error ?? "typing failed") }
                    try pause(0.03)
                }
                // Return goes back under the cell where the row began.
                _ = executor.execute(.press(keys: [i < row.count - 1 ? "tab" : "return"]), mapping: nil, stillAimed: alive)
                try pause(0.06)
            }
        }
        return true
    }

    private func type(_ text: String, root: AXNode, pid: pid_t, risky: CoreLine, app: String, gate: (String, Bool) throws -> Void, go: () throws -> Void) throws -> Bool {
        guard let f = root.typing, let r = Read(f) else {
            throw Refused.failed("nothing has focus, so nothing was typed")
        }
        let isText = AXNode.textRoles.contains(r.role)
        // Lists and popups filter as you type. A bare page or button would run shortcuts.
        let filters: Set<String> = ["AXList", "AXTable", "AXOutline", "AXMenu", "AXBrowser", "AXRow", "AXCell", "AXTree"]
        guard isText || filters.contains(r.role) || f.cell != nil || (f.isSettable(kAXSelectedTextAttribute)) else {
            throw Refused.failed("the focus is on a \(Self.short(r.role, r.subrole)), not a text field, so nothing was typed")
        }
        if f.isSecure, isText { throw Refused.failed("that is a password field; the user must type it") }
        if !isText, r.role == "AXCell" || f.cell != nil, text.contains(where: { "\t\n".contains($0) }) {
            return try fill(text, root: root, app: app, gate: gate, go: go)
        }
        let many = text.contains("\n")
        if many, r.role != "AXTextArea" { throw Refused.failed("one line only fits here; use keys \"return\" after it") }
        if many, StepRisk.isTerminal(app: app, focus: r.name) { throw Refused.failed("one command at a time in a terminal") }
        try gate("Type \"\(text.prefix(60))\" in \(app)", false)
        let before = isText ? f.value : nil
        try go()
        if many || text.utf16.count > 120 {
            try paste(text, go: go, most: before?.isEmpty == false ? 1.5 : 0.7) {
                let at = root.typing ?? f
                return at.value != before && Self.holds(at, text)
            }
        } else {
            let out = executor.execute(.type(text: text), mapping: nil, stillAimed: alive)
            guard out.ok else { throw Refused.failed(out.error ?? "typing failed") }
        }
        guard let before else { return !isText }
        for i in 0...20 {
            if i > 0 { try pause(0.04) }
            let at = root.typing ?? f
            // Written over the same words: nothing to see, and right.
            if at.value != before || StepNames.plain(before) == StepNames.plain(text), Self.holds(at, text) { return true }
        }
        return false
    }

    private static func holds(_ field: AXNode, _ text: String) -> Bool { holds(field.value ?? "", text) }

    /// The text is in it. Apps indent and wrap as they like, and set their own
    /// quotes, dashes and capitals.
    static func holds(_ value: String, _ text: String) -> Bool {
        let same: [Character: String] = ["’": "'", "‘": "'", "“": "\"", "”": "\"", "—": "-", "–": "-", "…": "..."]
        let bare = { (s: String) in
            s.lowercased().filter { !$0.isWhitespace }.map { same[$0] ?? String($0) }.joined().replacingOccurrences(of: "--", with: "-")
        }
        let want = bare(text)
        return want.isEmpty || bare(value).contains(want)
    }

    /// The words of the dialog around it. A countdown must not undo a yes.
    private static func dialogText(_ node: AXNode) -> String {
        ElementContext.inheritedDialogText(node)
            .replacingOccurrences(of: #"\d+(?= ?(s|sec|seconds?|min|minutes?)\b)"#, with: "some", options: .regularExpression)
    }

    /// Gives the clipboard back after a stop, if that is still to do.
    private func giveBack() {
        guard let o = owed else { return }
        owed = nil
        ownCopies += o.restore()
    }

    /// Through the clipboard, which gets back what it held.
    /// `landed`: whether it arrived, where that can be read.
    private func paste(_ text: String, go: () throws -> Void, most: Double = 1.5, landed: () -> Bool) throws {
        var sent = false
        giveBack()
        let board = NSPasteboard.general, before = board.changeCount
        let old = (board.pasteboardItems ?? []).map { item -> NSPasteboardItem in
            let copy = NSPasteboardItem()
            for t in item.types { if let d = item.data(forType: t) { copy.setData(d, forType: t) } }
            return copy
        }
        board.clearContents()
        let item = NSPasteboardItem()
        item.setString(text, forType: .string)
        item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
        board.writeObjects([item])
        let mine = board.changeCount
        defer {
            let restore = {
                guard board.changeCount == mine else { return mine - before }
                board.clearContents()
                if !old.isEmpty { board.writeObjects(old) }
                return board.changeCount - before
            }
            // Apps read it a moment later, a busy one much later: it must not get the old one.
            // Stop does not wait here; the old one then comes back a second later.
            if sent {
                let start = Date()
                try? pause(0.1)
                while alive(), !landed(), Date().timeIntervalSince(start) < most { try? pause(0.05) }
                try? pause(0.1)
            }
            if alive() || !sent { ownCopies += restore() } else {
                owed = (mine, restore)
                queue.asyncAfter(deadline: .now() + 1) { [weak self] in
                    if self?.owed?.copy == mine { self?.giveBack() }
                }
            }
        }
        try go()
        let out = executor.execute(.press(keys: ["cmd", "v"]), mapping: nil)
        sent = out.ok
        guard out.ok else { throw Refused.failed(out.error ?? "paste failed") }
    }

    /// Scrolls a line of a text into view, as the user would to see what was done.
    /// Many apps only follow the caret when a key moves it.
    private func bring(_ lines: StepLines, line: Int, in text: AXNode, pid: pid_t) throws {
        guard line >= 1, line <= lines.count, lines.length > 0 else { return }
        let at = min(lines.starts[line - 1], lines.length - 1)
        guard let seen = Self.visible(text, lines, near: at), !NSLocationInRange(at, seen),
              let place = text.bounds(at: at), let whole = text.frame else { return }
        let view = text.shown(whole)
        let p = CGPoint(x: view.midX, y: view.midY)
        guard view.height > 40, executor.windowInTheWay(at: p, pid: pid) == nil else { return }
        var left = Int(p.y - place.midY)
        while left != 0, alive() {
            let part = max(-2000, min(2000, left))
            var turn = OSEvent(.scroll, x: p.x, y: p.y, dy: part)
            turn.points = true
            guard (try? executor.postAll([turn, OSEvent(.sleep, ms: 10)], to: .system)) != nil else { return }
            left -= part
        }
        try pause(0.05)
    }

    private func editText(_ l: CoreLine, seen: Seen?, root: AXNode, gate: (String, Bool) throws -> Void, go: () throws -> Void) throws -> Bool {
        guard var from = l.from, var to = l.to else { throw Refused.failed("text needs line numbers") }
        guard let seen, let old = seen.lines, let was = seen.focus else { throw Refused.failed("no text had focus in that state") }
        guard let f = root.focused else { throw Refused.failed("nothing has focus") }
        guard !was.isSecure, !f.isSecure else { throw Refused.failed("that is a password field") }
        if !CFEqual(f.element, was.element) {
            guard f.isText, f.role == was.role, f.isPage(with: was) || f.label == was.label, f.title == was.title else { throw Refused.failed("the focus moved to something else") }
        }
        let (field, skewed) = Executor.AXTextField.ofPage(f)
        guard let value = field.readValue() else { throw Refused.failed("the text can not be read") }
        let now = StepLines(value)
        if let words = l.target {
            let hits = now.find(words)
            guard hits.count < 2 else {
                throw Refused.failed("\(hits.count) lines read \"\(words)\": \(hits.prefix(12).map(String.init).joined(separator: ", ")); use text after with the number of the right one")
            }
            guard let at = hits.first else { throw Refused.failed("no line reads \"\(words)\"; copy the words of the line from the text") }
            from = to < 0 ? at : at + 1
            to = from - 1
        }
        guard var edit = now.edit(from: from, to: to, new: l.text ?? "x") else { throw Refused.failed("there are only \(now.count) lines") }
        // The lines it was written for must still be there.
        let caret = l.text == nil && to < from
        guard !caret || from <= now.count else { throw Refused.failed("there are only \(now.count) lines") }
        let check = to >= from ? from...to : caret ? from...from : max(1, from - 1)...max(1, from - 1)
        for n in check where l.target == nil && (old.count < n || now.count < n || old.line(n) != now.line(n)) { throw Refused.failed("line \(n) changed meanwhile") }
        let deletes = l.text?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == true
            && to >= from && (from...to).contains { !now.line($0).trimmingCharacters(in: .whitespaces).isEmpty }
        // Who speaks does not see line numbers: the words say what goes.
        let words = to >= from ? StepNames.quote((from...to).map { now.line($0) }) : ""
        try gate(to < from ? "Put in \(l.text == nil ? "the caret" : "new lines") at line \(from)" : (deletes && from == to ? "Delete line \(from)" : "\(deletes ? "Delete" : "Change") lines \(from) to \(to)") + words, deletes)
        if let new = l.text, !new.isEmpty, to >= from, let n = old.cut(from...to, caret: seen.caret, selected: seen.selected) {
            throw Refused.failed(old.line(n).count > 3000 ? "line \(n) is too long to write anew; select the words in it and type"
                : "line \(n) is longer than shown here; \"text \(from)-\(to)\" selects and shows all of it, then write it")
        }
        try go()
        guard l.text != nil else {
            let all = NSRange(location: now.starts[from - 1], length: caret ? 0 : now.range(to).upperBound - now.starts[from - 1])
            guard select(all, field, now) else { throw Refused.failed("the lines could not be selected") }
            return true
        }
        let want = now.applying(edit)
        if want == value { throw Refused.already }
        let page = f.isInPage
        if skewed { edit = now.whole(edit) }
        guard select(edit.range, field, now) else { throw Refused.failed("the lines could not be selected") }
        // A box of a page can count in its own way: what is selected must be what is meant.
        func checked() throws {
            guard page, edit.range.length > 0, let on = f.string(kAXSelectedTextAttribute) else { return }
            func plain(_ s: String) -> String { s.filter { !$0.isNewline } }
            guard plain(on) == plain((value as NSString).substring(with: edit.range)) else { throw Refused.failed("this box selected other words than these lines; nothing was changed") }
        }
        try checked()
        try go()
        let expected = Executor.normalizeAXText(want)
        func done(_ tries: Int) -> Bool {
            for _ in 0..<tries {
                guard alive() else { return false }
                if let v = field.readValue(), Executor.normalizeAXText(v) == expected { return true }
                Thread.sleep(forTimeInterval: 0.04)
            }
            return false
        }
        if !skewed, field.isSettable(kAXSelectedTextAttribute), field.set(kAXSelectedTextAttribute, edit.text), done(15) { return true }
        try go()
        // Say it once more only when the first way changed nothing.
        guard field.readValue() == value else { return false }  // it came out different; the state shows how
        if page { edit = now.whole(edit) }  // a caret at a break can be on either side of it
        guard field.readRange() == edit.range || select(edit.range, field, now) else { throw Refused.failed("the selection moved") }
        if page, edit.range.length > 0, NSMaxRange(edit.range) < now.length {
            // The end can stand behind the break after the last line, which would go too.
            // One step back: when no letter leaves the selection, it was the break.
            let on = f.string(kAXSelectedTextAttribute)?.filter { !$0.isNewline }
            _ = executor.execute(.press(keys: ["shift", "left"]), mapping: nil, stillAimed: alive)
            try pause(0.08)
            if f.string(kAXSelectedTextAttribute)?.filter({ !$0.isNewline }) != on {
                _ = executor.execute(.press(keys: ["shift", "right"]), mapping: nil, stillAimed: alive)
                try pause(0.05)
            }
            try checked()
        }
        if edit.text.isEmpty {
            try go()
            _ = executor.execute(.press(keys: ["delete"]), mapping: nil)
        } else {
            try paste(edit.text, go: go) { field.readValue().map { $0 != value } ?? false }  // nil: too busy to say
        }
        if done(20) { return true }
        guard let v = field.readValue() else { return false }
        if v == value { throw Refused.failed("the text did not change") }
        return true  // the app formatted it; the new state shows how it reads
    }

    /// Selects a range: directly, else with the arrow keys, reading the caret after each move.
    private func select(_ want: NSRange, _ field: Executor.AXTextField, _ lines: StepLines) -> Bool {
        func now() -> NSRange? { field.readRange() }
        if now() == want { return true }
        if field.setRange(want) {
            for _ in 0..<10 {
                guard alive() else { return false }
                if now() == want { return true }
                Thread.sleep(forTimeInterval: 0.03)
            }
        }
        func press(_ keys: [String], _ times: Int) {
            for _ in 0..<min(times, 400) where alive() { _ = executor.execute(.press(keys: keys), mapping: nil) }
            try? pause(0.06)
        }
        guard now() != nil else { return false }
        press(["right"], 1)  // drops a selection
        // The caret to the start.
        for _ in 0..<8 where alive() {
            guard let at = now()?.location else { return false }
            if at == want.location { break }
            let d = lines.number(at: want.location) - lines.number(at: at)
            if d != 0 { press([d > 0 ? "down" : "up"], abs(d)) } else {
                let c = want.location - at
                press([c > 0 ? "right" : "left"], abs(c))
            }
        }
        guard now()?.location == want.location else { return false }
        if want.length == 0 { return now()?.length == 0 }
        // Then stretch it to the end.
        for _ in 0..<8 where alive() {
            guard let r = now() else { return false }
            if r == want { return true }
            guard r.location == want.location else { return false }
            let end = r.location + r.length, goal = want.location + want.length
            let d = lines.number(at: goal) - lines.number(at: end)
            if d != 0 { press(["shift", d > 0 ? "down" : "up"], abs(d)) } else {
                press(["shift", goal > end ? "right" : "left"], abs(goal - end))
            }
        }
        return now() == want
    }

    // MARK: windows

    private func screen(for f: CGRect?) -> CGRect {
        let all = executor.visibleAreas
        guard let f else { return all.first ?? CGRect(x: 0, y: 0, width: 1440, height: 900) }
        return all.max { $0.overlap(f) < $1.overlap(f) } ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
    }

    /// The one open window with this title, or with a title that begins with it:
    /// "budget.txt" for "budget.txt — Edited".
    private func titled(_ name: String) -> (pid_t, AXNode)? {
        var hits: [(pid_t, AXNode, Bool)] = []
        for app in NSWorkspace.shared.runningApplications where app.activationPolicy == .regular && alive() {
            let root = AXNode.application(pid: app.processIdentifier)
            AXUIElementSetMessagingTimeout(root.element, 0.3)
            for w in root.windows where w.subrole == kAXStandardWindowSubrole {
                guard let same = StepNames.titled(w.title, name) else { continue }
                hits.append((app.processIdentifier, w, same))
            }
        }
        let exact = hits.filter(\.2), best = exact.isEmpty ? hits : exact
        return best.count == 1 ? (best[0].0, best[0].1) : nil
    }

    private func place(_ l: CoreLine, front app: NSRunningApplication, go: () throws -> Void) throws -> Bool {
        guard let r = l.rect, r.count == 4, r.allSatisfy({ $0 >= 0 && $0 <= 1 }), r[2] > 0.05, r[3] > 0.05 else { throw Refused.failed("window needs x y w h between 0 and 1") }
        var owner = app, named: AXNode?
        if let name = l.target, !name.isEmpty {
            // An app can run twice: the one whose window is further in front is meant.
            let front = screenWindows().map(\.pid)
            var running: [NSRunningApplication] = []
            for a in NSWorkspace.shared.runningApplications.filter({ $0.activationPolicy == .regular })
                .map({ ($0, front.firstIndex(of: $0.processIdentifier) ?? .max) }).sorted(by: { $0.1 < $1.1 }).map(\.0)
            where !running.contains(where: { $0.localizedName == a.localizedName }) { running.append(a) }
            switch StepNames.find(name, in: running.map { $0.localizedName ?? "" }) {
            case .one(let i): owner = running[i]
            default:
                if let (pid, window) = titled(name), let a = NSRunningApplication(processIdentifier: pid) { (owner, named) = (a, window); break }
                guard let a = Apps.find(name) else { throw Refused.failed("\(name) is not open. Open: \(running.compactMap(\.localizedName).joined(separator: ", "))") }
                owner = a
            }
        }
        let pid = owner.processIdentifier, root = AXNode.application(pid: pid)
        AXUIElementSetMessagingTimeout(root.element, 1.0)
        if owner.isHidden { owner.unhide() }
        var window: AXNode?
        for _ in 0..<30 {
            window = named ?? root.node(kAXFocusedWindowAttribute) ?? root.node(kAXMainWindowAttribute) ?? root.windows.first
            if window != nil { break }
            try go()
            try pause(0.1)
        }
        // A panel on top is not the window meant.
        if let w = window, w.subrole != kAXStandardWindowSubrole, let real = root.windows.first(where: { $0.subrole == kAXStandardWindowSubrole }) { window = real }
        guard let w = window else { throw Refused.failed("\(owner.localizedName ?? "it") has no window open") }
        try go()
        if w.attr(kAXMinimizedAttribute) as? Bool == true { w.set(kAXMinimizedAttribute, kCFBooleanFalse); try pause(0.4) }
        if w.isFullScreen {
            w.leaveFullScreen()
            var last: CGRect?
            for _ in 0..<27 {
                try pause(0.15)
                try go()
                if !w.isFullScreen, let f = w.frame, f == last { break }
                last = w.frame
            }
        }
        let a = screen(for: w.frame)
        let want = CGRect(x: a.minX + a.width * r[0], y: a.minY + a.height * r[1], width: a.width * min(r[2], 1 - r[0]), height: a.height * min(r[3], 1 - r[1])).integral
        // Animated moves (Chromium with this on) end up elsewhere.
        let enhanced = root.attr("AXEnhancedUserInterface") as? Bool == true
        if enhanced { root.set("AXEnhancedUserInterface", kCFBooleanFalse) }
        defer { if enhanced { root.set("AXEnhancedUserInterface", kCFBooleanTrue) } }
        root.set("AXFrontmost", kCFBooleanTrue)
        w.perform(kAXRaiseAction)
        // Only a window on another desktop needs more than that.
        for _ in 0..<8 {
            if screenWindows().contains(where: { $0.pid == pid }) { break }
            try pause(0.05)
        }
        if !screenWindows().contains(where: { $0.pid == pid }) { front(pid) }
        let start = w.frame
        for _ in 0..<3 {
            try go()
            w.move(want.origin)
            try go()
            w.resize(want.size)
            try go()
            w.move(want.origin)
            try pause(0.08)
            if let f = w.frame, Self.near(f, want) { return true }
        }
        guard var f = w.frame else { return false }
        // An app may have a larger smallest size: keep it on the screen.
        try go()
        if f.maxX > a.maxX + 2 || f.maxY > a.maxY + 2 {
            w.move(CGPoint(x: max(a.minX, min(f.minX, a.maxX - f.width)), y: max(a.minY, min(f.minY, a.maxY - f.height))))
            f = w.frame ?? f
        }
        let at = CGPoint(x: max(a.minX, min(want.minX, a.maxX - f.width)), y: max(a.minY, min(want.minY, a.maxY - f.height)))
        // Untouched is not placed; a changed window may keep a larger smallest size.
        let placed = abs(f.minX - at.x) <= 25 && abs(f.minY - at.y) <= 25
        if placed, a.insetBy(dx: -10, dy: -10).contains(f), f.size == start?.size, !w.isSettable(kAXSizeAttribute) { return true }  // it has one size
        if f != start, f.width >= want.width - 25, f.height >= want.height - 25, placed,
           a.insetBy(dx: -10, dy: -10).contains(f) { return true }
        throw Refused.failed("the window stayed at \(Int(f.minX)),\(Int(f.minY)) \(Int(f.width))x\(Int(f.height))")
    }

    private static func near(_ a: CGRect, _ b: CGRect) -> Bool {
        abs(a.minX - b.minX) <= 25 && abs(a.minY - b.minY) <= 25 && abs(a.width - b.width) <= 25 && abs(a.height - b.height) <= 25
    }
}
