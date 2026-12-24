import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Instant commands and pointer tolerance on the client. Offline: nothing is
/// opened, posted or captured (`performOpen` is replaced).
@Suite struct InstantClientTests {
    final class Opens { var calls: [(OpenTarget, Bool)] = [] }

    func executor(_ mode: InputMode, target: String? = nil, opens: Opens, poster: EventPoster? = nil) -> Executor {
        let e = Executor(mode: mode, targetApp: target, poster: poster)
        e.suggestOpen = { name in name.lowercased() == "intellj" ? ["IntelliJ IDEA Ultimate", "IntelliJ IDEA CE"] : [] }
        e.resolveOpen = { name in
            switch name.lowercased() {
            case "safari": return .app(path: "/Applications/Safari.app")
            case "fixtureapp": return .app(path: "/tmp/FixtureApp.app")
            case "downloads": return .folder(path: "/Homes/me/Downloads")
            default: return nil
            }
        }
        e.performOpen = { t, activate in
            opens.calls.append((t, activate))
            return nil
        }
        // Never this Mac's real apps: a test sets these when it needs them.
        e.runningPID = { _ in nil }
        e.forceActivate = { _ in }
        e.frontmostWait = 0.02
        return e
    }

    @Test func driveQuitChecksFocusAndWaitsForTheOpenedProcess() {
        let quit = Command.press(keys: ["cmd", "q"])
        func opened() -> Executor {
            let e = executor(.drive, opens: Opens(), poster: RecordingPoster())
            e.runningPID = { _ in 4242 }
            e.frontmostPID = { 4242 }
            e.keyboardPID = { 4242 }
            #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
            return e
        }

        let wrong = opened()
        wrong.frontmostPID = { 1234 }
        let refused = wrong.execute(quit, mapping: nil)
        #expect(!refused.ok && refused.error == Executor.quitNotFrontmost && wrong.postedCount == 0)

        let exited = opened()
        var polls: [pid_t] = []
        exited.processRunning = { polls.append($0); return polls.count == 1 }
        let done = exited.execute(quit, mapping: nil)
        #expect(done.ok && done.observed["quit"] == "done" && exited.postedCount > 0)
        #expect(polls == [4242, 4242] && exited.openedApp == nil)

        let dialog = opened()
        dialog.processRunning = { _ in true }
        dialog.quitWait = 0
        let waiting = dialog.execute(quit, mapping: nil)
        #expect(waiting.ok && waiting.observed["quit"] == "still_open")

        let stopped = opened()
        let stop = DispatchSemaphore(value: 0)
        stopped.processRunning = { _ in stop.signal(); return true }
        let cancelled = stopped.execute(quit, mapping: nil, placementStop: stop)
        #expect(!cancelled.ok && cancelled.observed["quit"] == nil)

        let clicked = opened()
        let mapping = Mapping(shotW: 100, shotH: 100, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 100, heightPt: 100, scale: 1))
        #expect(clicked.execute(.click(x: 5, y: 5, button: .left, count: 1), mapping: mapping).ok)
        clicked.processRunning = { _ in Issue.record("unexpected quit wait"); return false }
        let ordinary = clicked.execute(quit, mapping: nil)
        #expect(ordinary.ok && ordinary.observed["quit"] == nil)
    }

    /// Live: "ask Claude chat app ..." opened claude.ai in Chrome while the
    /// Claude app was already open. A new chat goes to the app when there is one.
    @Test func askClaudeOpensTheAppWhenInstalled() throws {
        let app = URL(fileURLWithPath: "/Applications/Claude.app")
        func opened(_ link: String, installed: URL?, target: String? = nil) throws -> OpenTarget {
            let opens = Opens()
            let e = executor(.drive, target: target, opens: opens)
            e.claudeApp = { installed }
            e.targetBrowser = { URL(fileURLWithPath: "/Applications/Safari.app") }
            #expect(e.execute(.open(target: link), mapping: nil).ok)
            return try #require(opens.calls.first?.0)
        }
        let ask = "https://claude.ai/new?q=a+b%3F"
        let web = try #require(URL(string: ask))
        #expect(try opened(ask, installed: app) == .link(url: URL(string: "claude://claude.ai/new?q=a+b%3F")!, browser: app))
        #expect(try opened(ask, installed: nil) == .link(url: web, browser: nil))
        #expect(try opened("https://claude.ai/code?q=a", installed: app)
            == .link(url: URL(string: "claude://code/new?q=a")!, browser: app))
        #expect(try opened("https://claude.ai/code", installed: app)
            == .link(url: URL(string: "claude://code/new")!, browser: app))
        // A session bound to a browser stays in that browser.
        #expect(try opened(ask, installed: app, target: "Safari")
            == .link(url: web, browser: URL(fileURLWithPath: "/Applications/Safari.app")))
        // Every other address stays a web page, and the brain cannot send the app's own links.
        for other in ["https://claude.ai/new?q=a&folder=/x", "https://claude.ai/login", "https://claude.ai/code?folder=/x", "https://claude.ai.evil.com/new?q=a",
                      "http://claude.ai/new?q=a", "https://claude.ai:444/new?q=a", "https://claude.ai/new?q=a#x"] {
            #expect(try opened(other, installed: app) == .link(url: URL(string: other)!, browser: nil))
        }
        let e = executor(.drive, opens: Opens())
        #expect(e.execute(.open(target: "claude://claude.ai/new?q=a"), mapping: nil).error == "open_scheme_refused")
    }

    /// Live: in Drive, `open "Calculator"` drew Calculator on top while the
    /// keyboard stayed with Claude (macOS cooperative activation), and
    /// `type "12*34="` went into Claude's message box. Open now makes sure
    /// the app took the keyboard, retries through macOS's `open` tool, and
    /// fails rather than report success when focus never moves.
    @Test func driveOpenMakesSureTheAppTookTheKeyboard() {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        e.runningPID = { $0 == "/Applications/Safari.app" ? 4242 : nil }
        var front: pid_t = 1
        var forced: [String] = []
        e.frontmostPID = { front }
        // The retry brings it forward: success.
        e.forceActivate = { path in forced.append(path); front = 4242 }
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(forced == ["/Applications/Safari.app"])
        // Already in front: no retry.
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(forced.count == 1)
        // Focus never moves: an honest failure, and nothing was typed.
        front = 1
        e.forceActivate = { path in forced.append(path) }
        let stuck = e.execute(.open(target: "Safari"), mapping: nil)
        #expect(!stuck.ok && stuck.error?.hasPrefix("open_not_frontmost") == true)
        #expect(forced.count == 2 && e.postedCount == 0)
        // Background never asks for focus.
        let bg = executor(.background, opens: opens)
        bg.runningPID = e.runningPID
        bg.frontmostPID = { 1 }
        bg.forceActivate = { path in forced.append(path) }
        #expect(bg.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(forced.count == 2)
    }

    /// Bringing the opened app back can put the keys in another field than
    /// the one looked at first.
    @Test func theFieldIsCheckedAgainAfterTheOpenedAppIsBroughtBack() {
        let poster = RecordingPoster()
        let e = executor(.drive, opens: Opens(), poster: poster)
        e.runningPID = { _ in 4242 }
        e.frontmostPID = { 4242 }
        e.keyboardPID = { 4242 }
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        var looks = 0
        e.typesIntoSecureField = { looks += 1; return looks > 1 }
        let out = e.execute(.type(text: "hello"), mapping: nil)
        #expect(out.error == "secure_field" && looks == 2 && e.postedCount == 0)
    }

    /// Live: a click meant for Calculator hit the Claude window behind it,
    /// and `type` plus Return then sent a chat message.
    @Test func driveKeysStayInTheOpenedApp() {
        let mapping = Mapping(shotW: 100, shotH: 100, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 100, heightPt: 100, scale: 1))
        var keyboard: pid_t = 4242
        var forced = 0
        func opened() -> (Executor, RecordingPoster) {
            let poster = RecordingPoster()  // never real keys
            let e = executor(.drive, opens: Opens(), poster: poster)
            e.runningPID = { $0 == "/Applications/Safari.app" ? 4242 : nil }
            e.frontmostPID = { 4242 }  // "in front" proves nothing
            e.keyboardPID = { keyboard }
            e.typesIntoSecureField = { false }  // these pids are made up
            e.forceActivate = { _ in forced += 1 }
            #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
            return (e, poster)
        }
        func keys(_ p: RecordingPoster) -> Int { p.log.filter { $0.0.kind == .unicode || $0.0.kind == .keyDown }.count }

        // It has the keyboard: keys go out.
        let (ok, okLog) = opened()
        #expect(ok.execute(.type(text: "hi"), mapping: nil).ok && keys(okLog) == 1)

        // A click left the app: nothing is typed, no Return, and focus is not pulled back.
        #expect(ok.execute(.click(x: 5, y: 5, button: .left, count: 1), mapping: mapping).ok)
        keyboard = 1
        for cmd in [Command.type(text: "12"), .press(keys: ["return"])] {
            let out = ok.execute(cmd, mapping: nil)
            #expect(!out.ok && out.error == Executor.keysWrongApp)
        }
        #expect(keys(okLog) == 1 && forced == 0)
        // A new task starts wherever the user is.
        ok.forgetOpenedApp()
        #expect(ok.execute(.type(text: "hi"), mapping: nil).ok && keys(okLog) == 2)

        // Without a click the app is brought forward once, then the keys go.
        keyboard = 4242
        let (back, backLog) = opened()
        keyboard = 1
        back.forceActivate = { _ in forced += 1; keyboard = 4242 }
        #expect(back.execute(.type(text: "hi"), mapping: nil).ok && forced == 1 && keys(backLog) == 1)

        // The keyboard leaves mid-text: typing stops there.
        let (mid, midLog) = opened()
        var checks = 0
        mid.keyboardPID = { checks += 1; return checks <= 3 ? 4242 : 1 }
        #expect(mid.execute(.type(text: "12345"), mapping: nil).error == Executor.keysLeftApp && keys(midLog) == 2)

        // cmd+tab leaves on purpose.
        keyboard = 4242
        let (sw, swLog) = opened()
        #expect(sw.execute(.press(keys: ["cmd", "tab"]), mapping: nil).ok)
        keyboard = 1
        #expect(sw.execute(.type(text: "hi"), mapping: nil).ok && keys(swLog) == 3)
    }

    @Test func webAndDraftUseOnlyTheWorkspace() throws {
        let opens = Opens()
        for (address, kind) in [("https://example.com", "url"), ("http://example.com/a", "url"),
                                ("mailto:a@example.com?subject=Hi%20there", "draft")] {
            let url = try #require(URL(string: address))
            let count = opens.calls.count
            let dry = executor(.dryRun, opens: opens).execute(.open(target: address), mapping: nil)
            #expect(dry.ok && dry.observed["open"] == kind && opens.calls.count == count)
            let guide = executor(.guide, opens: opens).execute(.open(target: address), mapping: nil)
            #expect(!guide.ok && opens.calls.count == count)
            let drive = executor(.drive, opens: opens)
            let result = drive.execute(.open(target: address), mapping: nil)
            #expect(result.ok && opens.calls.count == count + 1 && drive.postedCount == 0)
            #expect(opens.calls.last?.0 == .link(url: url, browser: nil))
            #expect(opens.calls.last?.1 == true)
        }
    }

    @Test func backgroundLinksRouteToTheHandlerWithoutActivatingIt() {
        let opens = Opens()
        let e = executor(.background, opens: opens)
        e.defaultHandler = { _ in URL(fileURLWithPath: "/Applications/Browser.app") }
        e.runningPID = { $0 == "/Applications/Browser.app" ? 4242 : nil }
        #expect(e.execute(.open(target: "https://example.com"), mapping: nil).ok)
        #expect(e.lastPID == 4242 && opens.calls.first?.1 == false)
    }

    @Test func privateLinksRequireTheBoundBrowser() throws {
        let opens = Opens()
        let e = executor(.drive, target: "Test Browser", opens: opens)
        let url = try #require(URL(string: "https://example.com"))
        let command = Command.open(target: url.absoluteString)
        #expect(e.execute(command, mapping: nil).error == "off_target_app")
        let browser = URL(fileURLWithPath: "/Applications/Test Browser.app")
        e.targetBrowser = { browser }
        #expect(e.execute(.open(target: "mailto:a@example.com"), mapping: nil).error == "off_target_app")
        #expect(opens.calls.isEmpty)
        #expect(e.execute(command, mapping: nil).ok)
        #expect(opens.calls.first?.0 == .link(url: url, browser: browser))
    }

    @Test func invalidLinksNeverReachTheWorkspace() {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        for address in ["file:///tmp/test", "custom:hello", "ftp://example.com"] {
            #expect(e.execute(.open(target: address), mapping: nil).error == "open_scheme_refused")
        }
        for address in ["https:///missing", "http://user@example.com", "mailto:a@example.com?attach=example",
                        "mailto:a@example.com?subject=x%0Aheader", "https://example.com/%00"] {
            #expect(e.execute(.open(target: address), mapping: nil).error == "open_invalid_url")
        }
        #expect(opens.calls.isEmpty)
    }

    /// Release-lead check (#134): only http, https and mailto reach the
    /// workspace. Anything that names another handler, a file or a script is
    /// refused here too, whatever the brain sent, in every acting mode.
    @Test func mustDenySchemesNeverReachTheWorkspace() {
        let opens = Opens()
        let refused = [
            "file:///Applications/Calculator.app", "FILE:///etc/passwd", "javascript:alert(1)",
            "JavaScript:alert(document.cookie)", "data:text/html,hello", "vbscript:msgbox(1)",
            "ssh://user@example.org", "smb://server/share", "afp://server/share", "vnc://example.org",
            "tel:+15555550100", "facetime:someone@example.org",
            "x-apple.systempreferences:com.apple.preference.security", "itms-apps://apps.apple.com/app/id1",
            "vscode://file/tmp/run.sh", "shortcuts://run-shortcut?name=Anything", "terminal:ls",
        ]
        for mode in [InputMode.drive, .background] {
            let e = executor(mode, opens: opens)
            for address in refused {
                #expect(e.execute(.open(target: address), mapping: nil).error == "open_scheme_refused", "\(address)")
            }
            for address in ["mailto:a@example.org?cc=b@example.org", "mailto:a@example.org,b@example.org",
                            "https://example.org/%E2%80%AEfdp.exe", "https://user:secret@example.org"] {
                #expect(e.execute(.open(target: address), mapping: nil).error == "open_invalid_url", "\(address)")
            }
        }
        #expect(opens.calls.isEmpty)
    }

    @Test func openFollowsTheMode() {
        let opens = Opens()
        // Dry-run resolves and reports, opens nothing.
        var out = executor(.dryRun, opens: opens).execute(.open(target: "Safari"), mapping: nil)
        #expect(out.ok && out.via == "dry-run" && out.observed["open"] == "app" && out.planned.isEmpty)
        #expect(opens.calls.isEmpty)
        // Background opens without bringing it forward; drive brings it forward.
        out = executor(.background, opens: opens).execute(.open(target: "Safari"), mapping: nil)
        #expect(out.ok && out.via == "workspace")
        out = executor(.drive, opens: opens).execute(.open(target: "downloads"), mapping: nil)
        #expect(out.ok && out.observed["open"] == "folder")
        #expect(opens.calls.map(\.1) == [false, true])
        // Not found, in every mode, and no event is ever posted (Guide refuses
        // before it even looks the name up).
        for mode in InputMode.allCases {
            let e = executor(mode, opens: opens)
            let miss = e.execute(.open(target: "Nonexistent"), mapping: nil)
            #expect(!miss.ok && miss.error == (mode == .guide ? Executor.guideRefusal : "open_not_found") && e.postedCount == 0)
        }
        #expect(opens.calls.count == 2)
    }

    /// A name that matches nothing lists the closest installed apps in the
    /// error, and still opens nothing: suggestions never become a guess.
    @Test func openMissSuggestsClosestAppsAndOpensNothing() {
        let opens = Opens()
        for mode in [InputMode.background, .drive, .dryRun] {
            let e = executor(mode, opens: opens)
            let miss = e.execute(.open(target: "intellj"), mapping: nil)
            #expect(!miss.ok && miss.error == "open_not_found: IntelliJ IDEA Ultimate, IntelliJ IDEA CE")
            #expect(e.postedCount == 0)
        }
        #expect(opens.calls.isEmpty)
    }

    /// Background mode stopped on step 1 with `no_target_app`: `open "Safari"`
    /// opened it without bringing it forward, and the next key had nowhere to
    /// go. The app just opened now receives keys and typing.
    @Test func afterABackgroundOpenKeysGoToThatApp() {
        let opens = Opens()
        let e = executor(.background, opens: opens)
        e.runningPID = { $0 == "/Applications/Safari.app" ? 4242 : nil }
        #expect(e.lastPID == nil)
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.lastPID == 4242 && e.targetPID(at: nil) == 4242)
        // A folder opens in Finder and names no app to type into.
        #expect(e.execute(.open(target: "downloads"), mapping: nil).ok)
        #expect(e.lastPID == 4242)
        // An app not in the running list yet (still launching): keys wait for
        // it and never go to the app used before (see the test below).
        e.runningPID = { _ in nil }
        e.launchWait = 0.1
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok && e.lastPID == nil)
        #expect(e.launchingPath == "/Applications/Safari.app" && e.targetPID(at: nil) == nil)
        // Dry-run and drive never retarget this way.
        for mode in [InputMode.dryRun, .drive] {
            let other = executor(mode, opens: opens)
            other.runningPID = { _ in 4242 }
            other.frontmostPID = { 4242 }  // drive: the opened app took the keyboard
            #expect(other.execute(.open(target: "Safari"), mapping: nil).ok && other.lastPID == nil)
        }
    }

    /// Public benchmark: "open calculator and add 2 and 2" typed into Finder.
    /// In Background, `open` launched Calculator without bringing it forward,
    /// and NSWorkspace's running list (updated on the main run loop) did not
    /// show it yet when the open returned, so the `type` that followed went to
    /// the app in front. Now the keys wait for the launched app; if it never
    /// shows up, they are refused, never sent to another app.
    @Test func keysAfterABackgroundLaunchWaitForThatApp() {
        let opens = Opens()
        let poster = RecordingPoster()
        let e = Executor(mode: .background, poster: poster)
        e.preferAX = false
        e.typesIntoSecureField = { false }  // not a password field (the stub pid cannot be read)
        e.resolveOpen = { _ in .app(path: "/System/Applications/Calculator.app") }
        e.performOpen = { t, activate in opens.calls.append((t, activate)); return nil }
        var looks = 0
        e.runningPID = { path in
            looks += 1
            return path == "/System/Applications/Calculator.app" && looks > 3 ? 4343 : nil
        }
        #expect(e.execute(.open(target: "Calculator"), mapping: nil).ok)
        #expect(opens.calls.first?.1 == false)  // Background: not brought forward
        #expect(e.lastPID == nil && e.launchingPath == "/System/Applications/Calculator.app")
        let typed = e.execute(.type(text: "2+2="), mapping: nil)
        #expect(typed.ok && typed.via == "pid-events")
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(4343) })
        #expect(e.lastPID == 4343 && e.launchingPath == nil)

        // Never shows up: nothing is typed anywhere.
        let never = Executor(mode: .background, poster: RecordingPoster())
        never.preferAX = false
        never.launchWait = 0.1
        never.resolveOpen = { _ in .app(path: "/System/Applications/Calculator.app") }
        never.performOpen = { _, _ in nil }
        never.runningPID = { _ in nil }
        #expect(never.execute(.open(target: "Calculator"), mapping: nil).ok)
        let refused = never.execute(.press(keys: ["7"]), mapping: nil)
        #expect(!refused.ok && refused.error == "no_target_app" && never.postedCount == 0)
    }

    /// Demo parity: "take a screenshot of just the board, now paste that under
    /// the poem". `copy X Y W H` puts the picture the brain cut from the frame
    /// on the clipboard; nothing else is posted.
    @Test func copyPutsThePictureOnTheClipboardOnlyWhenActing() {
        let png = Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 1, 2, 3])
        #expect(CommandParser.parse("copy 10 20 300 200", width: 1280, height: 800)?.command == .copyRegion(x: 10, y: 20, w: 300, h: 200))
        for bad in ["copy 10 20 4 200", "copy 10 20", "copy 5000 20 300 200"] {
            #expect(CommandParser.parse(bad, width: 1280, height: 800)?.command == nil, "\(bad)")
        }
        let cmd = Command.copyRegion(x: 10, y: 20, w: 300, h: 200)
        #expect(cmd.isMutating && !cmd.isGuideSafe && !cmd.isShow && cmd.point == nil)
        for mode in InputMode.allCases {
            let e = Executor(mode: mode, targetApp: nil)
            var written: [Data] = []
            e.writeClipboard = { written.append($0); return true }
            let out = e.copyPicture(png)
            switch mode {
            case .guide:
                #expect(!out.ok && out.error == Executor.guideRefusal && written.isEmpty)
            case .dryRun:
                #expect(out.ok && out.via == "dry-run" && written.isEmpty)
            case .background, .drive:
                #expect(out.ok && out.via == "clipboard" && written == [png])
            }
            #expect(e.postedCount == 0)
            // No picture, or something that is not a PNG, never touches the clipboard.
            if mode != .guide {
                #expect(e.copyPicture(nil).error == "bad_command: copy came without a picture")
                #expect(e.copyPicture(Data("<html>".utf8)).error == "bad_command: copy came without a picture")
                #expect(e.execute(cmd, mapping: nil).ok == false)
            }
            #expect(written.count <= 1)
        }
        let failing = Executor(mode: .background, targetApp: nil)
        failing.writeClipboard = { _ in false }
        #expect(failing.copyPicture(png).error == "copy_failed")
        // The wire command carries the picture.
        let wire = try? JSONDecoder().decode(WireCommand.self, from: Data(#"{"cmd_id":"c_1","line":"copy 1 2 30 40","image":{"png":"iVBORw0KGgo=","width":30,"height":40}}"#.utf8))
        #expect(wire?.image?.png == "iVBORw0KGgo=" && wire?.image?.width == 30)
    }

    @Test func aTargetAppSessionOpensOnlyItsTarget() {
        let opens = Opens()
        let e = executor(.drive, target: "FixtureApp", opens: opens)
        #expect(e.execute(.open(target: "Safari"), mapping: nil).error == "off_target_app")
        #expect(e.execute(.open(target: "downloads"), mapping: nil).error == "off_target_app")
        #expect(e.execute(.open(target: "FixtureApp"), mapping: nil).ok)
        #expect(opens.calls.count == 1)
    }

    @Test func instantLinesParseOnTheClient() {
        // The lines src/freefall/instant.py sends.
        for line in ["scroll 64 48 0 360", "press control+tab", "press control+shift+tab", "press cmd+=", "press cmd+-",
                     "press cmd+t", "click 20 20", "click 20 20 right", "double 20 20", "type \"hi\"", "open \"Safari\""] {
            #expect(CommandParser.parse(line, width: 128, height: 96)?.command != nil, "\(line)")
        }
        // Dry-run plans the scroll as OS events without posting any.
        let e = Executor(mode: .dryRun)
        let m = Mapping(shotW: 128, shotH: 96, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 64, heightPt: 48, scale: 2))
        let t0 = Date()
        let out = e.execute(CommandParser.parse("scroll 64 48 0 360")!.command!, mapping: m)
        #expect(out.ok && out.planned.contains { $0.kind == .scroll && $0.dy == -9 })
        #expect(Date().timeIntervalSince(t0) < 0.05)
    }

    @Test func takeoverUsesTheToleranceInDriveAndDryRunOnly() {
        var c = SessionConfig()
        #expect(c.pointerTolerance == .standard && c.takeoverTolerance == .standard)
        c.pointerTolerance = .assistive
        for (mode, want) in [(InputMode.drive, PointerTolerance.assistive), (.dryRun, .assistive), (.background, .standard)] {
            c.mode = mode
            #expect(c.takeoverTolerance == want)
        }
        let tap = UserInputTap(clock: SessionClock())
        tap.agentBusy = { true }
        tap.tolerance = .assistive
        #expect(tap.arbiter.minTravel == 48 && tap.arbiter.moveWindow == 0.5)
        tap.tolerance = .standard
        #expect(tap.arbiter.minTravel == 0 && tap.arbiter.moveWindow == 0.25 && tap.arbiter.moveThreshold == 3)
    }

    @Test func tapReadsThePointerLocation() {
        // A synthetic CGEvent, never posted.
        let ev = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: CGPoint(x: 120, y: 80), mouseButton: .left)!
        let o = UserInputTap.observe(.mouseMoved, ev, time: 1)
        #expect(o?.kind == .mouseMove && o?.x == 120 && o?.y == 80)
        let key = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true)!
        #expect(UserInputTap.observe(.keyDown, key, time: 1)?.x == nil)
    }
}
