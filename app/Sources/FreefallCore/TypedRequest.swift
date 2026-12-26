import Foundation

/// "Type X", in the ways people ask for it. The one reader for everything the
/// app keeps on disk (history and memory): X goes there only as its length.
public enum TypedRequest {
    private static let lead = try! NSRegularExpression(
        pattern: #"^(?:(?:please|kindly|now|then|just|so|and|also|actually|sorry|hey|hi|um|uh|ok|okay|yes|yeah|free\s?fall|go ahead and"#
            + #"|(?:i want|i need|i['’]d like|i would like)(?: you)? to|(?:can|could|would|will) you|you can|help me|let['’]s)[\s,.!:;…-]+)+"#,
        options: .caseInsensitive)
    private static let politeEnd = try! NSRegularExpression(
        pattern: #"(?:[\s,.!?]+(?:please|for me|thanks|thank you))+$"#, options: .caseInsensitive)

    /// The verb and X (quoted or not) of a request that is itself typing, else
    /// nil. Read as the brain does: any space after the verb, and no full stop
    /// that speech-to-text put at the end.
    public static func read(_ request: String) -> (verb: String, value: String)? {
        guard !isRedacted(request) else { return nil }
        let all = request.trimmingCharacters(in: .whitespacesAndNewlines)
        let from = lead.firstMatch(in: all, range: NSRange(all.startIndex..., in: all)).flatMap { Range($0.range, in: all) }?.upperBound
        var said = all[(from ?? all.startIndex)...]
        func trimEnd() {
            while let l = said.last, l.isWhitespace || l == "." || l == "!" || (l == "?" && from != nil) { said.removeLast() }
        }
        trimEnd()
        let text = String(said)
        if let m = politeEnd.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)), let r = Range(m.range, in: text) {
            said = text[..<r.lowerBound]
            trimEnd()
        }
        let parts = said.split(maxSplits: 1, whereSeparator: \.isWhitespace)
        guard parts.count == 2 else { return nil }
        let verb = parts[0].trimmingCharacters(in: .punctuationCharacters)
        guard ["type", "write", "dictate"].contains(verb.lowercased()) else { return nil }
        var rest = parts[1].trimmingCharacters(in: .whitespacesAndNewlines)
        if let f = rest.first, let l = rest.last, rest.count >= 2, "\"'“‘".contains(f), "\"'”’".contains(l) {
            rest = String(rest.dropFirst().dropLast())
        }
        return rest.isEmpty ? nil : (verb, rest)
    }

    /// "type [typed 11 chars]", nil when the request is not typing.
    public static func redacted(_ request: String) -> String? {
        read(request).map { "\($0.verb) \(length($0.value))" }
    }

    public static func isRedacted(_ request: String) -> Bool { request.contains("[typed ") }

    public static func length(_ v: String) -> String {
        let n = v.unicodeScalars.count
        return "[typed \(n) \(n == 1 ? "char" : "chars")]"
    }
}
