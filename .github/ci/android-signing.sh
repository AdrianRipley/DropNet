#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run in android/ after the unsigned build. No installer or device is involved.
set -euo pipefail
umask 077
trial=$(mktemp -d)
trap 'rm -rf -- "$trial"' EXIT
tools="$ANDROID_HOME/build-tools/36.1.0"
out=app/build/outputs/apk/release
export ANDROID_USER_HOME="$trial/preferences"
export DROPNET_KEYSTORE="$trial/test.p12" DROPNET_KEY_ALIAS=trial
export DROPNET_STORE_PASSWORD=disposable DROPNET_KEY_PASSWORD=disposable

keytool -genkeypair -storetype PKCS12 -keystore "$DROPNET_KEYSTORE" -alias "$DROPNET_KEY_ALIAS" \
    -storepass:env DROPNET_STORE_PASSWORD -keypass:env DROPNET_KEY_PASSWORD \
    -keyalg RSA -keysize 2048 -validity 3 -dname 'CN=Disposable'
expected=$(keytool -exportcert -keystore "$DROPNET_KEYSTORE" -alias "$DROPNET_KEY_ALIAS" \
    -storepass:env DROPNET_STORE_PASSWORD | sha256sum | cut -d' ' -f1)

build() {
    sh gradlew --offline --no-daemon --no-build-cache --no-configuration-cache \
        --dependency-verification=strict "$@" :app:assembleRelease
}

# Rehearse the previous version code without changing release inputs in the source.
printf '%s\n' 'allprojects {
    plugins.withId("com.android.application") {
        androidComponents.finalizeDsl { dsl -> dsl.defaultConfig.versionCode = 4 }
    }
}' > "$trial/previous.gradle"
build --init-script "$trial/previous.gradle"
cp "$out/app-release.apk" "$trial/old.apk"
build
cp "$out/app-release.apk" "$trial/update.apk"

for apk in "$trial/old.apk" "$trial/update.apk"; do
    cert=$("$tools/apksigner" verify --print-certs "$apk" |
        sed -n 's/^Signer #[0-9]* certificate SHA-256 digest: //p')
    [[ "$cert" == "$expected" ]]
    "$tools/aapt2" dump badging "$apk" > "$apk.txt"
    grep -F "package: name='org.dropnet.demo'" "$apk.txt"
    if grep -F 'android.permission.INTERNET' "$apk.txt"; then exit 1; fi
done
code() {
    sed -n "s/^package: .*versionCode='\([0-9]*\)'.*/\1/p" "$1.txt"
}
old=$(code "$trial/old.apk")
new=$(code "$trial/update.apk")
[[ "$old" == 4 && "$new" -gt "$old" ]]
echo "Update preflight passed for codes $old to $new and the disposable certificate."

# Only the hosted emulator needs a copy. Send the two APKs, never the temporary key.
if [[ -n ${1:-} ]]; then
    bash ../.github/ci/smoke/build.sh "$trial/runner"
    mkdir -p "$1"
    "$tools/apksigner" sign --ks "$DROPNET_KEYSTORE" --ks-key-alias "$DROPNET_KEY_ALIAS" \
        --ks-pass env:DROPNET_STORE_PASSWORD --key-pass env:DROPNET_KEY_PASSWORD \
        --out "$1/runner.apk" "$trial/runner/smoke-unsigned.apk"
    "$tools/apksigner" verify "$1/runner.apk"
    cp "$trial/update.apk" "$1/release.apk"
fi

# Reject a repository path at configuration time, before any file is opened for signing.
if DROPNET_KEYSTORE="$PWD/app/build.gradle.kts" build --dry-run > "$trial/rejected" 2>&1; then
    echo "Unexpected acceptance of a repository signing path" >&2
    exit 1
fi
grep -F 'DROPNET_KEYSTORE must be an absolute path outside the repository' "$trial/rejected"

# Even after signing, incomplete settings must produce only the unsigned APK.
unset DROPNET_KEY_PASSWORD
build
test -s "$out/app-release-unsigned.apk"
test ! -e "$out/app-release.apk"
if "$tools/apksigner" verify "$out/app-release-unsigned.apk" >/dev/null 2>&1; then exit 1; fi
