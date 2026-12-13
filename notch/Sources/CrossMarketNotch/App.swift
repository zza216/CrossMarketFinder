import AppKit

// MARK: - app entry

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let server = ServerController()
    private var status: StatusItemController?
    private var logWindow: LogWindow?
    private var settingsWindow: SettingsWindow?
    private var terminationConfirmed = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)          // menu-bar only, no Dock icon

        let status = StatusItemController(server: server)
        status.onOpenLog = { [weak self] in self?.showLog() }
        status.onOpenSettings = { [weak self] in self?.showSettings() }
        status.onLocateRepo = { [weak self] in self?.locateRepo() }
        self.status = status

        if Settings.shared.autoStart { server.start() }
    }

    func applicationWillTerminate(_ notification: Notification) {
        server.stop()                                  // never leave the server orphaned
    }

    // Warn before quitting when watchdogs are armed: quitting stops the server,
    // which stops the watchdog scheduler too.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if terminationConfirmed { return .terminateNow }
        server.armedWatchdogs { [weak self] count in
            guard let self else { NSApp.reply(toApplicationShouldTerminate: true); return }
            guard count > 0 else {
                self.terminationConfirmed = true
                NSApp.reply(toApplicationShouldTerminate: true)
                return
            }
            let alert = NSAlert()
            alert.messageText = "Quit Cross Market Finder?"
            alert.informativeText = "\(count) watchdog\(count == 1 ? "" : "s") will stop. "
                + "The server stops with the app, so scheduled searches will not run "
                + "until you start it again."
            alert.alertStyle = .warning
            alert.addButton(withTitle: "Quit anyway")
            alert.addButton(withTitle: "Cancel")
            if alert.runModal() == .alertFirstButtonReturn {
                self.terminationConfirmed = true
                NSApp.reply(toApplicationShouldTerminate: true)
            } else {
                NSApp.reply(toApplicationShouldTerminate: false)
            }
        }
        return .terminateLater
    }

    func showLog() {
        if logWindow == nil { logWindow = LogWindow(server: server) }
        logWindow?.present()
    }

    func showSettings() {
        if settingsWindow == nil {
            settingsWindow = SettingsWindow(
                onOpenKeys: { [weak self] in self?.openKeysInBrowser() },
                onSave: { [weak self] in self?.status?.refresh() })
        }
        settingsWindow?.present()
    }

    /// Folder picker for the project root, so the app can run from anywhere
    /// (e.g. a copy on the Desktop). Saves the path and restarts the server.
    func locateRepo() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Use this folder"
        panel.message = "Choose the project folder that contains start.py"
        if panel.runModal() == .OK, let url = panel.url {
            Settings.shared.repoPath = url.path
            server.restart()
        }
    }

    /// Open the dashboard's Settings page, where API keys live. Start the server
    /// first if it isn't running, then open the browser.
    func openKeysInBrowser() {
        guard let url = URL(string: Settings.shared.urlString + "/?view=settings") else { return }
        if server.healthy {
            NSWorkspace.shared.open(url)
        } else {
            server.start()
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
                NSWorkspace.shared.open(url)
            }
        }
    }
}

@main
struct CrossMarketNotchApp {
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
    }
}
