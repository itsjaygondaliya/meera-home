import AppKit
import SwiftUI

// MARK: - Display State

enum DisplayState: String {
    case idle, peek, expanded
}

// MARK: - Non-activating panel (never steals focus)

final class MeeraPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

// MARK: - Hosting view that accepts first-mouse clicks without activating the app

final class ClickThroughHostingView<Content: View>: NSHostingView<Content> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

// MARK: - Panel Controller

@MainActor
final class PanelController {
    let store: SessionStore
    private var panel: MeeraPanel!
    private var hostingView: ClickThroughHostingView<IslandView>!
    private(set) var displayState: DisplayState = .idle

    private var mouseMonitor: Any?
    private var mouseDownMonitor: Any?
    private var collapseTimer: Timer?
    private var peekTimer: Timer?
    private var isMouseOverPanel = false

    // Hot zone at top center for idle→peek
    private let hotZoneWidth: CGFloat = 300
    private let hotZoneHeight: CGFloat = 8

    private let reduceMotion: Bool

    init(store: SessionStore) {
        self.store = store
        self.reduceMotion = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        setupPanel()
        setupObservation()
    }

    // MARK: - Panel setup

    private func setupPanel() {
        guard let screen = NSScreen.main else {
            dbg("ERROR: No main screen found")
            return
        }

        let screenFrame = screen.frame
        let visibleFrame = screen.visibleFrame
        dbg("Screen frame: \(screenFrame) visibleFrame: \(visibleFrame)")

        let size = sizeForState(.idle)
        let x = screenFrame.midX - size.width / 2
        let y = screenFrame.maxY - size.height
        let panelRect = NSRect(x: x, y: y, width: size.width, height: size.height)

        panel = MeeraPanel(
            contentRect: panelRect,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.level = .statusBar
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.isFloatingPanel = true
        panel.hasShadow = false
        panel.isMovableByWindowBackground = false
        panel.alphaValue = 1.0

        hostingView = ClickThroughHostingView(rootView: makeIslandView(state: .idle))

        // Ensure the hosting view fills the panel and resizes with it
        hostingView.autoresizingMask = [.width, .height]
        panel.contentView = hostingView

        panel.ignoresMouseEvents = true
        panel.orderFrontRegardless()

        logPanelState("setupPanel")

        // Install global mouse monitor for hot zone detection
        installHotZoneMonitor()
    }

    private func logPanelState(_ context: String) {
        guard isDebugMode else { return }
        dbg("\(context): state=\(displayState.rawValue) "
          + "frame=\(panel.frame) "
          + "visible=\(panel.isVisible) "
          + "alpha=\(panel.alphaValue) "
          + "level=\(panel.level.rawValue) "
          + "ignoresMouse=\(panel.ignoresMouseEvents) "
          + "hostingFrame=\(hostingView.frame)")
    }

    private func sizeForState(_ state: DisplayState) -> NSSize {
        switch state {
        case .idle: return NSSize(width: Theme.idleWidth, height: Theme.idleHeight)
        case .peek: return NSSize(width: Theme.peekWidth, height: Theme.peekHeight)
        case .expanded: return NSSize(width: Theme.expandedWidth, height: Theme.expandedHeight)
        }
    }

    // MARK: - View factory

    private func makeIslandView(state: DisplayState) -> IslandView {
        IslandView(
            store: store,
            displayState: state,
            onExpandRequest: { [weak self] in self?.transitionTo(.expanded, reason: "user-tap") },
            onCollapseRequest: { [weak self] in self?.transitionTo(.peek, reason: "user-close") },
            onDismissSession: { [weak self] sessionID in
                self?.store.markSeen(sessionID)
                dbg("session \(sessionID) marked seen")
                self?.scheduleCollapse(reason: "session-dismissed")
            }
        )
    }

    // MARK: - State transitions

    func transitionTo(_ newState: DisplayState, reason: String = "unknown") {
        guard newState != displayState else { return }
        dbg("transition: \(displayState.rawValue) → \(newState.rawValue) (reason: \(reason))")
        displayState = newState

        collapseTimer?.invalidate()
        collapseTimer = nil
        peekTimer?.invalidate()
        peekTimer = nil

        // Update view
        hostingView.rootView = makeIslandView(state: newState)

        // Compute target frame: top-center of full screen (not visibleFrame)
        let targetSize = sizeForState(newState)
        guard let screen = NSScreen.main else { return }
        let screenFrame = screen.frame
        let targetX = screenFrame.midX - targetSize.width / 2
        let targetY = screenFrame.maxY - targetSize.height
        let targetFrame = NSRect(x: targetX, y: targetY, width: targetSize.width, height: targetSize.height)

        dbg("targetFrame: \(targetFrame)")

        panel.setFrame(targetFrame, display: true)

        // Update interactivity
        switch newState {
        case .idle:
            panel.ignoresMouseEvents = true
            removeMouseMonitor()
            removeMouseDownMonitor()
            removeLocalKeyMonitor()
            installHotZoneMonitor()
        case .peek, .expanded:
            panel.ignoresMouseEvents = false
            removeHotZoneMonitor()
            installMouseMonitor()
            installMouseDownMonitor()
            installLocalKeyMonitor()
        }

        logPanelState("afterTransition")
    }

    // MARK: - Auto-expand / collapse from store changes

    private var observationTask: Task<Void, Never>?

    private func setupObservation() {
        observationTask = Task { [weak self] in
            var previousShouldExpand = false
            var previousSpeaking = false
            var previousConnected = false
            var previousHasWaiting = false
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(200))
                guard let s = self else { return }

                let shouldExpand = s.store.shouldAutoExpand
                let speaking = s.store.isSpeaking
                let connected = s.store.isConnected
                let hasWaiting = s.store.hasWaiting

                // On reconnect, re-apply state from store
                if connected && !previousConnected {
                    dbg("SSE reconnected, sessions=\(s.store.activeCount) shouldExpand=\(shouldExpand)")
                    if shouldExpand {
                        s.transitionTo(.expanded, reason: "reconnect-speaking")
                    } else if hasWaiting {
                        s.transitionTo(.peek, reason: "reconnect-waiting")
                    }
                }

                // Only auto-collapse from non-idle if disconnected AND we were previously connected
                if !connected && previousConnected && s.displayState != .idle {
                    dbg("SSE disconnected, collapsing to idle")
                    s.transitionTo(.idle, reason: "disconnected")
                    previousConnected = connected
                    previousShouldExpand = shouldExpand
                    previousSpeaking = speaking
                    previousHasWaiting = hasWaiting
                    continue
                }

                // Speech started → expand
                if shouldExpand && !previousShouldExpand {
                    s.transitionTo(.expanded, reason: "speech-start")
                }

                // Speech ended → schedule collapse
                if !speaking && previousSpeaking && !s.isMouseOverPanel {
                    dbg("speech ended, scheduling collapse")
                    s.scheduleCollapse(reason: "speech-end")
                }

                // New waiting session appeared → peek (only if currently idle)
                if hasWaiting && !previousHasWaiting && s.displayState == .idle {
                    s.transitionTo(.peek, reason: "new-waiting")
                }

                // All waiting sessions cleared while at peek → idle
                if !hasWaiting && previousHasWaiting && s.displayState == .peek && !s.isMouseOverPanel {
                    s.schedulePeekToIdle(reason: "waiting-cleared")
                }

                previousConnected = connected
                previousShouldExpand = shouldExpand
                previousSpeaking = speaking
                previousHasWaiting = hasWaiting
            }
        }
    }

    // MARK: - Collapse scheduling

    private func scheduleCollapse(reason: String = "auto") {
        collapseTimer?.invalidate()
        collapseTimer = Timer.scheduledTimer(withTimeInterval: Theme.autoCollapseDelay, repeats: false) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self, !self.isMouseOverPanel, !self.store.shouldAutoExpand else { return }
                if self.store.hasWaiting {
                    self.transitionTo(.peek, reason: "collapse-to-peek(\(reason))")
                } else {
                    self.transitionTo(.peek, reason: "collapse(\(reason))")
                    self.schedulePeekToIdle(reason: reason)
                }
            }
        }
    }

    private func schedulePeekToIdle(reason: String = "auto") {
        peekTimer?.invalidate()
        peekTimer = Timer.scheduledTimer(withTimeInterval: Theme.peekToIdleDelay, repeats: false) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self, !self.isMouseOverPanel, !self.store.shouldAutoExpand else { return }
                // Stay at peek if there are waiting sessions
                if self.store.hasWaiting { return }
                self.transitionTo(.idle, reason: "peek-timeout(\(reason))")
            }
        }
    }

    // MARK: - Mouse tracking

    private var hotZoneMonitor: Any?

    private func installHotZoneMonitor() {
        removeHotZoneMonitor()
        hotZoneMonitor = NSEvent.addGlobalMonitorForEvents(matching: .mouseMoved) { [weak self] event in
            Task { @MainActor [weak self] in
                guard let self, self.displayState == .idle else { return }
                guard let screen = NSScreen.main else { return }
                let loc = NSEvent.mouseLocation
                let screenFrame = screen.frame
                let hotZone = NSRect(
                    x: screenFrame.midX - self.hotZoneWidth / 2,
                    y: screenFrame.maxY - self.hotZoneHeight,
                    width: self.hotZoneWidth,
                    height: self.hotZoneHeight
                )
                if hotZone.contains(loc) {
                    self.transitionTo(.peek, reason: "hot-zone-hover")
                }
            }
        }
    }

    private func removeHotZoneMonitor() {
        if let monitor = hotZoneMonitor {
            NSEvent.removeMonitor(monitor)
            hotZoneMonitor = nil
        }
    }

    private func installMouseMonitor() {
        removeMouseMonitor()
        mouseMonitor = NSEvent.addGlobalMonitorForEvents(matching: .mouseMoved) { [weak self] event in
            Task { @MainActor [weak self] in
                guard let self else { return }
                let loc = NSEvent.mouseLocation
                let panelFrame = self.panel.frame
                // Slightly expanded hit area
                let expandedFrame = panelFrame.insetBy(dx: -20, dy: -10)
                let wasOver = self.isMouseOverPanel
                self.isMouseOverPanel = expandedFrame.contains(loc)

                if wasOver && !self.isMouseOverPanel {
                    // Mouse left
                    if self.displayState == .peek && !self.store.hasWaiting {
                        self.schedulePeekToIdle(reason: "mouse-left")
                    } else if self.displayState == .expanded && !self.store.shouldAutoExpand {
                        self.scheduleCollapse(reason: "mouse-left")
                    }
                } else if !wasOver && self.isMouseOverPanel {
                    // Mouse entered — cancel any pending collapse
                    self.collapseTimer?.invalidate()
                    self.collapseTimer = nil
                    self.peekTimer?.invalidate()
                    self.peekTimer = nil
                }
            }
        }
    }

    private func removeMouseMonitor() {
        if let monitor = mouseMonitor {
            NSEvent.removeMonitor(monitor)
            mouseMonitor = nil
        }
    }

    // MARK: - Click outside monitor

    private func installMouseDownMonitor() {
        removeMouseDownMonitor()
        mouseDownMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] event in
            Task { @MainActor [weak self] in
                guard let self, self.displayState != .idle else { return }
                let loc = NSEvent.mouseLocation
                let panelFrame = self.panel.frame
                if !panelFrame.contains(loc) {
                    // Click outside panel → collapse
                    if self.store.hasWaiting {
                        self.transitionTo(.peek, reason: "click-outside")
                    } else {
                        self.transitionTo(.idle, reason: "click-outside")
                    }
                }
            }
        }
    }

    private func removeMouseDownMonitor() {
        if let monitor = mouseDownMonitor {
            NSEvent.removeMonitor(monitor)
            mouseDownMonitor = nil
        }
    }

    // MARK: - Local key monitor (Esc)

    private var localKeyMonitor: Any?

    private func installLocalKeyMonitor() {
        removeLocalKeyMonitor()
        // Use global key monitor since panel is non-activating
        localKeyMonitor = NSEvent.addGlobalMonitorForEvents(matching: .keyDown) { [weak self] event in
            Task { @MainActor [weak self] in
                guard let self else { return }
                if event.keyCode == 53 /* Esc */ && self.isMouseOverPanel {
                    if self.store.hasWaiting {
                        self.transitionTo(.peek, reason: "esc-key")
                    } else {
                        self.transitionTo(.idle, reason: "esc-key")
                    }
                }
            }
        }
    }

    private func removeLocalKeyMonitor() {
        if let monitor = localKeyMonitor {
            NSEvent.removeMonitor(monitor)
            localKeyMonitor = nil
        }
    }

    // MARK: - External collapse (SIGUSR1)

    func collapseToIdle() {
        transitionTo(.idle, reason: "sigusr1-hide")
    }
}
