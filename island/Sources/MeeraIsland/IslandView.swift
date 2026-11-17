import SwiftUI

// MARK: - Island View (Root)

struct IslandView: View {
    let store: SessionStore
    let displayState: DisplayState
    var onExpandRequest: () -> Void = {}
    var onCollapseRequest: () -> Void = {}
    var onDismissSession: (String) -> Void = { _ in }

    var body: some View {
        Group {
            switch displayState {
            case .idle:
                IdleBarView()
            case .peek:
                PeekBarView(store: store, onTap: onExpandRequest)
            case .expanded:
                ExpandedView(
                    store: store,
                    onToggleCollapse: onCollapseRequest,
                    onDismissSession: onDismissSession
                )
            }
        }
        .frame(
            width: widthForState,
            height: heightForState,
            alignment: .top
        )
    }

    private var widthForState: CGFloat {
        switch displayState {
        case .idle: return Theme.idleWidth
        case .peek: return Theme.peekWidth
        case .expanded: return Theme.expandedWidth
        }
    }

    private var heightForState: CGFloat {
        switch displayState {
        case .idle: return Theme.idleHeight
        case .peek: return Theme.peekHeight
        case .expanded: return Theme.expandedHeight
        }
    }
}

// MARK: - Idle Bar

struct IdleBarView: View {
    var body: some View {
        RoundedRectangle(cornerRadius: 2.5)
            .fill(Theme.panelBackground)
            .shadow(color: Theme.teal.opacity(0.3), radius: 6, y: 2)
            .frame(width: Theme.idleWidth, height: Theme.idleHeight)
    }
}

// MARK: - Peek Bar

struct PeekBarView: View {
    let store: SessionStore
    var onTap: () -> Void = {}

    var body: some View {
        let session = store.primarySession

        UnevenRoundedRectangle(
            topLeadingRadius: 0,
            bottomLeadingRadius: Theme.peekRadius,
            bottomTrailingRadius: Theme.peekRadius,
            topTrailingRadius: 0
        )
        .fill(Theme.panelBackground)
        .frame(width: Theme.peekWidth, height: Theme.peekHeight)
        .overlay {
            HStack(spacing: 8) {
                if let session {
                    MiniOrbView(state: session.state)
                    Text(session.project)
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                    Spacer()
                    if store.waitingCount > 0 {
                        Text("\(store.waitingCount)")
                            .font(.system(size: 10, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 18, height: 18)
                            .background(Circle().fill(Theme.red))
                    }
                } else {
                    MiniOrbView(state: .idle)
                    Text("MEERA")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(Theme.textMuted)
                        .tracking(2)
                    Spacer()
                }
            }
            .padding(.horizontal, 12)
        }
        .onTapGesture { onTap() }
    }
}

// MARK: - Expanded View

struct ExpandedView: View {
    let store: SessionStore
    var onToggleCollapse: () -> Void = {}
    var onDismissSession: (String) -> Void = { _ in }

    private var primarySession: SessionData? { store.primarySession }
    private var effectiveState: SessionState {
        if store.isSpeaking { return .speaking }
        return primarySession?.state ?? .idle
    }

    // Layout constants
    private let headerHeight: CGFloat = 44
    private let cardInsetH: CGFloat = 22  // left & bottom inset
    private let miniOrbColumnWidth: CGFloat = 62  // 28px orb + padding

    var body: some View {
        let hasSidebar = store.activeCount > 1
        let cardHeight = Theme.expandedHeight - headerHeight - cardInsetH

        UnevenRoundedRectangle(
            topLeadingRadius: 0,
            bottomLeadingRadius: Theme.expandedRadius,
            bottomTrailingRadius: Theme.expandedRadius,
            topTrailingRadius: 0
        )
        .fill(Theme.panelBackground)
        .overlay(alignment: .bottom) {
            // Radial tint
            RadialGradient(
                colors: [
                    Theme.stateColor(for: effectiveState).opacity(0.08),
                    .clear,
                ],
                center: .bottom,
                startRadius: 0,
                endRadius: Theme.expandedWidth * 0.4
            )
            .frame(height: 120)
            .clipShape(
                UnevenRoundedRectangle(
                    topLeadingRadius: 0,
                    bottomLeadingRadius: Theme.expandedRadius,
                    bottomTrailingRadius: Theme.expandedRadius,
                    topTrailingRadius: 0
                )
            )
        }
        .overlay(alignment: .topTrailing) {
            // Close button
            Button(action: onToggleCollapse) {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(Theme.textMuted)
                    .frame(width: 20, height: 20)
                    .background(Circle().fill(Theme.chipBackground))
            }
            .buttonStyle(.plain)
            .padding(.top, 12)
            .padding(.trailing, 16)
        }
        .overlay(alignment: .topLeading) {
            VStack(alignment: .leading, spacing: 0) {
                // Header (clickable to toggle)
                headerView
                    .frame(height: headerHeight)
                    .contentShape(Rectangle())
                    .onTapGesture { onToggleCollapse() }

                // Content area: orb + card + optional mini orb sidebar
                HStack(alignment: .top, spacing: 0) {
                    // Inner card (orb inside card, left-aligned)
                    HStack(spacing: 16) {
                        // Large orb vertically centred
                        OrbView(
                            state: effectiveState,
                            size: Theme.largeOrbSize,
                            isSpeaking: store.isSpeaking
                        )
                        .frame(width: Theme.largeOrbSize * 1.4)
                        .frame(maxHeight: .infinity)
                        .onTapGesture { onToggleCollapse() }

                        // Content
                        contentForState
                            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    }
                    .padding(16)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(
                        RoundedRectangle(cornerRadius: Theme.cardRadius)
                            .fill(Theme.cardBackground)
                            .overlay(
                                RoundedRectangle(cornerRadius: Theme.cardRadius)
                                    .stroke(Theme.cardBorder, lineWidth: 1)
                            )
                    )

                    // Mini orb sidebar
                    if hasSidebar {
                        miniOrbSidebar
                            .frame(width: miniOrbColumnWidth)
                    }
                }
                .padding(.leading, cardInsetH)
                .padding(.trailing, hasSidebar ? 10 : cardInsetH)
                .padding(.bottom, cardInsetH)
                .frame(height: cardHeight)
            }
        }
        .frame(width: Theme.expandedWidth, height: Theme.expandedHeight)
    }

    // MARK: Header

    private var headerView: some View {
        HStack {
            Text("MEERA")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(Theme.textMuted)
                .tracking(4)
            Spacer()
            if store.activeCount > 0 {
                Text("\(store.activeCount) running")
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.textMuted)
            }
            if !store.isConnected {
                Text("disconnected")
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.red)
            }
        }
        .padding(.horizontal, 20)
    }

    // MARK: Content for state

    @ViewBuilder
    private var contentForState: some View {
        if store.isSpeaking, let text = store.speakingText {
            SpeakingContentView(text: text, color: Theme.teal)
        } else if let session = primarySession {
            switch session.state {
            case .working:
                WorkingContentView(session: session)
            case .waiting:
                WaitingContentView(session: session)
            case .plan:
                PlanContentView(session: session)
            case .done:
                DoneContentView(session: session, onDismiss: {
                    onDismissSession(session.id)
                })
            case .compacting:
                CompactingContentView(session: session)
            default:
                WorkingContentView(session: session)
            }
        } else {
            IdleContentView()
        }
    }

    // MARK: Mini Orb Sidebar

    private var miniOrbSidebar: some View {
        VStack(spacing: 6) {
            let otherSessions = store.sessions.values
                .filter { $0.id != primarySession?.id }
                .sorted { $0.lastEventTime > $1.lastEventTime }
                .prefix(4)

            ForEach(Array(otherSessions), id: \.id) { session in
                MiniOrbView(state: session.state)
            }
        }
        .padding(.top, 8)
    }
}
