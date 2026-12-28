<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet protocol

The current protocol is [version 4](../protocol/SPEC.md). Its shared test vectors
are in [protocol/vectors/](../protocol/vectors/README.md). The [interop runner](../protocol/interop/README.md)
also checks whole nodes on loopback. The `1` in a `dropnet:1:` contact code versions the code only.
Network links require a version 4 HELLO. Exchange files start with `DropNet4`.
There is no fallback to plaintext.

The [C carrier](../carrier/README.md) implements the public checks and forwarding
rules. It has no contact codes or private message processing. The
[architecture](ARCHITECTURE.md) describes the limits each program uses.

## Earlier formats

Version 4 replaces all of them and does not talk to them.

| Format | Content | Where it is described |
|---:|---|---|
| 1 | Plaintext messages with visible source and destination identifiers | `docs/PROTOCOL.md` at tag [v0.5.0-demo](https://github.com/AdrianRipley/DropNet/tree/v0.5.0-demo) |
| 2 | A compact form of format 1, still plaintext | `docs/ANDROID.md` and `simulator/SPEC.md` at the same tag |
| 3 | Encrypted messages with a visible destination identifier | `docs/PROTOCOL.md` in the 0.6.0-dev history |
