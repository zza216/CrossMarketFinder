import AppKit

/// A window that shows the server log (tail), refreshed live.
@MainActor
final class LogWindow: NSObject, NSWindowDelegate {
    private let server: ServerController
    private let window: NSWindow
    private let textView = NSTextView()
    private var timer: Timer?

    init(server: ServerController) {
        self.server = server
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 760, height: 480),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        super.init()
        window.title = "Cross Market Finder — server log"
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()

        let container = NSView()
        window.contentView = container

        let bar = NSStackView()
        bar.orientation = .horizontal
        bar.spacing = 8
        bar.edgeInsets = NSEdgeInsets(top: 8, left: 10, bottom: 8, right: 10)
        bar.translatesAutoresizingMaskIntoConstraints = false

        let reveal = NSButton(title: "Reveal in Finder", target: self, action: #selector(reveal))
        let clear = NSButton(title: "Clear", target: self, action: #selector(clear))
        let open = NSButton(title: "Open in Safari", target: self, action: #selector(openSafari))
        bar.addArrangedSubview(open)
        bar.addArrangedSubview(reveal)
        bar.addArrangedSubview(clear)
        bar.addArrangedSubview(NSView())          // spacer

        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        scroll.translatesAutoresizingMaskIntoConstraints = false
        textView.isEditable = false
        textView.isRichText = false
        textView.drawsBackground = false
        textView.font = NSFont.monospacedSystemFont(ofSize: 12, weight: .regular)
        textView.textContainerInset = NSSize(width: 8, height: 8)
        textView.autoresizingMask = [.width]
        scroll.documentView = textView

        container.addSubview(bar)
        container.addSubview(scroll)
        NSLayoutConstraint.activate([
            bar.topAnchor.constraint(equalTo: container.topAnchor),
            bar.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            bar.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            scroll.topAnchor.constraint(equalTo: bar.bottomAnchor),
            scroll.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            scroll.bottomAnchor.constraint(equalTo: container.bottomAnchor),
        ])

        reload()
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.reload() }
        }
    }

    func present() {
        reload()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func reload() {
        guard let data = try? Data(contentsOf: server.logURL) else {
            textView.string = "(no log yet — start the server from the menu)"
            return
        }
        textView.string = String(decoding: data.suffix(200_000), as: UTF8.self)
        textView.scrollToEndOfDocument(nil)
    }

    @objc private func reveal() { server.revealLog() }
    @objc private func openSafari() { server.openInSafari() }
    @objc private func clear() {
        try? "".write(to: server.logURL, atomically: true, encoding: .utf8)
        reload()
    }
}
