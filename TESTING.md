<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Help test the DropNet demo

Start with [v0.4.0-demo](https://github.com/AdrianRipley/DropNet/releases/tag/v0.4.0-demo),
which provides a debug Android APK, source, checksums and validation reports.
Use synthetic messages only: there is no encryption or authentication. The app
participates only while its screen remains open. It is not an emergency messenger.

## 📋 Three-phone relay experiment — Detailed Plan

**Nuovo**: Piano completo in [`TEST_PLAN_3_PHONES.md`](TEST_PLAN_3_PHONES.md) con 3 esperimenti:

| Esperimento | Cosa testa | Durata |
|-------------|------------|--------|
| **1. Base A→B→C** | Relay persistenza, riavvio B, no duplicati | ~15 min |
| **2. Lifetime 45s** | Copia conservata se scade durante coda occupata | ~10 min |
| **3. Busy Queue** | Retry differiti, lifetime rispettato | ~10 min |

### Quick Reference (da TEST_PLAN_3_PHONES.md)

Use three compatible Android phones (Android 10/API 29+ recommended). Follow the
[Android guide](docs/ANDROID.md), including permissions and device limitations.

1. **Build APK** from commit `3f97446` (include fix Transfer lifetime) — vedi `docs/ANDROID.md`
2. Install same APK on A, B, C. Record version/checksum.
3. **Esperimento 1 (Base)**: C spento/lontano → A invia a C → A↔B (B salva) → **Spegni A** → **Riavvia B** → B↔C → C riceve **1 copia** → Ripeti B↔C → **No duplicati**
4. **Esperimento 2 (Lifetime)**: A→B, allontana B da C >45s → B: "copia conservata" → Riavvicina B↔C → C riceve
5. **Esperimento 3 (Busy Queue)**: A invia 3 msg rapidi → A↔B (coda GATT occupata) → Attendi >45s → B chiude, conserva → B↔C → C riceve tutti e 3

Report each attempt, including failures. A relay acceptance ACK is not proof that
C received the message. This experiment does not test a propagated final receipt
back to A. A single success does not establish general compatibility or reliability.

## Independent Python reproduction

On another computer, follow the public [README](README.md) and
[simulator guide](simulator/README.md) for tests, local UDP demo and campaign.
Record the source revision, OS, Python version, commands and outcomes. Use new
output directories; preserve previous runs. No AI service or API key is required.

## Report format

Open an issue using the experiment template, or join [Discussions](https://github.com/AdrianRipley/DropNet/discussions).
Include:

- Release/tag or commit and APK checksum if applicable.
- Phone models, Android versions, role A/B/C, permissions and relevant settings;
  for Python, OS and runtime version instead.
- Exact steps, which devices were participating, and restart/stop timing.
- Expected result and observed result for every attempt, including failures.
- Repetition count, elapsed time and whether duplicate application copies appeared.
- Minimal diagnostic evidence with synthetic content and personal identifiers removed.

If a value was not measured, say so. Application bytes, ATT fragments and total
radio traffic are different quantities. Do not present simulation results as
Bluetooth range or battery measurements. Follow [SECURITY.md](SECURITY.md) for
non-public vulnerability reports.

## Other useful contributions

Android/BLE developers can investigate reproducible discovery, transfer and
persistence failures. UX contributors can check whether pause and delivery states
are understandable. Security contributors can review [the threat model](docs/THREAT_MODEL.md)
and propose offline contact verification and end-to-end protection using maintained
components. A proposed design or AI review is not a security certification.

Watch the repository for updates or follow [AdrianRipley](https://github.com/AdrianRipley).
No purchase, donation, star or follow is required to contribute.
