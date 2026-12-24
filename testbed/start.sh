#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
source testbed/env.sh
umask 077
# This bench owns one isolated adb server, emulator and netsim instance.
mkdir "$BENCH/active" || { echo "Bench busy. Check previous run." >&2; exit 1; }
trap 'if (( $? != 0 )); then testbed/stop.sh; fi' EXIT
trap 'exit 1' TERM INT
python - <<'PY'
import socket
for port in (5047, 5576, 5577):
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1', port)) == 0:
            raise SystemExit(f'Port {port} is already in use')
PY
adb start-server
touch "$BENCH/active/adb"
"$ANDROID_HOME/emulator/emulator" -avd DropNet -port 5576 -memory 2048 -cores 2 \
    -no-window -no-audio -no-boot-anim -no-snapshot -gpu off -feature -Vulkan -no-metrics \
    >"$BENCH/emulator.log" 2>&1 </dev/null &
pid=$!
echo "$pid" >"$BENCH/active/pid"
while (( SECONDS < 110 )); do
    kill -0 "$pid" || { echo "Emulator exited. See emulator.log in the bench directory."; exit 1; }
    if [[ $(timeout 3 adb shell getprop sys.boot_completed 2>/dev/null) == 1 ]]; then
        echo "Booted after $SECONDS seconds"
        timeout 10 adb shell svc bluetooth enable
        timeout 20 adb install -r -g android/app/build/outputs/apk/debug/app-debug.apk
        timeout 20 adb install -r android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
        adb shell dumpsys package org.dropnet.demo | grep versionName
        exit
    fi
    sleep 1
done
echo "Boot timeout" >&2
exit 1
