#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

src="$RUNNER_TEMP/built"
out="$RUNNER_TEMP/candidates"
mkdir "$out"
git archive --format=tar.gz --prefix=DropNet/ -o "$out/source.tar.gz" "$GITHUB_SHA"
android="$src/unsigned-android-$GITHUB_SHA"
(cd "$android" && sha256sum --strict -c SHA256SUMS)
grep -Fx "Unsigned candidate from $GITHUB_SHA" "$android/BUILD.txt"
cp "$android/"{app-release-unsigned.apk,BUILD.txt} "$out/"

for target in windows-x64 linux-x86_64 linux-arm64; do
    dir="$src/dropnet-$target"
    (cd "$dir" && sha256sum --strict -c SHA256SUMS)
    ext=''
    if [[ $target == windows-x64 ]]; then ext=.exe; fi
    cp "$dir"/dropnet-*-"$target$ext" "$out/"
done
cp "$src"/dropnet-carrier/*.pyz "$out/"
for os in macos-26 macos-26-intel; do
    dir="$src/dropnet-apple-unsigned-$os"
    (cd "$dir" && sha256sum --strict -c SHA256SUMS)
    mkdir "$out/$os"
    cp "$dir/"{DropNet-unsigned.ipa,DropNet-macOS-unsigned.zip} "$out/$os/"
done
cd "$out"
files=(BUILD.txt app-release-unsigned.apk source.tar.gz dropnet-* macos-*/*)
[[ ${#files[@]} == 11 ]]
for file in "${files[@]}"; do test -s "$file"; done
sha256sum "${files[@]}" > SHA256SUMS
sha256sum --strict -c SHA256SUMS
