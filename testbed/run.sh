#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
source testbed/env.sh
awk '/MemAvailable/ {print "Available memory before boot:", $2, "KiB"}' /proc/meminfo
timeout --foreground 175 testbed/start.sh
trap 'testbed/stop.sh || exit 1' EXIT
trap 'exit 1' TERM INT
timeout -k 5 405 python -u testbed/probe.py "$@"
grep -E 'VmHWM|VmRSS' "/proc/$(<"$BENCH/active/pid")/status"
echo "PASS in $SECONDS seconds including boot"
