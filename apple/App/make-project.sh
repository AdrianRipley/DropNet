#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Makes apple/DropNet.xcodeproj with a fixed version of XcodeGen, downloaded once to apple/output.
# usage: sh App/make-project.sh [project.yml | project.live-activity.yml]
set -eu
cd "$(dirname "$0")/.."
version=2.49.1
sum=85a9fc411a8d0c1679093b9cd56f6cc4d6b360758eb8a0819cc730e10730f63b
folder=output/xcodegen-$version
if [ ! -x "$folder/xcodegen/bin/xcodegen" ]; then
    mkdir -p "$folder"
    curl --fail --silent --show-error --location --retry 3 -o "$folder/xcodegen.zip" \
        "https://github.com/yonaskolb/XcodeGen/releases/download/$version/xcodegen.zip"
    echo "$sum  $folder/xcodegen.zip" | shasum -a 256 -c -
    unzip -q -o "$folder/xcodegen.zip" -d "$folder"
fi
"$folder/xcodegen/bin/xcodegen" generate --spec "${1:-project.yml}"
