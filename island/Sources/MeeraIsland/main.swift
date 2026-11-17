import AppKit
import SwiftUI

// MARK: - Global debug flag

var isDebugMode = false

func dbg(_ message: @autoclosure () -> String) {
    guard isDebugMode else { return }
    let ts = String(format: "%.3f", Date().timeIntervalSince1970.truncatingRemainder(dividingBy: 100000))
    FileHandle.standardError.write(Data("[island \(ts)] \(message())\n".utf8))
}

// MARK: - App Delegate

@MainActor
class AppDelegate: NSObject, NSApplicationDelegate {
    var store: SessionStore!
    var sseClient: SSEClient!
    var panelController: PanelController!
    let demoMode: Bool

    nonisolated init(demoMode: Bool) {
        self.demoMode = demoMode
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        store = SessionStore()
        panelController = PanelController(store: store)

        if demoMode {
            dbg("DEMO MODE — injecting fake data, skipping SSE")
            runDemo()
        } else {
            sseClient = SSEClient(store: store)
            sseClient.start()
        }

        // Install SIGUSR1 handler for `meera island hide`
        installSignalHandler()
    }

    func applicationWillTerminate(_ notification: Notification) {
        sseClient?.stop()
    }

    private func installSignalHandler() {
        let source = DispatchSource.makeSignalSource(signal: SIGUSR1, queue: .main)
        signal(SIGUSR1, SIG_IGN) // Ignore default handler
        source.setEventHandler { [weak self] in
            Task { @MainActor in
                dbg("SIGUSR1 received — collapsing to idle")
                self?.panelController.collapseToIdle()
            }
        }
        source.resume()
        // Keep a strong reference so the source isn't deallocated
        _signalSource = source
    }

    private var _signalSource: DispatchSourceSignal?

    private func runDemo() {
        // Inject fake sessions
        let now = Date().timeIntervalSince1970
        store.applyInit(sessionsDict: [
            "demo-alpha": [
                "project": "alpha crm",
                "state": "waiting",
                "tool": "Bash",
                "detail": "permission: Bash",
                "last_event_time": now,
                "waiting_since": now,
            ] as [String: Any],
            "demo-beta": [
                "project": "beta shop",
                "state": "working",
                "tool": "Edit",
                "detail": "cart.ts",
                "last_event_time": now,
                "waiting_since": NSNull(),
            ] as [String: Any],
            "demo-gamma": [
                "project": "gamma api",
                "state": "compacting",
                "tool": "",
                "detail": "",
                "last_event_time": now,
                "waiting_since": NSNull(),
            ] as [String: Any],
        ])
        store.isConnected = true

        // Force expanded
        panelController.transitionTo(.expanded, reason: "demo")

        dbg("Demo: expanded with 3 fake sessions, will exit in 10s")

        // Exit after 10s
        DispatchQueue.main.asyncAfter(deadline: .now() + 10) {
            dbg("Demo: 10s elapsed, exiting")
            NSApp.terminate(nil)
        }
    }
}

// MARK: - Entry point

let args = CommandLine.arguments
isDebugMode = args.contains("--debug")
let demoMode = args.contains("--demo")

if isDebugMode {
    dbg("Starting MeeraIsland (debug mode, demo=\(demoMode))")
    dbg("args: \(args)")
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = AppDelegate(demoMode: demoMode)
app.delegate = delegate
app.run()
