#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -u
source testbed/env.sh
state=$BENCH/active
[[ -d $state ]] || exit 0

# Fall back to a signal only for a process from our private SDK.
owned() {
    [[ $1 =~ ^[0-9]+$ && $(readlink "/proc/$1/exe") == "$ANDROID_HOME/emulator/"* ]]
}
stop_owned() {
    local pid=$1
    for wait in {1..10}; do
        owned "$pid" || return 0
        sleep 1
    done
    kill -TERM "$pid" 2>/dev/null || true
    sleep 2
    if owned "$pid"; then
        echo "Process $pid did not stop" >&2
        failed=1
    fi
}
failed=0
if [[ -f $state/pid ]]; then
    pid=$(<"$state/pid")
    if owned "$pid"; then
        timeout 5 adb emu kill || true
        stop_owned "$pid"
    fi
    if [[ -f $TMPDIR/netsim.ini ]]; then
        stop_owned "$(sed -n 's/^pid=//p' "$TMPDIR/netsim.ini")"
    fi
fi
if [[ -f $state/adb ]]; then
    timeout 5 adb kill-server || failed=1
fi
if (( failed )); then exit 1; fi
rm -f "$state/pid" "$state/adb"
rmdir "$state"
