import Foundation

/// Common settings, persisted in UserDefaults. Defaults are sensible now and can
/// be extended later (the Settings window edits these).
final class Settings {
    static let shared = Settings()
    private let defaults = UserDefaults.standard

    var port: Int {
        get { let v = defaults.integer(forKey: "port"); return v == 0 ? 8765 : v }
        set { defaults.set(newValue, forKey: "port") }
    }

    var autoStart: Bool {
        get { defaults.object(forKey: "autoStart") == nil ? true : defaults.bool(forKey: "autoStart") }
        set { defaults.set(newValue, forKey: "autoStart") }
    }

    var openOnStart: Bool {
        get { defaults.bool(forKey: "openOnStart") }
        set { defaults.set(newValue, forKey: "openOnStart") }
    }

    var pythonPath: String {
        get { defaults.string(forKey: "pythonPath") ?? "" }
        set { defaults.set(newValue, forKey: "pythonPath") }
    }

    /// Folder that contains `start.py`. Empty = auto-detect (walk up from the app).
    var repoPath: String {
        get { defaults.string(forKey: "repoPath") ?? "" }
        set { defaults.set(newValue, forKey: "repoPath") }
    }

    var urlString: String { "http://127.0.0.1:\(port)" }
    var url: URL { URL(string: urlString)! }

    var logURL: URL {
        let base = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory())
        return base.appendingPathComponent("Logs/CrossMarketFinder/server.log")
    }
}
