#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
source testbed/env.sh
awk '/MemAvailable/ {print "Available memory before boot:", $2, "KiB"}' /proc/meminfo
timeout --foreground 175 testbed/start.sh
trap 'testbed/stop.sh || exit 1' EXIT
trap 'exit 1' TERM INT
if [[ ${1:-} == ci ]]; then
    for scenario in smoke central; do
        PYTHONPATH=node:node/tests timeout -k 5 340 python -u testbed/relay.py "$scenario"
    done
    for scenario in silent reverse; do
        timeout -k 5 75 python -u testbed/probe.py --scenario "$scenario"
    done
elif [[ ${1:-} == relay ]]; then
    shift
    PYTHONPATH=node:node/tests timeout -k 5 540 python -u testbed/relay.py "$@"
else
    timeout -k 5 405 python -u testbed/probe.py "$@"
fi
grep -E 'VmHWM|VmRSS' "/proc/$(<"$BENCH/active/pid")/status"
echo "PASS in $SECONDS seconds including boot"
