# Security and responsible reporting

DropNet is an experimental demo, not a secure messenger. The released versions have no
encryption or authentication; the unreleased development version seals messages to verified
contacts with cryptography that nobody outside the project has reviewed. Use synthetic messages
only. Do not rely on it for emergencies or sensitive communication. See docs/THREAT_MODEL.md.

For non-public vulnerability reports, email the project owner at
**adrian.ripley@proton.me**. Include the affected revision, a minimal reproduction
with synthetic data, and the expected versus observed behavior. Do not send
credentials, real message contents or unnecessary personal data.

Do not publish exploitable details in a public issue before the maintainer has
had an opportunity to assess them. No response-time or security-fix SLA is
promised by this early volunteer project.

Reports about absent cryptographic protection are already within the documented
limitations. Parser crashes, unbounded resource use, incorrect persistence and
misleading delivery acknowledgments are useful concrete findings.

Local resource limits (queue bytes and entries, TTL and hop clamps, per-encounter
DATA quotas; see docs/ANDROID.md, "Local abuse limits") bound what one peer or one
encounter can consume. They are not authentication and do not stop an attacker
with many identities or devices (Sybil). A way to exceed a documented bound is a
useful finding; the absence of Sybil resistance is a known limitation.

## End-to-end encryption (v3, 2026-12-09)

The Android demo now seals messages to Verified contacts (HPKE + Ed25519, see
`docs/SECURITY_DESIGN.md`). This is **unaudited** and **not verified on phones**. It hides
content and authenticates senders only; destination routing ID, timing, size bucket and BLE
presence remain visible, there is no forward secrecy, and legacy mode is still plaintext.
Reports about the construction or its implementation are welcome through the channel above.
