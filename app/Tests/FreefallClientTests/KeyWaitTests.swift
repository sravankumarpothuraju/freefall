import Foundation
import Testing
@testable import FreefallClient

/// A Keychain whose password window is open until the test answers it.
private final class Asked: @unchecked Sendable {
    let lock = NSLock(), answer = DispatchSemaphore(value: 0)
    let shown = DispatchSemaphore(value: 0)
    var value: String?, reads: [String] = [], waited: [[String]] = []
    func read(_ accounts: [String]) -> [String: String] {
        lock.withLock { reads += accounts }
        var out: [String: String] = [:]
        for a in accounts {
            if a == "LOCKED" { shown.signal(); answer.wait(); if let v = lock.withLock({ value }) { out[a] = v } } else if a != "NONE" { out[a] = "v-" + a }
        }
        return out
    }
}

@Suite struct KeyWaitTests {
    private func keys(_ w: KeyWait, _ k: Asked, needed: [String] = ["MAIN"], others: [String] = ["LOCKED"], late: @escaping () -> Void = {}) -> [String: String] {
        w.keys(needed: needed, others: others, read: k.read, waiting: { a in k.lock.withLock { k.waited.append(a) } }, late: late)
    }

    @Test func aLockedBackupKeyDoesNotHoldUpTheStart() {
        let w = KeyWait(patience: 0.1), k = Asked(), late = DispatchSemaphore(value: 0)
        #expect(keys(w, k, late: { late.signal() }) == ["MAIN": "v-MAIN"])
        #expect(k.lock.withLock { k.waited } == [["LOCKED"]])
        #expect(k.shown.wait(timeout: .now() + 5) == .success)
        // The window is still open: a second start opens no second one.
        #expect(keys(w, k) == ["MAIN": "v-MAIN"])
        #expect(k.lock.withLock { k.reads.filter { $0 == "LOCKED" }.count } == 1)
        k.lock.withLock { k.value = "secret" }
        k.answer.signal()
        #expect(late.wait(timeout: .now() + 5) == .success)
        // Now it is there, without asking again.
        #expect(keys(w, k) == ["MAIN": "v-MAIN", "LOCKED": "secret"])
        #expect(k.lock.withLock { k.reads.filter { $0 == "LOCKED" }.count } == 1)
    }

    @Test func aNoStaysANoUntilTheSettingsChange() async throws {
        let w = KeyWait(patience: 0.1), k = Asked()
        _ = keys(w, k)
        k.answer.signal()  // Deny
        for _ in 0..<500 where w.isOpen("LOCKED") { try await Task.sleep(for: .milliseconds(10)) }
        #expect(keys(w, k) == ["MAIN": "v-MAIN"])
        #expect(k.lock.withLock { k.reads.filter { $0 == "LOCKED" }.count } == 1)
        w.again()
        k.lock.withLock { k.value = "new" }
        k.answer.signal()
        let patient = keys(w, k)
        if patient["LOCKED"] == nil { for _ in 0..<500 where w.isOpen("LOCKED") { try await Task.sleep(for: .milliseconds(10)) } }
        k.answer.signal()  // a key that came in time is read afresh at the next start
        #expect(keys(w, k)["LOCKED"] == "new" || patient["LOCKED"] == "new")
    }

    /// Dec 27: each new build opened one more password window at its start, one behind the other.
    @Test func aStartAsksForNoKeyItCanDoWithout() {
        func split(_ asking: Bool, _ opened: String?, saved: Bool = true) -> ([String], [String]) {
            let s = KeyWait.split(["BACKUP"], build: "2", asking: asking, opened: { _ in opened }, saved: { _ in saved })
            return (s.read, s.locked)
        }
        #expect(split(false, nil) == ([], ["BACKUP"]))
        #expect(split(false, "1") == ([], ["BACKUP"]))  // allowed for the build before
        #expect(split(false, "2") == (["BACKUP"], []))
        #expect(split(true, "1") == (["BACKUP"], []))  // the user clicked
        #expect(split(false, nil, saved: false) == (["BACKUP"], []))  // nothing to ask for
    }

    @Test func theStartWaitsForAKeyItNeedsAndSaysSo() {
        let w = KeyWait(patience: 0.1), k = Asked()
        k.lock.withLock { k.value = "secret" }
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.4) { k.answer.signal() }
        #expect(keys(w, k, needed: ["LOCKED"], others: ["LOCKED", "OTHER", "NONE"]) == ["LOCKED": "secret", "OTHER": "v-OTHER"])
        #expect(k.lock.withLock { k.waited } == [["LOCKED"]])
        #expect(k.lock.withLock { k.reads.filter { $0 == "LOCKED" }.count } == 1)
    }
}
