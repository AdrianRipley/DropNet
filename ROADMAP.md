# Proposed roadmap

These are goals. There are no release dates.

## Current priorities

The apps and computer program use [protocol 4](protocol/SPEC.md) in **0.7.0-dev**.
The [v0.5.0-demo Android release](https://github.com/AdrianRipley/DropNet/releases/tag/v0.5.0-demo)
uses plaintext and cannot join this network.

1. Make the [checks](TESTING.md) easy to repeat independently. Publish failures too.
2. Check installation, permissions, discovery in both directions and recovery after
   interruptions. Keep background operation, range and energy as open questions.
3. Seek an outside review of the [security design](docs/SECURITY_DESIGN.md) and code.
4. Check whether a few carriers can connect groups that rarely meet. The
   [policy simulation](docs/ARCHITECTURE.md#where-a-carrier-helps) suggests a benefit
   from movement and a cost in unwanted traffic. Keep the current defaults while
   comparing alternatives. The [small carrier](carrier/README.md) still needs a
   trusted clock at boot and dedicated flash. Its firmware has never run on hardware.

## 1. Reproducible source release

Include the simulator, specification, tests, historical synthetic fixtures, source
provenance and third-party notices. Record the revision, commands and results for each
build and experiment. Seek independent reproduction from the public source alone.
Keep a [private reporting channel](SECURITY.md) available.

## 2. Compare existing approaches

Identify reusable components. Compare discovery, delayed forwarding, persistence,
trust assumptions and Internet dependencies. Cite versions and distinguish published
claims from reproduced behaviour. Explain the choices and remaining questions.

## 3. Demonstrate a persistent relay

A writes to C while only B is reachable. B saves a copy, A goes offline and B restarts.
Later C gets the message from B. A matching receipt returns to A. Repeat with the link
cut short. Record the roles, permissions, bytes and times. Distinguish storage by B,
delivery at C, confirmation at A and expiry. Use invented messages.

## 4. Review the protections

Review contact verification, encryption, metadata exposure, abuse limits and recovery
after loss. Document failures and the risks that remain. Keep diagnostic units explicit
and evidence separate from simulation results.

## 5. Organize small local pilots

When the software and protections are ready, help groups organise themselves.
Explain how to take part, pause and choose whether to share diagnostics. Look for
repeatable reports from independent groups, including failures and limitations.
