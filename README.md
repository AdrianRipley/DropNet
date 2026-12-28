# DropNet

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/pictures/readme-dark.png">
  <img src="docs/pictures/readme-light.png" width="1280" alt="DropNet. Texts travel with people. No server. No Internet. By Bluetooth, phone to phone. Can take days, or never arrive. In development, not released.">
</picture>

DropNet carries end-to-end encrypted text messages from device to device. It needs no Internet
connection, central server or account. Devices that meet can exchange messages by Bluetooth,
over a local network or in a file. They carry other people's messages without reading them.

**0.7.0-dev is an unreleased test version.** Use invented messages only. The design and code
await independent security review. A message can take hours or days and may never arrive.
Do not rely on DropNet for emergencies, sensitive messages or anonymity.

## Start here

1. Choose a [program](#versions) for each person. Use **[protocol 4](protocol/SPEC.md)** on both ends.
2. Follow the [guide](docs/GUIDE.md#first-message) to add and verify each other. Check both clocks.
3. Send a test message. Look for it in the other person's chat. **Travelling** only means a
   neighbour reported storing a copy. [What the states mean](docs/GUIDE.md#what-the-states-mean)

To help without installing an app, [run a short offline check](CONTRIBUTING.md#start-with-one-check).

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

In a [simulation](simulator/PARTICIPATION_STUDY.md) with 400 participants under earlier rules, about 34% of
messages arrived within three days when nobody carried for others. When everybody carried, more than 99%
arrived. Results depend on movement, participation, load and how often devices can exchange data.

It can help people whose paths cross and who can wait: a neighbourhood, a campus, a place with poor or no
coverage, or where the Internet is down for days. If there is no chain of encounters or
file transfers between two people, no message can get through.

**None of this means that nothing can stop it.** Bluetooth can be jammed, devices can be taken or switched
off, a carrier can throw copies away, a store can refuse the app, and anyone nearby can see that a device takes
part. Nearby observers can also recognise copies of the same envelope. See
[what DropNet does not protect against](docs/THREAT_MODEL.md#explicitly-absent-protections).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/pictures/how-it-travels-dark.png">
  <img src="docs/pictures/how-it-travels-light.png" width="1200" alt="Phones offer copies when people meet. Waiting: no other phone has taken a copy yet. Travelling: another phone has taken a copy. Delivered: their phone got it, they may not have read it. By Bluetooth, phone to phone. Can take days, or never arrive. In development, not released.">
</picture>

## Versions

The Python package uses `0.7.0.dev0`. The Apple project uses `0.7.0` build 4.

| Program and guide | Ways to meet |
|---|---|
| [Android 8 or later](docs/ANDROID.md) | Bluetooth Low Energy (BLE) and files. No Internet permission |
| [iOS and iPadOS 17 or later, macOS 14 or later](apple/README.md) | BLE, local network and files |
| [Linux, macOS and Windows](node/README.md), Python 3.11+ | Files, optional local network and BLE. On macOS and Windows this program can only initiate BLE links |
| [Windows and Linux executable](node/README.md#windows-and-linux-executable), Python included | Windows x64, Linux x86_64 or ARM64 (glibc 2.35+). Same links as the computer program |
| [Linux carrier](node/README.md#standalone-carrier), one file for Python 3.11+ | BLE, local network and files, without an identity |

For Linux BLE use **BlueZ 5.69 or later**. Older versions can share notifications with other
subscribers. See the [computer guide](node/README.md#use) for limitations and how to turn BLE off.

There is also a [small carrier in C](carrier/README.md). It can pass on envelopes and receipts
but has no identity or message keys. **Its Zephyr firmware has never run on hardware.** It
needs trusted time at every boot and 112 KiB of dedicated data flash for the 32-envelope build.

The [v0.5.0-demo release](https://github.com/AdrianRipley/DropNet/releases/tag/v0.5.0-demo)
sends **plaintext** on Android and cannot talk to this version.

## What a few carriers can do in a simulation

In one [protocol 4 simulation](simulator/ENERGY_TRIAL.md#local-policy-comparisons), 20 phones
had few chances to meet. On average **14.83%** of 40 messages arrived within an hour.
Replacing two phones with mains-powered computers and adding two moving carriers with
60 extra visits raised that to **40.08%**. Most messages still missed the hour.

That comparison used 60 paired runs, a fixed estimated radio energy budget and a 20% chance
of setup failure on top of late discovery. It changed both the devices and who met whom.
In a separate comparison with unwanted traffic, the extra contacts also spread more junk.
Replacing two phones with mains-powered writers alone showed no clear gain at medium density.
These are model results. They cannot predict delivery or battery life.
[What movement alone changed](docs/ARCHITECTURE.md#where-a-carrier-helps)

## What is checked and what is not

| Evidence | What it covers |
|---|---|
| [Shared vectors](protocol/vectors/README.md) and unit tests | Selected protocol, storage and error cases in Kotlin, Swift and Python. The C tests cover the carrier's part |
| [Whole nodes](protocol/interop/README.md) | Loopback and files between pairs of implementations, including restarts and withdrawal of pending confirmations. The [C host tests](carrier/README.md#try-it-on-linux) also relay between Python and Kotlin |
| [Virtual Bluetooth](testbed/README.md) | In-process frame tests. The Android emulator bench uses API 35. Its short relay check omits the separate cut-and-resume and load cases |
| [Historical simulations](simulator/PARTICIPATION_STUDY.md) | Participation and [load](simulator/NETWORK_DESIGN_STUDY.md) under earlier timing and forwarding rules |

Check results against the revision tested. Host tests do not validate operating-system callbacks,
discovery, range, screen-off operation, flash endurance or power use.

## Take part

[Contribute](CONTRIBUTING.md) a check, a correction or a review of the
[security design](docs/SECURITY_DESIGN.md). Failed checks and unclear instructions help too.
Report vulnerabilities [privately](SECURITY.md). See the [roadmap](ROADMAP.md),
[manifesto](MANIFESTO.md) and [project origins and governance](GOVERNANCE.md).

DropNet was initiated by Adrian Ripley. Original code, tests and documentation are **GPL-3.0-or-later**. See [COPYING.md](COPYING.md),
[LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
