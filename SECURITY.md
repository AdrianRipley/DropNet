# Security and responsible reporting

Use invented messages only. The Android demo through v0.5.0-demo sends plaintext.
The unreleased **0.7.0-dev** uses [end-to-end encryption](docs/SECURITY_DESIGN.md)
with local contact verification. [Independent security review](docs/REVIEW_BRIEF.md)
is still needed. Do not rely on DropNet for sensitive communication, anonymity
or emergencies.

## Report privately

For non-public vulnerability reports, email the project owner at
**adrian.ripley@proton.me**. Include the affected revision, a minimal reproduction
with synthetic data, and the expected versus observed behavior. Do not send
credentials, real message contents or unnecessary personal data.

Please give the maintainer time to assess the report before publishing details.
This volunteer project cannot promise a response or fix by a particular date.

## What to report

Findings in the apps, computer program, [carrier/](carrier/README.md), file readers
and build or test tools are welcome. Examples include a false delivery indication,
an unpublished confirmation sent after withdrawal, disclosure through the loopback
control page, a crash on malformed input, loss after restart or a
[limit](protocol/SPEC.md#11-local-limits-policy) that can be exceeded.

See the [threat model](docs/THREAT_MODEL.md) for known limits. A neighbour label can
change or be shared. No quota guarantees delivery, storage or airtime.
