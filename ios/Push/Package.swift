// swift-tools-version:6.2
// The way of a push to this phone: Google's Firebase Cloud Messaging, and nothing else of Firebase.
// A package of its own, so that one file knows Firebase and its other parts are not even fetched.
import PackageDescription

let package = Package(name: "Push", platforms: [.iOS(.v17)], products: [.library(name: "Push", targets: ["Push"])], dependencies: [
    .package(url: "https://github.com/firebase/firebase-ios-sdk.git", exact: "13.3.0", traits: []),
], targets: [
    .target(name: "Push", dependencies: [.product(name: "FirebaseMessaging", package: "firebase-ios-sdk")], swiftSettings: [.swiftLanguageMode(.v5)]),
])
