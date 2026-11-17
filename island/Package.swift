// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "MeeraIsland",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "MeeraIsland",
            path: "Sources/MeeraIsland"
        ),
    ]
)
