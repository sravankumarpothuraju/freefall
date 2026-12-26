import Foundation

/// Closest installed app names for an `open` that matched nothing, so the
/// error can say "did you mean ...". Suggestions only: `open` still needs an
/// exact name (ApplicationNames), so a typo or a misheard name never opens a
/// different app by itself. The user or the model picks one and says it again.
/// One exception, decided by the brain (`misheard_app` in dispatch.py): a
/// spoken `open` with exactly one app name a single letter off.
///
/// A candidate is close when the query, ignoring case, spaces and punctuation,
/// is within a few edits of the whole name, of the name's start, or of one of
/// its words: "intellj" -> "IntelliJ IDEA Ultimate", "system settingsd" ->
/// "System Settings", "chrome" -> "Google Chrome".
public enum AppNameSuggestions {
    /// The most names one error lists.
    public static let limit = 3

    /// Up to `limit` names from `names`, closest first. Empty for queries
    /// shorter than 3 letters or digits, where everything is "close".
    public static func closest(to query: String, among names: [String], limit: Int = limit) -> [String] {
        let q = normalized(query)
        guard q.count >= 3, limit > 0 else { return [] }
        let allowed = q.count <= 4 ? 1 : (q.count <= 8 ? 2 : 3)
        var scored: [(score: Int, length: Int, name: String)] = []
        var seen = Set<String>()
        for name in names {
            let n = normalized(name)
            guard !n.isEmpty, seen.insert(name.lowercased()).inserted else { continue }
            // "Claude Code" for the app Claude: its whole name, and a word more.
            if n.count >= 4, query.lowercased().hasPrefix(name.lowercased() + " ") {
                scored.append((0, n.count, name))
            } else if let s = score(q, name: name, normalized: n), s <= allowed {
                scored.append((s, n.count, name))
            }
        }
        scored.sort { ($0.score, $0.length, $0.name.lowercased()) < ($1.score, $1.length, $1.name.lowercased()) }
        return scored.prefix(limit).map(\.name)
    }

    /// The smallest edit distance from `q` to the whole name, to its start
    /// (as long as `q`), or to any one of its words.
    static func score(_ q: String, name: String, normalized n: String) -> Int? {
        var best = editDistance(q, n)
        if n.count > q.count { best = min(best, editDistance(q, String(n.prefix(q.count)))) }
        let words = name.split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map { normalized(String($0)) }
        if words.count > 1 {
            for w in words where w.count >= 3 { best = min(best, editDistance(q, w)) }
        }
        return best
    }

    /// Lowercased letters and digits only: "IntelliJ IDEA CE" -> "intellijideace".
    public static func normalized(_ s: String) -> String {
        String(s.lowercased().unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) }.map(Character.init))
    }

    /// Levenshtein distance (insert, delete, substitute; each costs 1).
    public static func editDistance(_ a: String, _ b: String) -> Int {
        let a = Array(a), b = Array(b)
        if a.isEmpty { return b.count }
        if b.isEmpty { return a.count }
        var prev = Array(0...b.count)
        var cur = [Int](repeating: 0, count: b.count + 1)
        for i in 1...a.count {
            cur[0] = i
            for j in 1...b.count {
                cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] == b[j - 1] ? 0 : 1))
            }
            swap(&prev, &cur)
        }
        return prev[b.count]
    }
}
