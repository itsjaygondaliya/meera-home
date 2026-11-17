import SwiftUI

// MARK: - Orb View

struct OrbView: View {
    let state: SessionState
    let size: CGFloat
    let isSpeaking: Bool

    @State private var breathePhase = false
    @State private var blinkPhase = false
    @State private var haloRotation: Double = 0
    @State private var eyeScanOffset: CGFloat = 0
    @State private var wiggleAngle: Double = 0
    @State private var hopOffset: CGFloat = 0
    @State private var showSparkles = false
    @State private var mouthScale: CGFloat = 0.3
    @State private var ripple1Scale: CGFloat = 1.0
    @State private var ripple1Opacity: Double = 0.0
    @State private var ripple2Scale: CGFloat = 1.0
    @State private var ripple2Opacity: Double = 0.0

    private let reduceMotion = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion

    private var mainColor: Color { Theme.stateColor(for: state) }
    private var deepColor: Color { Theme.stateColorDeep(for: state) }
    private var isLarge: Bool { size >= 60 }
    private var eyeScale: CGFloat { size / Theme.largeOrbSize }

    var body: some View {
        ZStack {
            // 1. Outer glow
            Circle()
                .fill(mainColor.opacity(0.15))
                .frame(width: size * 1.5, height: size * 1.5)
                .blur(radius: size * 0.3)

            // Speaking ripples
            if isSpeaking {
                Circle()
                    .stroke(mainColor.opacity(ripple1Opacity), lineWidth: 1.5)
                    .frame(width: size * ripple1Scale, height: size * ripple1Scale)
                Circle()
                    .stroke(mainColor.opacity(ripple2Opacity), lineWidth: 1.0)
                    .frame(width: size * ripple2Scale, height: size * ripple2Scale)
            }

            // 2. Base sphere
            Circle()
                .fill(
                    RadialGradient(
                        colors: [
                            .white.opacity(0.4),
                            mainColor.opacity(0.8),
                            mainColor,
                            deepColor,
                        ],
                        center: UnitPoint(x: 0.34, y: 0.28),
                        startRadius: size * 0.05,
                        endRadius: size * 0.55
                    )
                )
                .frame(width: size, height: size)

            // 3. Glossy highlight
            Ellipse()
                .fill(
                    LinearGradient(
                        colors: [.white.opacity(0.35), .clear],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                )
                .frame(width: size * 0.45, height: size * 0.25)
                .offset(x: -size * 0.05, y: -size * 0.2)
                .rotationEffect(.degrees(-20))

            // 4. Halo ring
            Circle()
                .trim(from: 0, to: 0.75)
                .stroke(mainColor.opacity(0.3), lineWidth: 2)
                .frame(width: size * 1.15, height: size * 1.15)
                .rotationEffect(.degrees(haloRotation))

            // 5. Face
            faceView
                .offset(y: size * 0.02)
        }
        .scaleEffect(breathePhase ? 1.035 : 1.0)
        .offset(y: breathePhase ? -3 : 0)
        .offset(y: hopOffset)
        .rotationEffect(.degrees(wiggleAngle))
        .frame(width: size * 1.6, height: size * 1.6)
        .onAppear { startAnimations() }
        .onChange(of: state) { startStateAnimations() }
        .onChange(of: isSpeaking) { startSpeakingAnimations() }
    }

    // MARK: - Face

    @ViewBuilder
    private var faceView: some View {
        let eyeW = 9 * eyeScale
        let eyeH = 12 * eyeScale
        let eyeSpacing = 16 * eyeScale
        let eyeRadius = 3 * eyeScale

        ZStack {
            // Eyes
            switch state {
            case .done:
                // Happy arc eyes ^^
                HStack(spacing: eyeSpacing) {
                    happyEye(width: eyeW, scale: eyeScale)
                    happyEye(width: eyeW, scale: eyeScale)
                }
            case .compacting:
                // Sleepy line eyes
                HStack(spacing: eyeSpacing) {
                    RoundedRectangle(cornerRadius: 1)
                        .fill(Theme.panelBackground)
                        .frame(width: eyeW, height: 2 * eyeScale)
                    RoundedRectangle(cornerRadius: 1)
                        .fill(Theme.panelBackground)
                        .frame(width: eyeW, height: 2 * eyeScale)
                }
            default:
                // Normal eyes
                HStack(spacing: eyeSpacing) {
                    RoundedRectangle(cornerRadius: eyeRadius)
                        .fill(Theme.panelBackground)
                        .frame(width: eyeW, height: eyeH * (blinkPhase ? 0.1 : 1.0))
                    RoundedRectangle(cornerRadius: eyeRadius)
                        .fill(Theme.panelBackground)
                        .frame(width: eyeW, height: eyeH * (blinkPhase ? 0.1 : 1.0))
                }
                .offset(x: state == .working ? eyeScanOffset : 0)
            }

            // Speaking mouth
            if isSpeaking && isLarge {
                Ellipse()
                    .fill(Theme.panelBackground)
                    .frame(width: 8 * eyeScale, height: 6 * eyeScale * mouthScale)
                    .offset(y: eyeH + 4 * eyeScale)
            }

            // Waiting badge
            if state == .waiting {
                Text("!")
                    .font(.system(size: 10 * eyeScale, weight: .heavy))
                    .foregroundStyle(.white)
                    .padding(3 * eyeScale)
                    .background(Circle().fill(Theme.red))
                    .offset(x: size * 0.3, y: -size * 0.3)
            }

            // Done sparkles
            if state == .done && showSparkles {
                sparkleView
            }
        }
    }

    private func happyEye(width: CGFloat, scale: CGFloat) -> some View {
        Path { path in
            path.move(to: CGPoint(x: 0, y: 4 * scale))
            path.addQuadCurve(
                to: CGPoint(x: width, y: 4 * scale),
                control: CGPoint(x: width / 2, y: -4 * scale)
            )
        }
        .stroke(Theme.panelBackground, lineWidth: 2.5 * scale)
        .frame(width: width, height: 8 * scale)
    }

    @ViewBuilder
    private var sparkleView: some View {
        let offsets: [(CGFloat, CGFloat)] = [
            (-size * 0.35, -size * 0.3),
            (size * 0.38, -size * 0.25),
            (size * 0.1, -size * 0.42),
        ]
        ForEach(0..<3, id: \.self) { i in
            starShape
                .fill(.white)
                .frame(width: 6 * eyeScale, height: 6 * eyeScale)
                .offset(x: offsets[i].0, y: offsets[i].1)
                .opacity(showSparkles ? 1 : 0)
                .scaleEffect(showSparkles ? 1 : 0.3)
        }
    }

    private var starShape: some Shape {
        StarShape()
    }

    // MARK: - Animations

    private func startAnimations() {
        // Breathe
        if !reduceMotion {
            withAnimation(.easeInOut(duration: 3.6).repeatForever(autoreverses: true)) {
                breathePhase = true
            }
        }

        // Halo rotation
        if !reduceMotion {
            withAnimation(.linear(duration: 7).repeatForever(autoreverses: false)) {
                haloRotation = 360
            }
        }

        // Blink loop
        startBlinkLoop()

        // State-specific
        startStateAnimations()
        if isSpeaking { startSpeakingAnimations() }
    }

    private func startBlinkLoop() {
        let interval = Double.random(in: 3.0...5.0)
        Task {
            try? await Task.sleep(for: .seconds(interval))
            guard !Task.isCancelled else { return }
            withAnimation(.easeInOut(duration: 0.12)) { blinkPhase = true }
            try? await Task.sleep(for: .seconds(0.12))
            withAnimation(.easeInOut(duration: 0.12)) { blinkPhase = false }
            startBlinkLoop()
        }
    }

    private func startStateAnimations() {
        // Reset
        eyeScanOffset = 0
        wiggleAngle = 0
        hopOffset = 0
        showSparkles = false

        guard !reduceMotion else { return }

        switch state {
        case .working:
            withAnimation(.easeInOut(duration: 1.5).repeatForever(autoreverses: true)) {
                eyeScanOffset = 7 * eyeScale
            }
        case .waiting:
            withAnimation(.easeInOut(duration: 0.3).repeatForever(autoreverses: true)) {
                wiggleAngle = 6
            }
        case .done:
            withAnimation(.spring(response: 0.4, dampingFraction: 0.4)) {
                hopOffset = -12
            }
            Task {
                try? await Task.sleep(for: .seconds(0.2))
                withAnimation(.spring(response: 0.3, dampingFraction: 0.5)) {
                    hopOffset = 0
                }
            }
            withAnimation(.easeIn(duration: 0.4).delay(0.3)) {
                showSparkles = true
            }
        default:
            break
        }
    }

    private func startSpeakingAnimations() {
        guard isSpeaking, !reduceMotion else {
            ripple1Scale = 1.0
            ripple1Opacity = 0.0
            ripple2Scale = 1.0
            ripple2Opacity = 0.0
            mouthScale = 0.3
            return
        }

        // Mouth oscillation
        withAnimation(.easeInOut(duration: 0.25).repeatForever(autoreverses: true)) {
            mouthScale = 1.0
        }

        // Ripple 1
        ripple1Scale = 1.0
        ripple1Opacity = 0.4
        withAnimation(.easeOut(duration: 1.8).repeatForever(autoreverses: false)) {
            ripple1Scale = 2.0
            ripple1Opacity = 0.0
        }

        // Ripple 2 (delayed)
        Task {
            try? await Task.sleep(for: .seconds(0.6))
            ripple2Scale = 1.0
            ripple2Opacity = 0.3
            withAnimation(.easeOut(duration: 1.8).repeatForever(autoreverses: false)) {
                ripple2Scale = 2.0
                ripple2Opacity = 0.0
            }
        }
    }
}

// MARK: - Star Shape

struct StarShape: Shape {
    func path(in rect: CGRect) -> Path {
        let center = CGPoint(x: rect.midX, y: rect.midY)
        let outerRadius = min(rect.width, rect.height) / 2
        let innerRadius = outerRadius * 0.4
        var path = Path()
        for i in 0..<8 {
            let angle = Double(i) * .pi / 4 - .pi / 2
            let radius = i.isMultiple(of: 2) ? outerRadius : innerRadius
            let point = CGPoint(
                x: center.x + CGFloat(cos(angle)) * radius,
                y: center.y + CGFloat(sin(angle)) * radius
            )
            if i == 0 { path.move(to: point) }
            else { path.addLine(to: point) }
        }
        path.closeSubpath()
        return path
    }
}

// MARK: - Waveform View

struct WaveformView: View {
    let barCount: Int
    let color: Color
    let height: CGFloat

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1.0 / 15.0)) { timeline in
            HStack(spacing: 2) {
                let time = timeline.date.timeIntervalSinceReferenceDate
                ForEach(0..<barCount, id: \.self) { i in
                    let h = barHeight(index: i, time: time)
                    RoundedRectangle(cornerRadius: 1.5)
                        .fill(color)
                        .frame(width: 3, height: h)
                }
            }
        }
        .frame(height: height)
    }

    private func barHeight(index: Int, time: Double) -> CGFloat {
        let phase = Double(index) * 0.7 + time * 4.5
        let raw = (sin(phase) + sin(phase * 1.7 + 0.3)) / 2.0
        let normalized = (raw + 1.0) / 2.0 // 0...1
        return max(3, normalized * height)
    }
}

// MARK: - Mini Orb

struct MiniOrbView: View {
    let state: SessionState

    private var mainColor: Color { Theme.stateColor(for: state) }
    private var deepColor: Color { Theme.stateColorDeep(for: state) }

    var body: some View {
        ZStack {
            Circle()
                .fill(
                    RadialGradient(
                        colors: [
                            .white.opacity(0.3),
                            mainColor.opacity(0.8),
                            mainColor,
                            deepColor,
                        ],
                        center: UnitPoint(x: 0.34, y: 0.28),
                        startRadius: 1,
                        endRadius: Theme.miniOrbSize * 0.55
                    )
                )
                .frame(width: Theme.miniOrbSize, height: Theme.miniOrbSize)

            // Mini eyes
            HStack(spacing: 5) {
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(Theme.panelBackground)
                    .frame(width: 3, height: 4)
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(Theme.panelBackground)
                    .frame(width: 3, height: 4)
            }
        }
        .frame(width: Theme.miniOrbSize + 8, height: Theme.miniOrbSize + 8)
    }
}
