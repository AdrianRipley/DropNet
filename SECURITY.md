# Security and responsible reporting

DropNet is an experiment, not a messenger to rely on. The released versions (up to v0.5.0-demo)
have no encryption or authentication. The unreleased 0.7.0-dev encrypts messages between verified
contacts with a [design](docs/SECURITY_DESIGN.md) that nobody outside the project has reviewed.
Use synthetic messages only. Do not rely on it for emergencies or sensitive communication.

For non-public vulnerability reports, email the project owner at
**adrian.ripley@proton.me**. Include the affected revision, a minimal reproduction
with synthetic data, and the expected versus observed behavior. Do not send
credentials, real message contents or unnecessary personal data.

Do not publish exploitable details in a public issue before the maintainer has
had an opportunity to assess them. No response-time or security-fix SLA is
promised by this early volunteer project.

What DropNet does not protect is listed in the [threat model](docs/THREAT_MODEL.md); those are known
limitations. Useful findings include: reading or forging a message without the keys, a neighbour
learning who the recipient is from what a device does, exceeding a
[documented limit](protocol/SPEC.md#11-local-limits-policy), crashes on input from outside, lost or
repeated messages after a restart and a false "Delivered". Neighbour limits apply to temporary labels such as radio addresses. A label can change or
be shared. Global quotas limit some work across links, but cannot guarantee space or airtime for a
particular sender.
