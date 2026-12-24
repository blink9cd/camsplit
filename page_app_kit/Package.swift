// swift-tools-version: 6.0
// Library manifest for `PageAppCore` and `PageAppLive` at the `page_app_kit` root so a
// SwiftPM package whose own directory is named `app` can link them without colliding with
// `page_app_kit/app`'s SwiftPM package identity.
import PackageDescription

let package = Package(
  name: "PageAppKit",
  platforms: [.macOS(.v14)],
  products: [
    .library(name: "PageAppCore", targets: ["PageAppCore"]),
    .library(name: "PageAppLive", targets: ["PageAppLive"]),
    .library(name: "PageAppKit", targets: ["PageAppKit"]),
  ],
  dependencies: [
    .package(path: "../menubar_kit/swift")
  ],
  targets: [
    .target(name: "PageAppCore", path: "app/Sources/PageAppCore"),
    .target(
      name: "PageAppLive",
      dependencies: [
        "PageAppCore",
        .product(name: "MenubarKitCore", package: "swift"),
        .product(name: "MenubarKitViews", package: "swift"),
      ],
      path: "app/Sources/PageAppLive"),
    .target(name: "PageAppKit", dependencies: ["PageAppCore"]),
    .testTarget(
      name: "PageAppKitTests",
      dependencies: ["PageAppKit", "PageAppCore"]),
  ]
)
