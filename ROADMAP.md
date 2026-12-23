# Proposed roadmap

Milestones describe results to work toward, not release dates or completed work.

## Current priorities

The development version 0.7.0-dev has an Android app, an Apple app and a computer program that speak
[protocol 4](protocol/SPEC.md). None of them has been tried on real devices. The published release is
still [v0.5.0-demo](https://github.com/AdrianRipley/DropNet/releases/tag/v0.5.0-demo), plaintext and
Android only.

1. Run the [real-device tests](TESTING.md) on Android, Apple and computers, and publish failures too.
2. Install the Apple app on devices: so far it has only been built, on GitHub's Macs.
3. Obtain an external review of the [security design](docs/SECURITY_DESIGN.md) and the code.
4. Measure background operation, range and energy.
5. Obtain independent reproduction of the documented checks.

Local diagnostics should use explicit units and stay separate from simulated traffic; the simulator
validator does not validate radio measurements.

## 1. Reproducible source release

- GPL-3.0-or-later is selected; source provenance and third-party notices accompany the release.
- The released package contains the simulator, tests, specification and required regression fixtures.
- Release reports record successful local tests and the full experiment campaign.
- The private reporting channel is documented in [SECURITY.md](SECURITY.md).

The source package includes the simulator, tests and historical synthetic fixtures.
Local reproduction passes. Independent reproduction from the public repository
remains a welcome contribution; no private coordination records are required.

## 2. Compare existing approaches

Document which components can be reused. Compare neighbour discovery, delayed
forwarding, persistence, trust assumptions and Internet dependencies. Cite exact
versions and distinguish documentation from independently reproduced behaviour.

Completion means a justified choice of components and a list of unresolved questions.

## 3. Demonstrate a persistent relay on devices

A creates a message for C while only B is reachable. B stores it. A goes offline,
B restarts, and a later encounter between B and C delivers the message. The receipt
then returns to A. [TESTING.md](TESTING.md) gives the steps.

Record compatible devices, operating systems, permissions, delivery evidence,
actual transferred bytes and timing. Extend the experiment to background operation
and energy measurement. Use synthetic content.

## 4. Review the protections

Protocol 4 specifies contact verification, encryption, metadata exposure, limits
against spam and behaviour after device loss. It needs review by people outside the
project; protected personal communication requires reviewed protections.

## 5. Organize small local pilots

Once a device prototype is usable, recruit groups able to meet physically.
Document participation and pause controls, diagnostic collection and test procedures.
Separate message creation, taking by a neighbour, confirmed delivery and expiry.

Completion means repeatable reports from independent groups, including failures
and limitations, rather than download or follower counts alone.
