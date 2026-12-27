import AppKit
import ApplicationServices
import FreefallCore

/// Thin, fail-soft wrapper over the Accessibility API. Every call returns nil
/// or false instead of throwing, so the executor can fall back to events.
public struct AXNode: CustomStringConvertible {
    public let element: AXUIElement

    public init(_ element: AXUIElement) { self.element = element }

    public static func application(pid: pid_t) -> AXNode { AXNode(AXUIElementCreateApplication(pid)) }
    public static var systemWide: AXNode { AXNode(AXUIElementCreateSystemWide()) }

    public func attr(_ name: String) -> CFTypeRef? {
        var value: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(element, name as CFString, &value)
        return err == .success ? value : nil
    }

    public func string(_ name: String) -> String? {
        guard let v = attr(name) else { return nil }
        if let s = v as? String { return s }
        if let n = v as? NSNumber { return n.stringValue }
        return nil
    }

    public var role: String { string(kAXRoleAttribute) ?? "" }
    public var subrole: String { string(kAXSubroleAttribute) ?? "" }
    public var title: String { string(kAXTitleAttribute) ?? "" }
    public var identifier: String { string(kAXIdentifierAttribute) ?? "" }
    public var label: String { string(kAXDescriptionAttribute) ?? "" }
    public var value: String? {
        let own = string(kAXValueAttribute)
        guard let own, role == "AXTextArea", let all = pages(own), !all.isEmpty else { return own }
        return all.map { $0.string(kAXValueAttribute) ?? "" }.joined()
    }

    /// A document that shows each page as a text of its own is one text: the
    /// places in it count from its beginning, not from that of the page.
    /// Nil where each part tells of the whole text already.
    func pages(_ own: String) -> [AXNode]? {
        guard let raw = attr("AXSharedCharacterRange"), CFGetTypeID(raw) == AXValueGetTypeID() else { return nil }
        var r = CFRange()
        guard AXValueGetValue(raw as! AXValue, .cfRange, &r), r.length == own.utf16.count else { return nil }
        guard let all = attr("AXSharedTextUIElements") as? [AXUIElement], (2...500).contains(all.count) else { return nil }
        return all.map(AXNode.init)
    }

    /// Two pages of one document.
    func isPage(with other: AXNode) -> Bool {
        guard role == "AXTextArea", let all = attr("AXSharedTextUIElements") as? [AXUIElement], all.count > 1 else { return false }
        return all.contains { CFEqual($0, other.element) }
    }
    public var enabled: Bool { (attr(kAXEnabledAttribute) as? Bool) ?? true }
    public var pid: pid_t {
        var p: pid_t = 0
        AXUIElementGetPid(element, &p)
        return p
    }

    public var children: [AXNode] {
        guard let arr = attr(kAXChildrenAttribute) as? [AXUIElement] else { return [] }
        return arr.map(AXNode.init)
    }

    public var parent: AXNode? {
        guard let v = attr(kAXParentAttribute), CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
        return AXNode(v as! AXUIElement)
    }

    public var focused: AXNode? {
        guard let v = attr(kAXFocusedUIElementAttribute), CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
        return AXNode(v as! AXUIElement)
    }

    /// What the keys go to. In a page, a box with a list of offers leaves the
    /// focus to the line that is lit in the list, and says which list is its own.
    var typing: AXNode? {
        guard let f = focused else { return nil }
        guard !f.isText, f.isInPage else { return f }
        var near = [f], at = f.parent, page: AXNode?
        for _ in 0..<60 {
            guard let n = at else { break }
            if near.count < 9 { near.append(n) }
            if n.role == "AXWebArea" { page = n }
            at = n.parent
        }
        guard let page, near.contains(where: { ["AXList", "AXTable", "AXOutline", "AXMenu"].contains($0.role) }) else { return f }
        let ask: [String: Any] = ["AXSearchKey": "AXTextFieldSearchKey", "AXResultsLimit": 40, "AXDirection": "AXDirectionNext",
                                  "AXVisibleOnly": false, "AXImmediateDescendantsOnly": false]
        var out: AnyObject?
        guard AXUIElementCopyParameterizedAttributeValue(page.element, "AXUIElementsForSearchPredicate" as CFString, ask as CFDictionary, &out) == .success,
              let boxes = out as? [AXUIElement] else { return f }
        return boxes.map(AXNode.init).first { box in
            guard box.isText, (box.attr(kAXExpandedAttribute) as? NSNumber)?.boolValue == true,
                  let own = box.attr(kAXLinkedUIElementsAttribute) as? [AXUIElement] else { return false }
            return own.contains { list in near.contains { CFEqual($0.element, list) } }
        } ?? f
    }

    public var windows: [AXNode] {
        guard let arr = attr(kAXWindowsAttribute) as? [AXUIElement] else { return [] }
        return arr.map(AXNode.init)
    }

    func node(_ name: String) -> AXNode? {
        guard let v = attr(name), CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
        return AXNode(v as! AXUIElement)
    }

    /// Every window we can reach. `AXWindows` can come back empty (for example
    /// while the app's windows sit on another Space), so also try the main and
    /// focused window, the focused element's window, and window children.
    public var allWindows: [AXNode] {
        var out = windows
        let extra = [node(kAXMainWindowAttribute), node(kAXFocusedWindowAttribute), focused?.node(kAXWindowAttribute),
                     focused.flatMap { $0.role == "AXWindow" ? $0 : nil }]
        for case let w? in extra where !out.contains(where: { CFEqual($0.element, w.element) }) { out.append(w) }
        for c in children where c.role == "AXWindow" && !out.contains(where: { CFEqual($0.element, c.element) }) { out.append(c) }
        return out
    }

    /// Frame in Quartz global points (top-left origin).
    public var frame: CGRect? {
        guard let p = attr(kAXPositionAttribute), let s = attr(kAXSizeAttribute) else { return nil }
        var point = CGPoint.zero
        var size = CGSize.zero
        guard CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID() else { return nil }
        AXValueGetValue(p as! AXValue, .cgPoint, &point)
        AXValueGetValue(s as! AXValue, .cgSize, &size)
        return CGRect(origin: point, size: size)
    }

    public var actions: [String] {
        var names: CFArray?
        guard AXUIElementCopyActionNames(element, &names) == .success, let arr = names as? [String] else { return [] }
        return arr
    }

    public func isSettable(_ name: String) -> Bool {
        var settable = DarwinBoolean(false)
        return AXUIElementIsAttributeSettable(element, name as CFString, &settable) == .success && settable.boolValue
    }

    /// Presses it. A timeout counts as sent: an app can press the control and
    /// answer only after the dialog it opened closes, so a second press could act twice.
    func press() -> Bool { Self.wasSent(AXUIElementPerformAction(element, kAXPressAction as CFString)) }

    static func wasSent(_ status: AXError) -> Bool { status == .success || status == .cannotComplete }

    @discardableResult
    public func perform(_ action: String) -> Bool {
        AXUIElementPerformAction(element, action as CFString) == .success
    }

    @discardableResult
    public func set(_ name: String, _ value: CFTypeRef) -> Bool {
        AXUIElementSetAttributeValue(element, name as CFString, value) == .success
    }

    /// The element at a point of the screen, whichever process draws it.
    static func anywhere(at p: CGPoint) -> AXNode? {
        let all = AXNode(AXUIElementCreateSystemWide())
        AXUIElementSetMessagingTimeout(all.element, 0.5)
        return all.element(at: p)
    }

    /// What a hand would take of a row: its icon or name, the first thing in it.
    var handle: AXNode? {
        guard ["AXRow", "AXCell", "AXOutlineRow"].contains(role) else { return nil }
        var level = children
        for _ in 0..<4 {
            if let n = level.first(where: { ["AXImage", "AXStaticText", "AXTextField"].contains($0.role) && ($0.frame?.width ?? 0) > 1 }) { return n }
            level = level.prefix(12).flatMap { $0.children }
        }
        return nil
    }

    /// The cell of a sheet this is the inside of.
    var cell: AXNode? {
        guard role == "AXGroup", let p = parent, p.role == "AXCell" else { return nil }
        return p
    }

    /// The sheet or table this is a cell of.
    var sheet: AXNode? {
        guard role == "AXCell" || cell != nil else { return nil }
        var at = parent
        for _ in 0..<6 { guard let n = at else { return nil }; if n.role == "AXTable" { return n }; at = n.parent }
        return nil
    }

    /// The list row this is, or is in.
    var row: AXNode? {
        var at: AXNode? = self
        for _ in 0..<5 {
            guard let n = at else { return nil }
            if n.role == "AXRow" { return n }
            at = n.parent
        }
        return nil
    }

    /// Hit test. On an application element the app itself answers, so this
    /// works even when other windows cover the point.
    public func element(at point: CGPoint) -> AXNode? {
        var out: AXUIElement?
        guard AXUIElementCopyElementAtPosition(element, Float(point.x), Float(point.y), &out) == .success, let e = out else {
            return nil
        }
        return AXNode(e)
    }

    /// Hit test with a fallback: when the app does not answer the hit test
    /// (seen right after launch), walk its windows for the smallest element
    /// whose frame holds the point.
    public func elementOrDeepest(at p: CGPoint) -> AXNode? {
        // Inactive apps can answer with an element that does not hold the point
        // (often their menu bar); ignore such hits.
        let hit = element(at: p).flatMap { h -> AXNode? in
            guard h.role != "AXApplication" else { return h }
            return (h.frame?.contains(p) ?? false) ? h : nil
        }
        // A hit on a leaf is final; a hit on a container (window, group) is
        // refined by walking down, because some apps answer coarse hit tests
        // when their window is not on the current Space.
        let containers: Set<String> = ["AXApplication", "AXWindow", "AXGroup", "AXScrollArea", "AXSplitGroup", "AXLayoutArea"]
        if let h = hit, !containers.contains(h.role) { return h }
        var best: (AXNode, CGFloat)?
        let roots = hit.map { $0.role == "AXApplication" ? allWindows : [$0] } ?? allWindows
        var stack = roots.filter { $0.frame?.contains(p) ?? false }
        var seen = 0
        while let n = stack.popLast(), seen < 3000 {
            seen += 1
            guard let f = n.frame, f.contains(p) else { continue }
            let area = f.width * f.height
            if best == nil || area <= best!.1 { best = (n, area) }
            stack.append(contentsOf: n.children)
        }
        return best?.0
    }

    /// Whether `node` is somewhere inside this one.
    func holds(_ node: AXNode) -> Bool {
        var at = node.parent
        for _ in 0..<16 {
            guard let n = at else { return false }
            if CFEqual(n.element, element) { return true }
            at = n.parent
        }
        return false
    }

    /// A group with no name and nothing in it but such groups.
    var isEmptyGroup: Bool {
        var stack = [self], seen = 0
        while let n = stack.popLast() {
            seen += 1
            guard seen < 20, n.role == "AXGroup", (n.title ?? "").isEmpty, (n.attr(kAXDescriptionAttribute) as? String ?? "").isEmpty,
                  !n.actions.contains(kAXPressAction) else { return false }
            stack.append(contentsOf: n.children)
        }
        return true
    }

    /// The part of its frame that the window and the panels around it show.
    func shown(_ frame: CGRect) -> CGRect {
        var out = frame, at = parent
        for _ in 0..<40 {
            guard let n = at else { break }
            if ["AXScrollArea", "AXWindow", "AXSheet"].contains(n.role), let f = n.frame, f.width > 0, f.height > 0 { out = out.intersection(f) }
            // An Open window hangs from the window of a page and can stand out over its edges.
            if n.role == "AXSheet" || n.role == "AXWindow" { break }
            at = n.parent
        }
        return out.isNull ? .zero : out
    }

    /// Where a sign of the text stands on the screen.
    func bounds(at offset: Int) -> CGRect? {
        var r = CFRange(location: offset, length: 1)
        guard let v = AXValueCreate(.cfRange, &r) else { return nil }
        var out: AnyObject?
        guard AXUIElementCopyParameterizedAttributeValue(element, kAXBoundsForRangeParameterizedAttribute as CFString, v, &out) == .success,
              let out, CFGetTypeID(out) == AXValueGetTypeID() else { return nil }
        var box = CGRect.zero
        return AXValueGetValue(out as! AXValue, .cgRect, &box) && box.height > 1 ? box : nil
    }

    /// What holds these words in the page or the panel around this, also far
    /// out of sight: a page of forty screens is searched, not turned over.
    /// `all`: this is the whole page, so what is not found is not there.
    func holding(_ words: String, until end: Date) -> (found: [AXNode], all: Bool) {
        var at: AXNode? = self, area: AXNode?
        for _ in 0..<60 {
            guard let n = at, n.role != "AXWindow" else { break }
            if n.role == "AXWebArea" { area = n }  // the outermost: a page can hold others
            if n.role == "AXScrollArea", area == nil { area = n }
            at = n.parent
        }
        guard let area else { return ([], false) }
        if area.role == "AXWebArea" {
            let ask: [String: Any] = ["AXSearchKey": "AXAnyTypeSearchKey", "AXSearchText": words, "AXResultsLimit": 60,
                                      "AXDirection": "AXDirectionNext", "AXVisibleOnly": false, "AXImmediateDescendantsOnly": false]
            var out: AnyObject?
            if AXUIElementCopyParameterizedAttributeValue(area.element, "AXUIElementsForSearchPredicate" as CFString, ask as CFDictionary, &out) == .success,
               let all = out as? [AXUIElement] { return (all.map(AXNode.init), true) }
        }
        let want = StepNames.plain(words)
        var stack = [area], found: [AXNode] = []
        while let n = stack.popLast(), Date() < end, found.count < 60, !want.isEmpty {
            if !n.isSecure, [n.title, n.label, n.value ?? ""].contains(where: {
                $0.utf16.count < 2000 ? StepNames.plain($0).contains(want) : $0.range(of: words, options: .caseInsensitive) != nil
            }) { found.append(n) }
            stack.append(contentsOf: n.children.reversed())
        }
        return (found, false)  // a list may load its rows as it goes
    }

    /// Whether the panel around it can still scroll that way; nil when it does not say.
    func scrolls(up: Bool, sideways: Bool = false) -> Bool? {
        var at: AXNode? = self
        for _ in 0..<40 {
            guard let n = at else { return nil }
            if n.role == "AXWebArea" { return nil }  // a page passes it on by itself
            if n.role == "AXScrollArea" {
                guard let bar = n.node(sideways ? kAXHorizontalScrollBarAttribute : kAXVerticalScrollBarAttribute), let v = (bar.attr(kAXValueAttribute) as? NSNumber)?.doubleValue else { return nil }
                return up ? v > 0.001 : v < 0.999
            }
            at = n.parent
        }
        return nil
    }

    /// What a scroll area shows, for one that lists no children.
    var contents: [AXNode] { (attr(kAXContentsAttribute) as? [AXUIElement] ?? []).map(AXNode.init) }

    /// The tree, table or list this is in.
    var list: AXNode? {
        var at = parent
        for _ in 0..<20 {
            guard let n = at else { return nil }
            if ["AXOutline", "AXTable", "AXList"].contains(n.role) { return n }
            at = n.parent
        }
        return nil
    }

    /// The same thing listed a second time: Java apps (IntelliJ) show the row
    /// of a tree beside its parent and again inside it, and the screen answers
    /// with the other one. Same place, same words.
    func isTwin(of other: AXNode) -> Bool {
        guard ["AXRow", "AXCell", "AXStaticText"].contains(other.role), let theirs = other.list, let ours = list, CFEqual(theirs.element, ours.element) else { return false }
        guard let a = frame, let b = other.frame, abs(a.minX - b.minX) < 1.5, abs(a.minY - b.minY) < 1.5,
              abs(a.width - b.width) < 1.5, abs(a.height - b.height) < 1.5 else { return false }
        func words(_ n: AXNode) -> String { n.title.isEmpty ? n.attr(kAXDescriptionAttribute) as? String ?? "" : n.title }
        let mine = words(self)
        return !mine.isEmpty && mine == words(other)
    }

    /// Its name, else its text, for comparing.
    var words: String {
        [title, label, value ?? ""].first { !$0.isEmpty }.map { $0.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ") } ?? ""
    }

    /// Whether something inside it that can be pressed by itself is at `p`.
    func hasButton(at p: CGPoint) -> Bool {
        var at = AXNode.anywhere(at: p)
        for _ in 0..<8 {
            guard let n = at, !CFEqual(n.element, element), !n.isTwin(of: self) else { return false }
            if AXNode.pressRoles.contains(n.role) { return true }
            at = n.parent
        }
        return false
    }

    var isInScroller: Bool {
        var at: AXNode? = self
        for _ in 0..<40 {
            guard let n = at else { return false }
            if n.role == "AXScrollArea" || n.role == "AXWebArea" { return true }
            at = n.parent
        }
        return false
    }

    var isInToolbar: Bool {
        var at = parent
        for _ in 0..<12 {
            guard let n = at else { return false }
            if n.role == "AXToolbar" { return true }
            at = n.parent
        }
        return false
    }

    /// The outermost web page around it.
    var page: AXNode? {
        var at: AXNode? = self, out: AXNode?
        for _ in 0..<250 {
            guard let n = at else { return out }
            if n.role == "AXWebArea" { out = n }
            at = n.parent
        }
        return out
    }

    /// How this box of a web page counts its characters; nil outside of pages
    /// and for a text of one line.
    var places: TextPlaces? {
        guard isInPage, let v = value, v.contains("\n"), v.utf16.count < 200_000 else { return nil }
        func counted(_ n: Int) -> String? {
            var r = CFRange(location: 0, length: n), out: AnyObject?
            guard let range = AXValueCreate(.cfRange, &r),
                  AXUIElementCopyParameterizedAttributeValue(element, kAXStringForRangeParameterizedAttribute as CFString, range, &out) == .success else { return nil }
            return out as? String
        }
        // More than it has gives nothing: the longest that gives something is all of it.
        let n = v.utf16.count
        if let all = counted(n) { return TextPlaces(text: v, box: all) }
        var low = n - v.utf16.filter { $0 == 10 }.count, high = n - 1
        guard var best = counted(low) else { return nil }
        while low < high {
            let mid = (low + high + 1) / 2
            if let s = counted(mid) { best = s; low = mid } else { high = mid - 1 }
        }
        return TextPlaces(text: v, box: best)
    }

    var isInPage: Bool {
        var at: AXNode? = self
        for _ in 0..<40 {
            guard let n = at else { return false }
            if n.role == "AXWebArea" { return true }
            at = n.parent
        }
        return true
    }

    /// The smallest element inside this one whose frame holds the point,
    /// without groups that have nothing in them.
    func smallest(at p: CGPoint) -> AXNode? {
        var best: (AXNode, CGFloat)?, stack = children, seen = 0
        while let n = stack.popLast(), seen < 600 {
            seen += 1
            guard let f = n.frame, f.contains(p), f.width > 0, f.height > 0 else { continue }
            if (best == nil || f.width * f.height <= best!.1) && !n.isEmptyGroup { best = (n, f.width * f.height) }
            stack.append(contentsOf: n.children)
        }
        return best?.0
    }

    /// Depth-first search, bounded so a huge tree cannot stall the executor.
    public func first(maxNodes: Int = 4000, where match: (AXNode) -> Bool) -> AXNode? {
        var stack = [self]
        var seen = 0
        while let n = stack.popLast(), seen < maxNodes {
            seen += 1
            if match(n) { return n }
            stack.append(contentsOf: n.children.reversed())
        }
        return nil
    }

    public static let textRoles: Set<String> = ["AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"]
    /// Where a click only puts the caret.
    static let clickToFocusRoles: Set<String> = ["AXTextField", "AXTextArea", "AXSearchField"]

    /// The same element, or one inside the other.
    func isRelated(to other: AXNode) -> Bool {
        func inside(_ a: AXNode, _ b: AXNode) -> Bool {
            var at: AXNode? = a
            for _ in 0..<12 {
                guard let n = at else { return false }
                if CFEqual(n.element, b.element) { return true }
                at = n.parent
            }
            return false
        }
        // Windows and web pages hold every field: being inside one says nothing.
        let holds: Set<String> = ["AXApplication", "AXWindow", "AXSheet", "AXWebArea", "AXScrollArea"]
        return CFEqual(element, other.element) || (!holds.contains(other.role) && inside(self, other)) || (!holds.contains(role) && inside(other, self))
    }

    public static let pressRoles: Set<String> = [
        "AXButton", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton", "AXPopUpButton",
        "AXLink", "AXDisclosureTriangle", "AXMenuBarItem", "AXTab",
    ]

    public var isText: Bool { Self.textRoles.contains(role) }
    public var isPressable: Bool { Self.pressRoles.contains(role) || actions.contains(kAXPressAction) && role != "AXWindow" }

    /// A password field (NSSecureTextField reports role AXTextField with
    /// subrole AXSecureTextField). Its value is never read back or reported.
    /// A text field whose kind cannot be read, or anything without a role, counts as one.
    public var isSecure: Bool {
        let role = self.role  // once: a second read can fail and look like no text field
        return role.isEmpty || AXSearch.isSecure(role: role, subrole: subrole)
            || (Self.textRoles.contains(role) && Executor.mayBeSecure(self))
    }

    public var summary: [String: String] {
        var d = ["role": role]
        if !title.isEmpty { d["title"] = title }
        if !identifier.isEmpty { d["id"] = identifier }
        if !label.isEmpty { d["label"] = label }
        if !isSecure, let v = value, !v.isEmpty { d["value"] = String(v.prefix(200)) }
        return d
    }

    public var description: String {
        let name = [title, label, identifier].first(where: { !$0.isEmpty }) ?? ""
        return "\(role)\(name.isEmpty ? "" : " '\(name)'")\(value.map { " value='\($0.prefix(60))'" } ?? "")"
    }
}

public enum AXPermission {
    public static var trusted: Bool { AXIsProcessTrusted() }

    /// Shows the system prompt only when `prompt` is true.
    public static func check(prompt: Bool) -> Bool {
        let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        return AXIsProcessTrustedWithOptions([key: prompt] as CFDictionary)
    }
}

/// Finding running apps by name or bundle id.
public enum Apps {
    public static func find(_ nameOrBundle: String) -> NSRunningApplication? {
        let q = nameOrBundle.lowercased()
        let apps = NSWorkspace.shared.runningApplications
        return apps.first { $0.bundleIdentifier?.lowercased() == q }
            ?? apps.first { $0.localizedName?.lowercased() == q }
            ?? apps.first { $0.executableURL?.lastPathComponent.lowercased() == q }
    }

    public static var frontmost: NSRunningApplication? { NSWorkspace.shared.frontmostApplication }

    /// The app Accessibility says has the keyboard; nil when it cannot tell.
    public static var keyboardFocus: pid_t? {
        var v: CFTypeRef?
        guard AXUIElementCopyAttributeValue(AXUIElementCreateSystemWide(), kAXFocusedApplicationAttribute as CFString, &v) == .success,
              let v, CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
        var pid: pid_t = 0
        return AXUIElementGetPid(v as! AXUIElement, &pid) == .success ? pid : nil
    }

    /// The app that owns the on-screen window under a global point.
    public static func pidAt(_ p: CGPoint, excluding: Set<pid_t> = []) -> pid_t? {
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return nil
        }
        for w in info {
            guard let layer = w[kCGWindowLayer as String] as? Int, layer == 0,
                let pid = w[kCGWindowOwnerPID as String] as? pid_t, !excluding.contains(pid),
                let b = w[kCGWindowBounds as String] as? [String: CGFloat]
            else { continue }
            let r = CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0)
            if r.contains(p) { return pid }
        }
        return nil
    }
}
