import Foundation
import FreefallCore

/// Exact names published by the application, including those for locales
/// other than the current user's. No substring or frontmost-app fallback.
public enum ApplicationNames {
    /// How a name matched a bundle. `identity`: its filename, bundle
    /// identifier, or a name in its own Info.plist. `localized`: only a
    /// translated name from one of its InfoPlist.strings.
    enum Match: Equatable { case identity, localized }

    /// Every name one bundle goes by, besides its filename.
    struct Names: Sendable {
        var identity: [String] = []
        var localized: [String] = []
    }

    /// Reading the names of every installed app in every language takes about
    /// a second, so each bundle is read once and again only when it changes.
    private static let cacheLock = NSLock()
    nonisolated(unsafe) private static var cache: [String: (stamp: Date, names: Names)] = [:]

    static func names(of url: URL) -> Names {
        let info = url.appendingPathComponent("Contents/Info.plist").path
        // An update rewrites Info.plist. No date: read it every time.
        let stamp = (try? FileManager.default.attributesOfItem(atPath: info))?[.modificationDate] as? Date
        if let stamp, let hit = cacheLock.withLock({ cache[url.path] }), hit.stamp == stamp { return hit.names }
        let names = readNames(url)
        if let stamp { cacheLock.withLock { cache[url.path] = (stamp, names) } }
        return names
    }

    private static func readNames(_ url: URL) -> Names {
        guard let bundle = Bundle(url: url) else { return Names() }
        var names = Names()
        let keys = ["CFBundleDisplayName", "CFBundleName"]
        names.identity = ([bundle.bundleIdentifier] + keys.map { bundle.infoDictionary?[$0] as? String }).compactMap { $0 }
        for key in keys {
            for tag in bundle.localizations {
                let value: String?
                if #available(macOS 15.4, *), tag != "Base" {
                    value = bundle.localizedString(forKey: key, value: nil, table: "InfoPlist",
                                                   localizations: [Locale.Language(identifier: tag)])
                } else {
                    value = bundle.url(forResource: tag, withExtension: "lproj")
                        .flatMap { Bundle(url: $0) }?.localizedString(forKey: key, value: nil, table: "InfoPlist")
                }
                if let value, value != key, !names.localized.contains(value) { names.localized.append(value) }
            }
        }
        return names
    }

    /// Read the names ahead of the first request, off the main thread.
    public static func warm() {
        DispatchQueue.global(qos: .utility).async { _ = installed("\u{1}") }
    }

    static func match(_ query: String, url: URL) -> Match? {
        func equal(_ candidate: String) -> Bool { candidate.caseInsensitiveCompare(query) == .orderedSame }
        if equal(url.lastPathComponent) || equal(url.deletingPathExtension().lastPathComponent) { return .identity }
        let names = names(of: url)
        if names.identity.contains(where: equal) { return .identity }
        return names.localized.contains(where: equal) ? .localized : nil
    }

    static func matches(_ query: String, url: URL) -> Bool { match(query, url: url) != nil }

    /// Fallback when the ordinary filename and running-app lookups miss.
    /// A localized name never wins over another app's identity: when any
    /// bundle matches by filename, bundle identifier or Info.plist name, only
    /// those count. Two matches at the deciding level resolve to nothing.
    static func installed(_ name: String, directories: [String] = OpenTarget.appDirectories(
        home: FileManager.default.homeDirectoryForCurrentUser.path
    )) -> OpenTarget? {
        let fm = FileManager.default
        let query = name.trimmingCharacters(in: .whitespaces)
        guard !query.isEmpty, !query.contains("/"), !query.hasPrefix("~") else { return nil }
        var identity: [URL] = [], localized: [URL] = []
        for dir in directories {
            let urls = (try? fm.contentsOfDirectory(at: URL(fileURLWithPath: dir), includingPropertiesForKeys: nil)) ?? []
            for url in urls where url.pathExtension.lowercased() == "app" {
                switch match(query, url: url) {
                case .identity?: identity.append(url)
                case .localized?: localized.append(url)
                case nil: break
                }
            }
        }
        let hits = identity.isEmpty ? localized : identity
        guard hits.count == 1, let url = hits.first else { return nil }
        return .app(path: url.path)
    }

    /// Closest installed app names (filenames without ".app") for a name that
    /// matched nothing, for the "did you mean" part of `open_not_found`. Only
    /// suggests: nothing here opens an app.
    static func suggestions(_ name: String, directories: [String] = OpenTarget.appDirectories(
        home: FileManager.default.homeDirectoryForCurrentUser.path
    )) -> [String] {
        let query = name.trimmingCharacters(in: .whitespaces)
        guard !query.isEmpty, !query.contains("/"), !query.hasPrefix("~") else { return [] }
        let fm = FileManager.default
        var names: [String] = []
        for dir in directories {
            let entries = (try? fm.contentsOfDirectory(atPath: dir)) ?? []
            for entry in entries where (entry as NSString).pathExtension.lowercased() == "app" {
                names.append((entry as NSString).deletingPathExtension)
            }
        }
        return AppNameSuggestions.closest(to: query, among: names)
    }
}
