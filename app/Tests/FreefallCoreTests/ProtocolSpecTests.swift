import Foundation
import Testing
@testable import FreefallCore

/// Every example in the machine-readable protocol (protocol/freefall-protocol.v1.json)
/// decodes into the Swift type the spec names for it (`x-swift`), and client
/// payloads the app builds encode only keys the spec knows.
/// tests/test_protocol_spec.py checks the same file against the brain and the
/// field lists in Protocol.swift.
@Suite struct ProtocolSpecTests {
    static func specURL() throws -> URL {
        var dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<6 {
            let candidate = dir.appendingPathComponent("protocol/freefall-protocol.v1.json")
            if FileManager.default.fileExists(atPath: candidate.path) { return candidate }
            dir = dir.deletingLastPathComponent()
        }
        throw CocoaError(.fileNoSuchFile)
    }

    @Test func windowSizingIsOptional() throws {
        let spec = try JSONSerialization.jsonObject(with: Data(contentsOf: Self.specURL())) as? [String: Any]
        #expect((spec?["x-capabilities"] as? [String])?.contains("window.resize") == true)
        #expect(Freefall.capabilities.contains("window.resize"))
        #expect(CommandParser.parse("resize left 60")?.command == .resize(side: "left", size: "60"))
        #expect(CommandParser.parse("resize right 90")?.command == nil)
        #expect(CommandParser.parse("resize left grow and click")?.command == nil)
    }

    static func defs() throws -> [String: [String: Any]] {
        let spec = try JSONSerialization.jsonObject(with: Data(contentsOf: specURL())) as? [String: Any]
        return spec?["$defs"] as? [String: [String: Any]] ?? [:]
    }

    static let decoders: [String: (Data) throws -> Void] = [
        "SessionCreate": { _ = try JSONDecoder().decode(SessionCreate.self, from: $0) },
        "DisplayInfo": { _ = try JSONDecoder().decode(DisplayInfo.self, from: $0) },
        "CommandResults": { _ = try JSONDecoder().decode(CommandResults.self, from: $0) },
        "CommandResult": { _ = try JSONDecoder().decode(CommandResult.self, from: $0) },
        "InputNack": { _ = try JSONDecoder().decode(InputNack.self, from: $0) },
        "ConfirmReply": { _ = try JSONDecoder().decode(ConfirmReply.self, from: $0) },
        "DrawEvent": { _ = try JSONDecoder().decode(DrawEvent.self, from: $0) },
        "InputTextAppend": { _ = try JSONDecoder().decode(InputTextAppend.self, from: $0) },
        "ClientState": { _ = try JSONDecoder().decode(ClientState.self, from: $0) },
        "FrameMeta": { _ = try JSONDecoder().decode(FrameMeta.self, from: $0) },
        "LiveStart": { _ = try JSONDecoder().decode(LiveStart.self, from: $0) },
        "AXElementInfo": { _ = try JSONDecoder().decode(AXElementInfo.self, from: $0) },
        "CoreElement": { _ = try JSONDecoder().decode(CoreElement.self, from: $0) },
        "CoreWindow": { _ = try JSONDecoder().decode(CoreWindow.self, from: $0) },
        "CoreText": { _ = try JSONDecoder().decode(CoreText.self, from: $0) },
        "CoreMenu": { _ = try JSONDecoder().decode(CoreMenu.self, from: $0) },
        "CoreSound": { _ = try JSONDecoder().decode(CoreSound.self, from: $0) },
        "CoreState": { _ = try JSONDecoder().decode(CoreState.self, from: $0) },
        "CoreLine": { _ = try JSONDecoder().decode(CoreLine.self, from: $0) },
        "CoreStep": { _ = try JSONDecoder().decode(CoreStep.self, from: $0) },
        "CoreResult": { _ = try JSONDecoder().decode(CoreResult.self, from: $0) },
        "AXResult": { _ = try JSONDecoder().decode(AXResult.self, from: $0) },
        "AXElements": { _ = try JSONDecoder().decode(AXElements.self, from: $0) },
        "SessionCreated": { _ = try JSONDecoder().decode(SessionCreated.self, from: $0) },
        "LabelUpdated": { _ = try JSONDecoder().decode(LabelUpdated.self, from: $0) },
        "CommandsEvent": { _ = try JSONDecoder().decode(CommandsEvent.self, from: $0) },
        "WireCommand": { _ = try JSONDecoder().decode(WireCommand.self, from: $0) },
        "SafetyEvent": { _ = try JSONDecoder().decode(SafetyEvent.self, from: $0) },
        "ConfirmRequest": { _ = try JSONDecoder().decode(ConfirmRequest.self, from: $0) },
        "InkDraw": { _ = try JSONDecoder().decode(InkDraw.self, from: $0) },
        "SayEvent": { _ = try JSONDecoder().decode(SayEvent.self, from: $0) },
        "TaskUpdated": { _ = try JSONDecoder().decode(TaskUpdated.self, from: $0) },
        "ClockReport": { _ = try JSONDecoder().decode(ClockReport.self, from: $0) },
        "ErrorEvent": { _ = try JSONDecoder().decode(ErrorEvent.self, from: $0) },
        "LiveState": { _ = try JSONDecoder().decode(LiveState.self, from: $0) },
        "LiveTranscript": { _ = try JSONDecoder().decode(LiveTranscript.self, from: $0) },
        "ShortPause": { _ = try JSONDecoder().decode(ShortPause.self, from: $0) },
        "AudioEnd": { _ = try JSONDecoder().decode(AudioEnd.self, from: $0) },
        "MyVoiceSet": { _ = try JSONDecoder().decode(MyVoiceSet.self, from: $0) },
        "UsageState": { _ = try JSONDecoder().decode(UsageState.self, from: $0) },
        "MyVoiceState": { _ = try JSONDecoder().decode(MyVoiceState.self, from: $0) },
        "AudioWake": { _ = try JSONDecoder().decode(AudioWake.self, from: $0) },
        "AudioHeard": { _ = try JSONDecoder().decode(AudioHeard.self, from: $0) },
        "ConfirmHeard": { _ = try JSONDecoder().decode(ConfirmHeard.self, from: $0) },
        "LiveActivity": { _ = try JSONDecoder().decode(LiveActivity.self, from: $0) },
        "AXQuery": { _ = try JSONDecoder().decode(AXQuery.self, from: $0) },
    ]

    @Test func everySpecExampleDecodesIntoItsSwiftType() throws {
        let defs = try Self.defs()
        var decoded = 0
        for (name, def) in defs {
            guard let swift = def["x-swift"] as? String else { continue }
            let decode = try #require(Self.decoders[swift], "no Swift decoder registered for \(swift) (\(name))")
            for example in def["examples"] as? [Any] ?? [] {
                try decode(JSONSerialization.data(withJSONObject: example))
                decoded += 1
            }
        }
        #expect(decoded >= 25)
        #expect(Set(defs.values.compactMap { $0["x-swift"] as? String }) == Set(Self.decoders.keys))
    }

    @Test func clientPayloadsEncodeOnlySpecKeys() throws {
        let defs = try Self.defs()
        func keys(_ value: some Encodable) throws -> Set<String> {
            let obj = try JSONSerialization.jsonObject(with: JSONEncoder().encode(value)) as? [String: Any]
            return Set(obj?.keys ?? [:].keys)
        }
        func known(_ def: String) -> Set<String> {
            Set((defs[def]?["properties"] as? [String: Any])?.keys ?? [:].keys)
        }
        let create = SessionCreate(displays: [DisplayInfo(id: 1, widthPt: 10, heightPt: 10, scale: 2, originX: 0, originY: 0)],
                                   mode: .background, inputBackend: "ax+pid", targetApp: "FixtureApp")
        #expect(try keys(create).isSubset(of: known("SessionCreate")))
        let state = ClientState(held: [], frontmostApp: nil, pointerX: 1, pointerY: 2, axFocus: (role: "AXButton", title: "Go"),
                                focusContext: "Delete it?", focusAfterCmd: "c_000000000001")
        let stateProps = defs["ClientState"]?["properties"] as? [String: Any]
        let focusProps = (stateProps?["ax_focus"] as? [String: Any])?["properties"] as? [String: Any]
        #expect(try keys(state.ax_focus!) == Set(focusProps?.keys ?? [:].keys))
        #expect(try keys(state).isSubset(of: known("ClientState")))
        let meta = FrameMeta(seq: 1, width: 2, height: 3, display: 1, scale: 2, changedRect: [], region: [0, 0, 1, 1], windows: 1,
                             captured: 0.5)
        #expect(try keys(meta).isSubset(of: known("FrameMeta")))
        let el = AXElementInfo(role: "AXButton", title: "Go", x: 1, y: 2, w: 3, h: 4, n: 1, enabled: false,
                               help: "Go there", ancestor: "Toolbar", dialog: "Delete it?")
        #expect(try keys(AXElements(table: "t", frameSeq: 1, frame: [2, 3], elements: [el], truncated: true)).isSubset(of: known("AXElements")))
        #expect(try keys(el).isSubset(of: known("AXElement")))
        #expect(try keys(CommandResult(cmdID: "c", ok: true, at: 1, error: "x", observed: [:])).isSubset(of: known("CommandResult")))
        #expect(try keys(InputNack(scope: .escape, cmdIDs: [], released: [])).isSubset(of: known("InputNack")))
    }
}
