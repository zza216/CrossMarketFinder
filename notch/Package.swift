// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "CrossMarketNotch",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "CrossMarketNotch", path: "Sources/CrossMarketNotch")
    ]
)
