# Contributing to DropNet

## Start with one check

From the repository root with Python 3.11 or later, run either command offline.

```sh
python3 -m unittest discover -s protocol/interop
(cd simulator && python3 -m unittest discover -s tests -p test_policy_trial.py)
```

The first tests the [interop runner](protocol/interop/README.md) itself. The second checks
the [simulation of local policies](simulator/ENERGY_TRIAL.md#local-policy-comparisons).
Neither requires a radio. For builds and longer checks see [TESTING.md](TESTING.md).

If something fails, give the revision, operating system, runtime, exact steps and what you
expected and saw. Use invented messages. Remove private content, identifiers, paths and
credentials from any report. Send security findings [privately](SECURITY.md).

## Choose a question

A confusing instruction, an unexpected refusal or a message lost on restart is a good
starting point. Open an issue explaining who is affected and how to compare fixes.
Keep security reports private. Technical criticism, reviews and suggestions to reuse
existing work are welcome. See the
[manifesto](MANIFESTO.md), [roadmap](ROADMAP.md) and [architecture](docs/ARCHITECTURE.md).

## Propose a change

- Keep each pull request focused. Include a regression test and reproducible commands.
  Say what failed before, what passed afterwards and what you could not check.
- Keep the [specification](protocol/SPEC.md), [vectors](protocol/vectors/README.md)
  and implementations in agreement, including the [C carrier](carrier/README.md)
  where it handles the same traffic.
- Preserve experimental inputs and outputs. Explain any change in units, expiry, traffic
  limits, selection, loss assumptions or delivery criteria. Give roles and elapsed times.
  Separate simulations, loopback and emulator evidence. A neighbour storing a copy does
  not establish delivery.
- Credit others and discuss ideas respectfully. Original contributions use GPL-3.0-or-later.
  Identify the origin and licence of third-party material. See [COPYING.md](COPYING.md),
  the [notices](THIRD_PARTY_NOTICES.md) and the [governance proposal](GOVERNANCE.md).
