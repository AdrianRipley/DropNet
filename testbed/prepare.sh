#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
umask 077
sdk=${ANDROID_HOME:?Set ANDROID_HOME to the build SDK}
source testbed/env.sh
mkdir -p "$ANDROID_HOME/cmdline-tools" "$ANDROID_USER_HOME" "$ANDROID_AVD_HOME" "$TMPDIR"
for component in licenses platform-tools cmdline-tools/latest; do
    if [[ ! -d $ANDROID_HOME/$component ]]; then
        cp -RL "$sdk/$component" "$ANDROID_HOME/$component"
    fi
done
tools=$ANDROID_HOME/cmdline-tools/latest/bin
image='system-images;android-35;default;x86_64'
"$tools/sdkmanager" --sdk_root="$ANDROID_HOME" emulator "$image" </dev/null
if [[ ! -f $ANDROID_AVD_HOME/DropNet.ini ]]; then
    echo no | "$tools/avdmanager" create avd -n DropNet -k "$image" -p "$ANDROID_AVD_HOME/DropNet.avd"
fi
if [[ ! -x $BENCH/venv/bin/python ]]; then python3 -m venv "$BENCH/venv"; fi
"$BENCH/venv/bin/python" -m pip install -r testbed/requirements.txt
