// swift-tools-version:5.9
// The rules of the alarm (ios/Crew) and the station's proxy (ios/App/Station) without a phone, on Linux and macOS.
// `node ios/scripts/ci.mjs` runs both. Not part of the app.
import PackageDescription

let package = Package(name: "Checks", platforms: [.macOS(.v13)], dependencies: [
    .package(url: "https://github.com/apple/swift-crypto.git", exact: "3.15.1"),
], targets: [
    .target(name: "Crew", dependencies: [.product(name: "Crypto", package: "swift-crypto", condition: .when(platforms: [.linux]))]),
    .executableTarget(name: "StationCheck", exclude: ["session.mjs"]),
    .testTarget(name: "CrewTests", dependencies: ["Crew"]),
])
