import Foundation

/// Finds the repo root (the folder holding `start.py`) and a usable `python3`,
/// even when the app is launched from Finder with a minimal environment.
enum Repo {
    static func root() -> URL? {
        // 0. explicit setting (Settings → Repo folder) — lets the app run from
        //    anywhere, e.g. a copy on the Desktop.
        let saved = Settings.shared.repoPath
        if !saved.isEmpty {
            let u = URL(fileURLWithPath: saved)
            if FileManager.default.fileExists(atPath: u.appendingPathComponent("start.py").path) {
                return u
            }
        }
        if let p = ProcessInfo.processInfo.environment["CMF_ROOT"] {
            let u = URL(fileURLWithPath: p)
            if FileManager.default.fileExists(atPath: u.appendingPathComponent("start.py").path) {
                return u
            }
        }
        var seeds: [URL] = []
        if let argv0 = CommandLine.arguments.first, !argv0.isEmpty {
            seeds.append(URL(fileURLWithPath: argv0).resolvingSymlinksInPath()
                .deletingLastPathComponent())
        }
        seeds.append(Bundle.main.bundleURL)
        seeds.append(Bundle.main.bundleURL.deletingLastPathComponent())
        for seed in seeds {
            var dir = seed
            for _ in 0..<8 {
                if FileManager.default.fileExists(atPath: dir.appendingPathComponent("start.py").path) {
                    return dir
                }
                let parent = dir.deletingLastPathComponent()
                if parent.path == dir.path { break }
                dir = parent
            }
        }
        return nil
    }

    static func python() -> String? {
        if let p = ProcessInfo.processInfo.environment["CMF_PYTHON"],
           FileManager.default.isExecutableFile(atPath: p) { return p }
        for p in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        where FileManager.default.isExecutableFile(atPath: p) { return p }
        return nil
    }
}
