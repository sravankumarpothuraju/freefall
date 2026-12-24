import Foundation

/// What the companion writes when a task ends: one plain line, never the
/// brain's own bookkeeping ("instant: open ... (ok)", "verified complete by").
public enum TaskReply {
    public static func text(for t: TaskUpdated) -> String {
        let note = (t.notes?.last ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if note.hasPrefix("instant: ") {
            return instant(String(note.dropFirst("instant: ".count))) ?? finished(t.title)
        }
        if note.isEmpty || note == "done" || note.hasPrefix("verified complete by") { return finished(t.title) }
        return note
    }

    static func finished(_ title: String) -> String {
        let t = title.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? "Finished" : "Finished: \(t)"
    }

    /// `open "Notes" (ok)` -> "Opened Notes". nil: nothing plainer to say, or
    /// it did not really run (Dry-run).
    static func instant(_ line: String) -> String? {
        guard line.hasPrefix("open \""), line.hasSuffix("\" (ok)") else { return nil }
        let target = String(line.dropFirst(6).dropLast(6))
        guard let url = URLComponents(string: target), let host = url.host else { return "Opened \(target)" }
        if host == "www.google.com", url.path == "/search",
           // Spaces are "+" in this address, which URLComponents leaves as they are.
           let q = url.percentEncodedQueryItems?.first(where: { $0.name == "q" })?.value?
               .replacingOccurrences(of: "+", with: " ").removingPercentEncoding, !q.isEmpty {
            return "Searched Google for \(q)"
        }
        if host == "claude.ai" {
            return url.queryItems?.contains { $0.name == "q" } == true ? "Opened Claude with your question" : "Opened Claude"
        }
        return "Opened \(host)"
    }
}
