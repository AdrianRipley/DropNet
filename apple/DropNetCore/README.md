<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNetCore

The app drives `NodeAPI` on a single serial queue and supplies its own Keychain vault.
The Linux tests use Swift Crypto and SQLite. The loopback executable is for the
[interop driver](../../protocol/interop/README.md) only. It writes unwrapped test
keys to the private temporary directory supplied by that driver.

Run from the repository root on Linux with Podman. Set `LOCK` to a shared lock
file if other builds use this machine. The second mount exposes the original
fixtures to XCTest without copying them into the package.

```sh
LOCK=${LOCK:-"$PWD/apple/DropNetCore/.build.lock"}
flock "$LOCK" nice -n 5 podman build -t localhost/dropnet-swift:s1 -f apple/Containerfile - </dev/null
swift_in_container() {
    flock "$LOCK" nice -n 5 podman run --rm --memory 3g \
        -v "$PWD/apple:/src:Z" -v "$PWD/protocol/vectors:/protocol/vectors:ro,Z" \
        -w /src/DropNetCore localhost/dropnet-swift:s1 swift "$@"
}
swift_in_container test -j 2
swift_in_container build --static-swift-stdlib -j 2 -c release --product DropNetInterop
ldd apple/DropNetCore/.build/release/DropNetInterop
flock "$LOCK" nice -n 5 python3 protocol/interop/run.py --jobs 2 swift=apple/DropNetCore/.build/release/DropNetInterop
```

The host needs Python 3 and the system SQLite library. The test suite prints
timings for a foreign envelope and two in-memory encounters. A Mac is required
to check the CryptoKit, SQLite3 and Darwin paths.
