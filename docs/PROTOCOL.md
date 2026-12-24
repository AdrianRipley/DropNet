<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet protocol

The current protocol is version 4: [protocol/SPEC.md](../protocol/SPEC.md). Its shared test vectors
are in [protocol/vectors/](../protocol/vectors/README.md).

## Earlier formats

Version 4 replaces all of them and does not talk to them.

| Format | Content | Where it is described |
|---:|---|---|
| 1 | Plaintext messages with visible source and destination identifiers | `docs/PROTOCOL.md` at tag [v0.5.0-demo](https://github.com/AdrianRipley/DropNet/tree/v0.5.0-demo) |
| 2 | A compact form of format 1, still plaintext | `docs/ANDROID.md` and `simulator/SPEC.md` at the same tag |
| 3 | First encrypted messages, still with a visible destination identifier | Never released; only in the repository history |
