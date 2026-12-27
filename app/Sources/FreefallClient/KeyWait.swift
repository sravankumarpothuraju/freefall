import Foundation

/// Reads saved keys for the brain without letting one hold up the rest.
///
/// macOS can put its password window before a saved key, for example after
/// Freefall was built again, and the read waits until the user answers. The
/// chosen model and the safety checker need their key, so the start waits for
/// those. Any other key (a backup model's) gets a moment; then the brain
/// starts without it, and `late` says when it came. The window stays the
/// user's to answer: it is asked once, and a no is a no until `again()`.
public final class KeyWait: @unchecked Sendable {
    private let lock = NSLock(), patience: TimeInterval
    private var open: Set<String> = [], refused: Set<String> = [], came: [String: String] = [:]
    private var round = 0

    public init(patience: TimeInterval = 1.5) { self.patience = patience }

    /// `waiting` hears which keys the user is being asked for, off the main thread.
    public func keys(needed: [String], others: [String], read: @escaping ([String]) -> [String: String],
                     waiting: @escaping ([String]) -> Void, late: @escaping () -> Void) -> [String: String] {
        let asked = DispatchWorkItem { waiting(needed) }
        if !needed.isEmpty { DispatchQueue.global().asyncAfter(deadline: .now() + patience, execute: asked) }
        var out = needed.isEmpty ? [:] : read(needed)
        asked.cancel()

        let (ask, had, mine) = lock.withLock { () -> ([String], [String: String], Int) in
            let ask = others.filter { !needed.contains($0) && !open.contains($0) && !refused.contains($0) && came[$0] == nil }
            open.formUnion(ask)
            return (ask, came.filter { others.contains($0.key) && !needed.contains($0.key) }, round)
        }
        out.merge(had) { a, _ in a }
        let box = Box()
        let done = DispatchGroup()
        for account in ask {
            done.enter()
            DispatchQueue.global().async { [self] in
                let value = read([account])[account]
                let isLate = lock.withLock { () -> Bool in
                    open.remove(account)
                    guard box.closed else { box.got[account] = value; return false }
                    guard mine == round else { return false }  // the settings changed since
                    if let value { came[account] = value } else { refused.insert(account) }
                    return value != nil
                }
                done.leave()
                if isLate { late() }
            }
        }
        _ = done.wait(timeout: .now() + patience)
        let missing = lock.withLock { () -> [String] in
            box.closed = true
            out.merge(box.got) { a, _ in a }
            return others.filter { open.contains($0) }
        }
        if !missing.isEmpty { waiting(missing) }
        return out
    }

    /// Which of these can be read without a password window, and which would
    /// open one: macOS asks again after each new build. A start opens none for
    /// a key it can do without; the user opens it with a click (`asking`).
    public static func split(_ accounts: [String], build: String, asking: Bool, opened: (String) -> String?,
                             saved: (String) -> Bool) -> (read: [String], locked: [String]) {
        let locked = asking ? [] : accounts.filter { opened($0) != build && saved($0) }
        return (accounts.filter { !locked.contains($0) }, locked)
    }

    /// This build of the app, as macOS tells one from the next.
    public static let build: String = {
        let a = Bundle.main.executablePath.flatMap { try? FileManager.default.attributesOfItem(atPath: $0) }
        return "\((a?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0) \(a?[.size] as? Int ?? 0)"
    }()

    /// Is the user being asked for this one now?
    func isOpen(_ account: String) -> Bool { lock.withLock { open.contains(account) } }

    /// A key or a model changed: ask for everything afresh.
    public func again() {
        lock.withLock { refused = []; came = [:]; round += 1 }
    }

    private final class Box { var got: [String: String] = [:], closed = false }
}
