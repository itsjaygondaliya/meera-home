import SwiftUI

// MARK: - Working Content

struct WorkingContentView: View {
    let session: SessionData

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(session.project)
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(Theme.textPrimary)
            Text("Claude Code is working")
                .font(.system(size: 14))
                .foregroundStyle(Theme.textMuted)

            if !session.tool.isEmpty || !session.detail.isEmpty {
                toolChip(tool: session.tool, detail: session.detail)
            }

            // Shimmer line
            ShimmerLine()
        }
    }
}

// MARK: - Speaking Content

struct SpeakingContentView: View {
    let text: String
    let color: Color

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(text)
                .font(.system(size: 24, weight: .semibold))
                .foregroundStyle(Theme.textPrimary)
                .lineLimit(3)
                .minimumScaleFactor(0.7)

            WaveformView(barCount: 36, color: color, height: 24)
        }
    }
}

// MARK: - Waiting Content

struct WaitingContentView: View {
    let session: SessionData

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(session.project)
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(Theme.textPrimary)
            Text("wants to run a command")
                .font(.system(size: 14))
                .foregroundStyle(Theme.textMuted)

            if !session.detail.isEmpty {
                toolChip(tool: "", detail: session.detail)
            }

            HStack(spacing: 8) {
                pillButton("Deny", style: .secondary)
                pillButton("Always allow", style: .secondary)
                pillButton("Allow", style: .primary)
            }
        }
    }
}

// MARK: - Plan Content

struct PlanContentView: View {
    let session: SessionData

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(session.project)
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(Theme.textPrimary)
            Text("has a plan ready")
                .font(.system(size: 14))
                .foregroundStyle(Theme.textMuted)

            pillButton("Approve [Y]", style: .primary)
        }
    }
}

// MARK: - Done Content

struct DoneContentView: View {
    let session: SessionData
    var onDismiss: () -> Void = {}

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(session.project)
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(Theme.textPrimary)
            Text("Claude Code finished")
                .font(.system(size: 14))
                .foregroundStyle(Theme.textMuted)

            HStack(spacing: 8) {
                pillButton("Open in VS Code", style: .secondary)
                Button(action: onDismiss) {
                    Text("OK")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Theme.buttonPrimaryText)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 7)
                        .background(
                            RoundedRectangle(cornerRadius: 16)
                                .fill(Theme.buttonPrimaryBg)
                        )
                }
                .buttonStyle(.plain)
            }
        }
    }
}

// MARK: - Compacting Content

struct CompactingContentView: View {
    let session: SessionData

    @State private var progress: CGFloat = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(session.project)
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(Theme.textPrimary)
            Text("is compacting its memory")
                .font(.system(size: 14))
                .foregroundStyle(Theme.textMuted)

            // Indeterminate progress bar
            GeometryReader { geo in
                let barWidth = geo.size.width * 0.3
                RoundedRectangle(cornerRadius: 2)
                    .fill(Theme.violet)
                    .frame(width: barWidth, height: 4)
                    .offset(x: progress * (geo.size.width - barWidth))
            }
            .frame(height: 4)
            .background(Theme.chipBackground.clipShape(RoundedRectangle(cornerRadius: 2)))
            .onAppear {
                withAnimation(.easeInOut(duration: 1.2).repeatForever(autoreverses: true)) {
                    progress = 1.0
                }
            }
        }
    }
}

// MARK: - Idle Content (no session)

struct IdleContentView: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("No active sessions")
                .font(.system(size: 14))
                .foregroundStyle(Theme.textMuted)
        }
    }
}

// MARK: - Shared Components

func toolChip(tool: String, detail: String) -> some View {
    let text = [tool, detail].filter { !$0.isEmpty }.joined(separator: ": ")
    return Text(text)
        .font(.system(size: 12, design: .monospaced))
        .foregroundStyle(Theme.textMuted)
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(Theme.chipBackground.clipShape(RoundedRectangle(cornerRadius: 8)))
}

enum ButtonStyle {
    case primary, secondary
}

func pillButton(_ label: String, style: ButtonStyle) -> some View {
    Text(label)
        .font(.system(size: 12, weight: .medium))
        .foregroundStyle(style == .primary ? Theme.buttonPrimaryText : Theme.textMuted)
        .padding(.horizontal, 14)
        .padding(.vertical, 7)
        .background(
            RoundedRectangle(cornerRadius: 16)
                .fill(style == .primary ? Theme.buttonPrimaryBg : Theme.buttonSecondaryBg)
        )
}

// MARK: - Shimmer Line

struct ShimmerLine: View {
    @State private var shimmerOffset: CGFloat = -1

    var body: some View {
        GeometryReader { geo in
            RoundedRectangle(cornerRadius: 2)
                .fill(Theme.chipBackground)
                .overlay(
                    LinearGradient(
                        colors: [.clear, Theme.textMuted.opacity(0.15), .clear],
                        startPoint: .leading,
                        endPoint: .trailing
                    )
                    .offset(x: shimmerOffset * geo.size.width)
                )
                .clipShape(RoundedRectangle(cornerRadius: 2))
        }
        .frame(height: 4)
        .onAppear {
            withAnimation(.linear(duration: 2.0).repeatForever(autoreverses: false)) {
                shimmerOffset = 2
            }
        }
    }
}
