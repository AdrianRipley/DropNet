# DropNet

DropNet sends encrypted text messages from device to device, without Internet, server or account. When two
devices meet, over Bluetooth, a local network or a file, they pass on what the other lacks, including other
people's messages, which they cannot read. A message can take hours or days, and may never arrive.

> **Test version 0.7.0-dev: unreleased and awaiting independent security review.**

**It may help** people who meet or cross paths and can wait: a neighbourhood, a campus, a group in a place
with poor or no coverage, or where the Internet is down for days, or anyone who wants to study or test this
kind of network.
**It is not for** emergencies, urgent or sensitive messages, anonymity, or reaching someone when no chain
of devices moves between you.

## Why it exists

DropNet aims to be a decentralised network of people who lend their devices to carry each other's messages.
Nobody owns it and nobody stands above the others: it rests on trust and mutual help, and its code is open to
everyone. Two ideas guide it:

- **No centre to block.** Messages do not cross the Internet, and there is no server, company or provider in
  the middle that could be told to stop them. Copies wait on many devices: when one goes quiet, others may
  still carry a copy.
- **For when the Internet is off.** A storm or a disaster can break it, and somebody can switch it off on
  purpose. People still meet, and messages can move with them. This suits news that can wait, such as "we are
  all fine here", never a call for help.

In a [simulation](simulator/PARTICIPATION_STUDY.md) with 400 participants, about 34% of messages arrived
within three days when nobody carried for others. When everybody carried, more than 99% arrived.
Results depend on movement, participation, load and how often devices can exchange data.

**None of this means that nothing can stop it.** Bluetooth can be jammed, devices can be taken or switched
off, a carrier can throw copies away, a store can refuse the app, and anyone nearby can see that a device takes
part. Nearby observers can also recognise copies of the same envelope. See
[what DropNet does not protect against](docs/THREAT_MODEL.md#explicitly-absent-protections).

## Versions

All 0.7.0-dev programs speak [protocol 4](protocol/SPEC.md). To write to someone, add and verify their code.
They must also add and verify yours to see the message while a copy is still available.

| Version | Guide |
|---|---|
| Android 8 or later (Bluetooth and files) | [docs/ANDROID.md](docs/ANDROID.md) |
| iPhone, iPad and Mac | [apple/README.md](apple/README.md) |
| Computer and Raspberry Pi: Linux, macOS, Windows | [node/README.md](node/README.md) |
| Windows and Linux, one program without Python | [Windows and Linux executable](node/README.md#windows-and-linux-executable) |
| Linux carrier only, one file for Python 3.11+ | [Standalone carrier](node/README.md#standalone-carrier) |

How to use them, for everyone: [user guide](docs/GUIDE.md).

The published release is still
[v0.5.0-demo](https://github.com/AdrianRipley/DropNet/releases/tag/v0.5.0-demo): **plaintext messages,
Android only**, and it cannot talk to 0.7.0-dev.

## What is checked and what is not

| Level | What it covers |
|---|---|
| Tests of this code on a computer | the protocol against [shared vectors](protocol/vectors/README.md), rules of the implementations, the local page |
| Simulated radio | the real Android app and the real computer node exchanging messages and receipts over virtual Bluetooth, also cut and resumed ([testbed](testbed/README.md)); one emulator with Android 15 only |
| Whole nodes together | nodes over TCP on one computer ([interop](protocol/interop/README.md)) |
| Simulator | networks of up to 400 simulated participants under different forwarding policies, without radio or encryption ([network design](simulator/NETWORK_DESIGN_STUDY.md), [participation](simulator/PARTICIPATION_STUDY.md)) |
| [Device test plan](TESTING.md) | discovery, range, battery, background and screen-off operation require separate measurements |

In the [load study](simulator/NETWORK_DESIGN_STUDY.md), 60 simulated participants each wrote 25 short
messages a day. About 97% arrived within three days. This figure describes that workload and model only.

To repeat the checks, from the repository root:

```sh
# Computer program (Python 3.11+, install dependencies as in node/README.md)
(cd node && python3 -m unittest discover -s tests)
# Interop runner and Python-to-Python scenarios on loopback
python3 -m unittest discover -s protocol/interop
python3 protocol/interop/run.py python='python3 node/scripts/interop_node.py'
# Android core and app (JDK 17, Android SDK)
(cd android && sh gradlew :core:test :app:assembleDebug)
# Apple core (Swift toolchain)
(cd apple/DropNetCore && swift test)
# Simulator
(cd simulator && python3 -m unittest discover -s tests)
```

## Take part

The most useful help now is [testing on real devices](TESTING.md) and reviewing the
[security design](docs/SECURITY_DESIGN.md) and [threat model](docs/THREAT_MODEL.md). Failed attempts and
unclear instructions are useful reports too. See the [contribution guide](CONTRIBUTING.md),
[roadmap](ROADMAP.md), [manifesto](MANIFESTO.md) and [governance proposal](GOVERNANCE.md). Report
vulnerabilities as described in [SECURITY.md](SECURITY.md).

DropNet was initiated by Adrian Ripley. Code, tests and documentation are **GPL-3.0-or-later**: see
[COPYING.md](COPYING.md), [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
