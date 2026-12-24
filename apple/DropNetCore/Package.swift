// swift-tools-version: 6.0
// SPDX-License-Identifier: GPL-3.0-or-later
import PackageDescription

let package = Package(
    name: "DropNetCore",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "DropNetCore", targets: ["DropNetCore", "DropNetLinks"])],
    dependencies: [
        // CryptoKit for Linux, where the core is tested; on Apple systems the app uses CryptoKit itself.
        .package(url: "https://github.com/apple/swift-crypto.git", exact: "5.4.0"),
    ],
    targets: [
        .systemLibrary(name: "CSQLite", pkgConfig: "sqlite3", providers: [.apt(["libsqlite3-dev"])]),
        .executableTarget(name: "DropNetInterop", dependencies: ["DropNetCore"]),
        // The node: identity, envelopes, encounters, store.
        .target(name: "DropNetCore", dependencies: [
            .product(name: "Crypto", package: "swift-crypto", condition: .when(platforms: [.linux])),
            .target(name: "CSQLite", condition: .when(platforms: [.linux])),
        ]),
        // What the links of the app need and can be tested without a radio: splitting of frames, pauses, order.
        .target(name: "DropNetLinks", dependencies: ["DropNetCore"]),
        .testTarget(name: "DropNetCoreTests", dependencies: ["DropNetCore"]),
        .testTarget(name: "DropNetLinksTests", dependencies: ["DropNetLinks"]),
    ],
    swiftLanguageModes: [.v5]
)
