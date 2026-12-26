let package = Package(
  dependencies: [
    .package(url: "https://example.com/lib.git", from: "1.2.3"), // ruleid: swift-package-floating-version
    .package(url: "https://example.com/exact.git", exact: "1.2.3")
  ]
)
