import AppKit

/// The notch / menu-bar icon and its menu.
@MainActor
final class StatusItemController: NSObject, NSMenuDelegate {
    private let server: ServerController
    private let item: NSStatusItem

    var onOpenLog: (() -> Void)?
    var onOpenSettings: (() -> Void)?
    var onLocateRepo: (() -> Void)?

    init(server: ServerController) {
        self.server = server
        self.item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        super.init()

        if let button = item.button {
            button.image = NSImage(systemSymbolName: "cart.fill",
                                   accessibilityDescription: "Cross Market Finder")
            button.image?.isTemplate = true
            button.toolTip = "Cross Market Finder"
        }
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
    }

    func refresh() { updateIcon() }

    private func updateIcon() {
        guard let button = item.button else { return }
        let up = server.healthy
        button.image = NSImage(systemSymbolName: up ? "cart.fill" : "cart",
                               accessibilityDescription: "Cross Market Finder")
        button.image?.isTemplate = true
        button.appearsDisabled = !up
    }

    // Rebuild the menu each time it opens so status is current.
    func menuNeedsUpdate(_ menu: NSMenu) {
        updateIcon()
        menu.removeAllItems()

        let header = NSMenuItem(title: headerTitle(), action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)
        menu.addItem(.separator())

        menu.addItem(action("Open in Safari", #selector(openSafari), key: "o"))
        menu.addItem(.separator())

        let running = server.running
        let toggleTitle = running ? "Stop server" : "Start server"
        menu.addItem(action(toggleTitle, #selector(toggleServer), key: "s"))

        menu.addItem(action("Show server log…", #selector(openLog), key: "l"))
        menu.addItem(action("Settings…", #selector(openSettings), key: ","))
        menu.addItem(.separator())

        if let error = server.error {
            let item = NSMenuItem(title: "⚠︎ \(error)", action: nil, keyEquivalent: "")
            item.isEnabled = false
            menu.addItem(item)
            menu.addItem(action("Choose repo folder…", #selector(locateRepo), key: ""))
        }
        menu.addItem(action("Quit Cross Market Finder", #selector(quit), key: "q"))
    }

    private func headerTitle() -> String {
        if server.healthy { return "Running — \(Settings.shared.urlString)" }
        if server.running { return "Starting… (pid \(server.pid ?? 0))" }
        return "Stopped — \(Settings.shared.urlString)"
    }

    private func action(_ title: String, _ selector: Selector, key: String) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: selector, keyEquivalent: key)
        item.target = self
        return item
    }

    @objc private func openSafari() { server.openInSafari() }
    @objc private func toggleServer() { server.toggle() }
    @objc private func openLog() { onOpenLog?() }
    @objc private func openSettings() { onOpenSettings?() }
    @objc private func locateRepo() { onLocateRepo?() }
    @objc private func quit() {
        // Let AppDelegate.applicationShouldTerminate show the watchdog warning
        // and stop the server (applicationWillTerminate does that).
        NSApp.terminate(nil)
    }
}
