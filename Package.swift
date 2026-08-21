// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "MovieBar",
    defaultLocalization: "en",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "MovieBar",
            path: "Sources/MovieBar",
            resources: [
                .process("Resources")
            ]
        ),
    ]
)
