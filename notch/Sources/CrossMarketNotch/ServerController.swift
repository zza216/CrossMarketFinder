import AppKit
import Combine

/// Starts/stops the local dashboard server (start.py) and records its output to a
/// log file, so you never need a terminal left open.
@MainActor
final class ServerController: ObservableObject {
    @Published private(set) var running = false
    @Published private(set) var pid: Int32?
    @Published private(set) var healthy = false
    @Published private(set) var error: String?

    private var process: Process?
    private var pipe: Pipe?
    private var healthTimer: Timer?
    private var logHandle: FileHandle?

    var port: Int { Settings.shared.port }
    var url: URL { Settings.shared.url }
    var logURL: URL { Settings.shared.logURL }

    private var starting = false

    func start() {
        guard process == nil, !starting else { return }
        starting = true
        error = nil
        // If a server is already listening on this port (e.g. an earlier instance),
        // adopt it instead of spawning a second one that fails to bind.
        probeHealth { [weak self] ok in
            guard let self else { return }
            self.starting = false
            if ok {
                self.startHealth()
            } else {
                self.spawn()
            }
            if Settings.shared.openOnStart { NSWorkspace.shared.open(self.url) }
        }
    }

    private func spawn() {
        guard let root = Repo.root() else {
            fail("start.py not found — choose the repo folder in Settings")
            return
        }
        let python = Settings.shared.pythonPath.isEmpty
            ? Repo.python() : Settings.shared.pythonPath
        guard let python, FileManager.default.isExecutableFile(atPath: python) else {
            fail("python3 not found — set it in Settings")
            return
        }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: python)
        proc.arguments = [root.appendingPathComponent("start.py").path,
                          "--no-open", "--port", String(port)]
        proc.currentDirectoryURL = root
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"      // so the server's prints reach the log live
        proc.environment = env

        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] fh in
            let data = fh.availableData
            guard !data.isEmpty else { return }
            Task { @MainActor in self?.write(data) }
        }

        write(Data("\n[app] starting: \(python) start.py --no-open --port \(port)\n".utf8))
        do {
            try proc.run()
        } catch {
            fail("launch failed: \(error.localizedDescription)")
            return
        }
        process = proc
        self.pipe = pipe
        running = true
        pid = proc.processIdentifier
        startHealth()
    }

    private func probeHealth(_ completion: @escaping (Bool) -> Void) {
        var request = URLRequest(url: url.appendingPathComponent("api/health"))
        request.timeoutInterval = 2
        URLSession.shared.dataTask(with: request) { data, _, _ in
            let ok = (data?.count ?? 0) > 0
            Task { @MainActor in completion(ok) }
        }.resume()
    }

    func stop() {
        healthTimer?.invalidate(); healthTimer = nil
        pipe?.fileHandleForReading.readabilityHandler = nil
        if let process, process.isRunning { process.terminate() }
        write(Data("[app] stopped\n".utf8))
        process = nil; pipe = nil
        running = false; pid = nil; healthy = false
    }

    func toggle() { running ? stop() : start() }

    func restart() { stop(); start() }

    func openInSafari() { NSWorkspace.shared.open(url) }

    func revealLog() { NSWorkspace.shared.activateFileViewerSelecting([logURL]) }

    // MARK: - watchdog

    /// Count the armed watchdogs on the server (0 if the server is unreachable).
    /// Used to warn the user before quitting, since quitting stops the server.
    func armedWatchdogs(_ completion: @escaping (Int) -> Void) {
        var request = URLRequest(url: url.appendingPathComponent("api/watchdog"))
        request.timeoutInterval = 2
        URLSession.shared.dataTask(with: request) { data, _, _ in
            var count = 0
            if let data,
               let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let jobs = obj["jobs"] as? [[String: Any]] {
                count = jobs.filter { ($0["enabled"] as? Bool) == true }.count
            }
            Task { @MainActor in completion(count) }
        }.resume()
    }

    // MARK: - health

    private func startHealth() {
        healthTimer?.invalidate()
        checkHealth()
        healthTimer = Timer.scheduledTimer(withTimeInterval: 3.0, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.checkHealth() }
        }
    }

    private func checkHealth() {
        var request = URLRequest(url: url.appendingPathComponent("api/health"))
        request.timeoutInterval = 2
        URLSession.shared.dataTask(with: request) { [weak self] data, _, _ in
            let ok = (data?.count ?? 0) > 0
            Task { @MainActor in self?.healthy = ok }
        }.resume()
    }

    // MARK: - log

    private func fail(_ message: String) {
        error = message
        write(Data("[app] \(message)\n".utf8))
    }

    private func write(_ data: Data) {
        if logHandle == nil {
            try? FileManager.default.createDirectory(at: logURL.deletingLastPathComponent(),
                                                     withIntermediateDirectories: true)
            if !FileManager.default.fileExists(atPath: logURL.path) {
                FileManager.default.createFile(atPath: logURL.path, contents: nil)
            }
            logHandle = try? FileHandle(forWritingTo: logURL)
            logHandle?.seekToEndOfFile()
        }
        logHandle?.write(data)
    }
}
