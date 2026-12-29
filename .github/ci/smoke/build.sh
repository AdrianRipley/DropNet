#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run in android/ after assembling the app. Build the runner independently of the release.
set -euo pipefail
out=$1
src=$PWD/../.github/ci/smoke
tools="$ANDROID_HOME/build-tools/36.1.0"
sdk="$ANDROID_HOME/platforms/android-36.1/android.jar"
# Use exactly the verified QR reader that Gradle fetched for this build.
reader=$(python3 -c '
import hashlib, pathlib, sys, xml.etree.ElementTree as ET
root = ET.parse("gradle/verification-metadata.xml")
core, = root.findall(".//{*}component[@group=\"com.google.zxing\"][@name=\"core\"]")
jar = "core-" + core.get("version") + ".jar"
digest = core.find(f"{{*}}artifact[@name=\"{jar}\"]/{{*}}sha256").get("value")
cache = pathlib.Path(sys.argv[1]) / "caches/modules-2/files-2.1/com.google.zxing/core"
path, = (p for p in cache.glob("*/*/" + jar) if hashlib.sha256(p.read_bytes()).hexdigest() == digest)
print(path)
' "${GRADLE_USER_HOME:-$HOME/.gradle}")
mkdir -p "$out"
cd "$out"
javac --release 8 -cp "$sdk:$reader" -d . "$src/ReleaseSmoke.java"
"$tools/d8" --min-api 26 --lib "$sdk" --output . org/dropnet/smoke/*.class "$reader"
"$tools/aapt2" link -I "$sdk" --manifest "$src/AndroidManifest.xml" -o base.apk
zip -q base.apk classes.dex
"$tools/zipalign" -f 4 base.apk smoke-unsigned.apk
