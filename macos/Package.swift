// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "ZeroProxyMac",
    platforms: [
        .macOS(.v14),
    ],
    products: [
        .executable(name: "ZeroProxyMac", targets: ["ZeroProxyMac"]),
    ],
    targets: [
        .executableTarget(
            name: "ZeroProxyMac",
            path: "Sources/ZeroProxyMac"
        ),
        .testTarget(
            name: "ZeroProxyMacTests",
            dependencies: ["ZeroProxyMac"],
            path: "Tests/ZeroProxyMacTests"
        ),
    ]
)
