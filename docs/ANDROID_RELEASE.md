<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Android release checklist

**For the owner.** There is no signed protocol 4 release here. Share signed
test builds only with volunteers. Use invented text only. See [installation and
updates](ANDROID.md#install-or-update-from-a-file) and the [demo warning](#the-plaintext-demo).

## Decide how to distribute

Checked **28 December 2026**. Recheck before each distribution. Android app signing,
permission to install from a source and developer verification are separate checks.

- The [Android timeline](https://developer.android.com/developer-verification)
  and [installer guidance](https://support.google.com/android/answer/17065026?hl=en)
  put the first phase on 30 September 2026. It covers installs and updates from
  participating stores in four listed markets on certified Android 8+ devices.
  See the [FAQ on direct sideloading](https://developer.android.com/developer-verification/guides/faq).
  Direct APK installs and stores outside that list are outside this first phase.
  Google plans wider rollout in 2027. Do not promise unrestricted offline installation.
- Where verification applies, plan to verify the developer and register
  `org.dropnet.demo`. For distribution outside Play use the
  [Android Developer Console](https://developer.android.com/developer-verification/guides/android-developer-console).
  Follow its signing challenge for an existing package. Keep the private key
  offline. Play developers use Play Console. Check the actual app certificate
  before promising updates between channels. An upload key can be different.
- [Limited distribution](https://developer.android.com/developer-verification/guides/limited-distribution)
  allows personal testing on up to 50 explicitly authorised devices, with
  registration and consent, without government ID verification.
  Where an unregistered install or update is blocked,
  Android documents an optional [advanced flow](https://support.google.com/android/answer/17588095?hl=en)
  for experienced users with a one-time 24-hour wait, then a choice of seven
  days or indefinite access. Never press anyone to disable safeguards.
  ADB remains a developer testing option. None of these
  accounts is needed to exchange DropNet messages.

## Protect the update key

First establish whether there is an existing trusted signing certificate and
who controls its key. Compare the SHA-256 certificate fingerprint on a trusted
earlier APK with the owner's independent record. Stop on uncertainty. A new
signer cannot ordinarily update that installation.

Only for a new signing history, use a protected offline system, JDK 17 and a
fresh private folder outside any checkout or synced directory. Set `key` to
an unused absolute pathname there. Follow the [Android signing guidance](https://developer.android.com/studio/publish/app-signing).
Use a unique strong password at the prompt. The certificate subject is public.

```sh
set -eu
umask 077
test -n "$key"
test ! -e "$key"
keytool -genkeypair -storetype PKCS12 -keystore "$key" \
  -alias release -keyalg RSA -keysize 3072 -validity 12000 -dname 'CN=Android Release'
keytool -list -v -keystore "$key" -alias release
```

Record the alias, expiry and SHA-256 certificate fingerprint. Keep two encrypted
offline backups apart, with the password and recovery instructions stored
separately. Restore a backup in isolation, sign a disposable build and match
its certificate before relying on it. Repeat after any custody change. Keep
keys and passwords out of source, project properties, logs, CI and shell history.
On loss or suspected compromise, suspend distribution and warn users through an
independent channel. Never silently substitute a signer.

## Build and compare before signing

1. Freeze a reviewed revision. Keep the application ID. Increase `versionCode`
   above every prior build offered for that package. This branch moves from 4
   to 5. Record `versionName`, commit, OS, JDK, SDK and Build Tools versions.
2. Run the [automated checks](../TESTING.md#automated-checks). The manual
   [Unsigned Android candidate](../.github/workflows/android-candidate.yml)
   workflow uses the selected revision. Its 14-day artifact contains the
   unsigned APK, `BUILD.txt` and `SHA256SUMS`. It has read-only repository
   access and makes no release. [Repository readers can download artifacts](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts).
   Confirm the full commit and run `sha256sum -c SHA256SUMS` after extraction.
   On `v*` tags the [candidate workflow](../.github/workflows/release.yml) calls
   the same build and collects the APK, computer programs, Linux carrier, unsigned
   Apple packages from each builder, source archive and build record in one
   checksummed artifact. It does not publish a release. Keep the emulator-only
   builds out of distribution.
3. Have two builders use independent clean Linux environments at that exact
   revision with the [declared tools](ANDROID.md#build-and-install) and separate
   caches. Run from each repository root, without signing inputs. After
   fetching verified dependencies, repeat offline with `--offline`.

```sh
set -eu
unset DROPNET_KEYSTORE DROPNET_KEY_ALIAS DROPNET_STORE_PASSWORD DROPNET_KEY_PASSWORD
sha256sum --check .github/actions/android/wrapper.sha256
cd android
sh gradlew --no-daemon --no-build-cache --dependency-verification=strict \
  :app:clean :core:clean :app:assembleRelease
sha256sum app/build/outputs/apk/release/app-release-unsigned.apk
```

Collect the two outputs as `first.apk` and `second.apk` next to the candidate.
Run `cmp first.apk second.apk` and `cmp first.apk app-release-unsigned.apk`.
Stop on any difference. Repeating a build on one runner is a useful preliminary
check only. Review all source and build input changes before using a signer.

## Sign the compared bytes

On the isolated signer, check the unsigned digest against both builders'
records again. Use the actual alias. Let [apksigner](https://developer.android.com/tools/apksigner)
prompt for passwords. Check alignment **before** signing. Stop on any error.

```sh
set -eu
tools="$ANDROID_HOME/build-tools/36.1.0"
"$tools/zipalign" -c 4 app-release-unsigned.apk
"$tools/apksigner" sign --ks "$key" --ks-key-alias release \
  --out DropNet.apk app-release-unsigned.apk
"$tools/apksigner" verify --verbose --print-certs DropNet.apk
"$tools/aapt2" dump badging DropNet.apk
sha256sum DropNet.apk
```

Require the expected certificate SHA-256, application ID, higher version code,
minimum API 26, target 36 and no INTERNET permission. Never modify the signed
APK. An independent builder can check the final file against their rebuild
with [apksigcopier](https://github.com/obfusk/apksigcopier)
using `apksigcopier compare --unsigned DropNet.apk second.apk`.

### Optional Gradle signing

Only in a trusted, isolated build environment, supply all four environment
variables through a private launcher. Gradle and build plugins can read them.

| Variable | Value |
|---|---|
| `DROPNET_KEYSTORE` | Absolute keystore path outside the repository |
| `DROPNET_KEY_ALIAS` | Signing alias |
| `DROPNET_STORE_PASSWORD` | Keystore password |
| `DROPNET_KEY_PASSWORD` | Private key password, often the same for PKCS12 |

In `android/` run `sh gradlew --offline --no-daemon --no-build-cache --no-configuration-cache --dependency-verification=strict :app:clean :app:assembleRelease`
with the verified dependencies available. End the launcher immediately.
Complete inputs produce `app/build/outputs/apk/release/app-release.apk`.
Missing or blank inputs leave `app-release-unsigned.apk`. An invalid configured
key must fail the build. There is no release fallback to debug signing.
Verify the result and compare it with an independent unsigned rebuild as above.

## Check the update and publish

- Rehearse on a disposable installation with the earlier build, an invented
  verified contact, pending message and saved participation choice. Record
  **My code** privately. Install the candidate in place, reopen, check the
  same code, contacts, queue and choice, then exchange a new message.
  Repeat with participation paused. Stop on any loss or unrequested activity.
  The [update rules](https://developer.android.com/google/play/app-updates)
  concern package identity and signing. Data preservation also needs a working
  migration. Never uninstall or clear data to force an update.
- Require the exact signed candidate to pass [stages A and B](../TESTING.md#staged-plan)
  and [independent review](REVIEW_BRIEF.md) with no unresolved critical findings
  before wider distribution. Record failures. Restart checks after changes.
- Prepare the single signed APK, matching tagged source with build instructions,
  licence and third-party notices, build manifest with the unsigned digest,
  test scope, known limits, update and withdrawal instructions. Generate
  `sha256sum DropNet.apk source.tar.gz BUILD.txt > SHA256SUMS` over final files
  using their actual names. Sign that list with a separate trusted release
  signing key, for example `gpg --armor --detach-sign SHA256SUMS`. Verify the
  detached signature with `gpg --verify SHA256SUMS.asc SHA256SUMS` and run
  `sha256sum -c SHA256SUMS` before publishing those files together.
  Share both signing fingerprints independently. A replaced APK and
  adjacent checksum can agree. Do not distribute unsigned or debug builds
  as updates. Retire a faulty build with a warning and a higher-code fix.

## The plaintext demo

Stop v0.5.0-demo and earlier. They cannot join protocol 4. **For a clean start,
clear the demo's app data and uninstall it before installing the verified new
APK. This deletes local data.** Set up a fresh identity and verify both ways.
No demo messages transfer. An in-place update with a compatible signer can
leave readable plaintext in `dropnet-old.sqlite` or in `dropnet.sqlite` if
import failed. If already upgraded, **Erase everything** removes both databases
and **all current data**, including the identity and contacts. Explain this
cost before anyone acts. No erasure recalls exports or copies held elsewhere.
