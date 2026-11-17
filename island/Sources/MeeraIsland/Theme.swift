import SwiftUI

// MARK: - Colors

enum Theme {
    // Text
    static let textPrimary = Color(hex: 0xF2F4F8)
    static let textMuted = Color(hex: 0x8E95A3)

    // Surfaces
    static let panelBackground = Color.black
    static let cardBackground = Color(hex: 0x111317)
    static let cardBorder = Color(hex: 0x1E2129)
    static let chipBackground = Color(hex: 0x22252D)

    // Buttons
    static let buttonPrimaryText = Color(hex: 0xF4F5F7)
    static let buttonPrimaryBg = Color(hex: 0x0A0B0F)
    static let buttonSecondaryBg = Color(hex: 0x22252D)

    // State colors
    static let teal = Color(hex: 0x3FE0C8)
    static let tealDeep = Color(hex: 0x0B5A50)
    static let amber = Color(hex: 0xFFB547)
    static let amberDeep = Color(hex: 0x6E4206)
    static let blue = Color(hex: 0x7AA2FF)
    static let blueDeep = Color(hex: 0x1E3576)
    static let green = Color(hex: 0x59E39A)
    static let greenDeep = Color(hex: 0x0E5A31)
    static let violet = Color(hex: 0xB794FF)
    static let violetDeep = Color(hex: 0x3E2378)
    static let red = Color(hex: 0xFF5F57)

    // Layout
    static let idleWidth: CGFloat = 90
    static let idleHeight: CGFloat = 5
    static let peekWidth: CGFloat = 240
    static let peekHeight: CGFloat = 44
    static let expandedWidth: CGFloat = 760
    static let expandedHeight: CGFloat = 252
    static let miniOrbSize: CGFloat = 28
    static let largeOrbSize: CGFloat = 92
    static let cardRadius: CGFloat = 26
    static let peekRadius: CGFloat = 22
    static let expandedRadius: CGFloat = 44

    // Timing
    static let autoCollapseDelay: TimeInterval = 6.0
    static let peekToIdleDelay: TimeInterval = 2.0

    static func stateColor(for state: SessionState) -> Color {
        switch state {
        case .idle: return teal
        case .working: return teal
        case .waiting: return amber
        case .plan: return blue
        case .done: return green
        case .compacting: return violet
        case .speaking: return teal
        }
    }

    static func stateColorDeep(for state: SessionState) -> Color {
        switch state {
        case .idle: return tealDeep
        case .working: return tealDeep
        case .waiting: return amberDeep
        case .plan: return blueDeep
        case .done: return greenDeep
        case .compacting: return violetDeep
        case .speaking: return tealDeep
        }
    }
}

// MARK: - Hex Color Extension

extension Color {
    init(hex: UInt32, opacity: Double = 1.0) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255.0,
            green: Double((hex >> 8) & 0xFF) / 255.0,
            blue: Double(hex & 0xFF) / 255.0,
            opacity: opacity
        )
    }
}
