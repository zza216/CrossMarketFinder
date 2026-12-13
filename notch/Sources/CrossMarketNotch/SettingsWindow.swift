import AppKit

/// A small settings form. Common settings now; more can be added later.
@MainActor
final class SettingsWindow: NSObject, NSWindowDelegate {
    private let window: NSWindow
    private let onOpenKeys: () -> Void
    private let onSave: () -> Void

    private let portField = NSTextField(string: "")
    private let pythonField = NSTextField(string: "")
    private let repoField = NSTextField(string: "")
    private let autoStartBox = NSButton(checkboxWithTitle: "Start the server when the app launches", target: nil, action: nil)
    private let openOnStartBox = NSButton(checkboxWithTitle: "Open the dashboard in Safari after start", target: nil, action: nil)

    init(onOpenKeys: @escaping () -> Void, onSave: @escaping () -> Void) {
        self.onOpenKeys = onOpenKeys
        self.onSave = onSave
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: 300),
                          styleMask: [.titled, .closable],
                          backing: .buffered, defer: false)
        super.init()
        window.title = "Cross Market Finder — Settings"
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()

        repoField.placeholderString = "folder containing start.py"
        let repoChoose = NSButton(title: "Choose…", target: self, action: #selector(chooseRepo))
        let repoRow = NSStackView(views: [repoField, repoChoose])
        repoRow.orientation = .horizontal
        repoRow.spacing = 6
        repoRow.translatesAutoresizingMaskIntoConstraints = false

        let grid = NSGridView(views: [
            [label("Port"), portField],
            [label("Python path"), pythonField],
            [label("Repo folder"), repoRow],
            [NSView(), autoStartBox],
            [NSView(), openOnStartBox],
            [label("Log"), valueLabel(Settings.shared.logURL.path)],
        ])
        grid.rowSpacing = 10
        grid.columnSpacing = 10
        grid.translatesAutoresizingMaskIntoConstraints = false
        portField.placeholderString = "8765"
        pythonField.placeholderString = "auto-detect (e.g. /opt/homebrew/bin/python3)"

        let keysBtn = NSButton(title: "API keys…", target: self, action: #selector(openKeys))
        let save = NSButton(title: "Save", target: self, action: #selector(save))
        save.keyEquivalent = "\r"
        let cancel = NSButton(title: "Cancel", target: self, action: #selector(cancel))
        let buttons = NSStackView(views: [keysBtn, NSView(), cancel, save])
        buttons.orientation = .horizontal
        buttons.spacing = 8
        buttons.translatesAutoresizingMaskIntoConstraints = false

        let container = NSView()
        window.contentView = container
        container.addSubview(grid)
        container.addSubview(buttons)
        NSLayoutConstraint.activate([
            grid.topAnchor.constraint(equalTo: container.topAnchor, constant: 18),
            grid.leadingAnchor.constraint(equalTo: container.leadingAnchor, constant: 18),
            grid.trailingAnchor.constraint(equalTo: container.trailingAnchor, constant: -18),
            buttons.trailingAnchor.constraint(equalTo: container.trailingAnchor, constant: -18),
            buttons.bottomAnchor.constraint(equalTo: container.bottomAnchor, constant: -16),
        ])

        load()
    }

    func present() {
        load()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func load() {
        portField.stringValue = String(Settings.shared.port)
        pythonField.stringValue = Settings.shared.pythonPath
        repoField.stringValue = Settings.shared.repoPath
        repoField.placeholderString = Repo.root()?.path ?? "folder containing start.py"
        autoStartBox.state = Settings.shared.autoStart ? .on : .off
        openOnStartBox.state = Settings.shared.openOnStart ? .on : .off
    }

    @objc private func save() {
        if let port = Int(portField.stringValue.trimmingCharacters(in: .whitespaces)), (1...65535).contains(port) {
            Settings.shared.port = port
        }
        Settings.shared.pythonPath = pythonField.stringValue.trimmingCharacters(in: .whitespaces)
        Settings.shared.repoPath = repoField.stringValue.trimmingCharacters(in: .whitespaces)
        Settings.shared.autoStart = autoStartBox.state == .on
        Settings.shared.openOnStart = openOnStartBox.state == .on
        onSave()
        window.close()
    }

    @objc private func openKeys() { onOpenKeys() }

    @objc private func chooseRepo() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Use this folder"
        panel.message = "Choose the project folder that contains start.py"
        if panel.runModal() == .OK, let url = panel.url {
            repoField.stringValue = url.path
        }
    }

    @objc private func cancel() { window.close() }

    private func label(_ text: String) -> NSTextField {
        let l = NSTextField(labelWithString: text)
        l.alignment = .right
        l.textColor = .secondaryLabelColor
        return l
    }

    private func valueLabel(_ text: String) -> NSTextField {
        let l = NSTextField(labelWithString: text)
        l.lineBreakMode = .byTruncatingMiddle
        l.textColor = .secondaryLabelColor
        l.font = NSFont.monospacedSystemFont(ofSize: 11, weight: .regular)
        return l
    }
}
