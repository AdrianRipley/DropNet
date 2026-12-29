#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# The hosted emulator has a fresh disposable installation. Keep evidence for every group.
set -euo pipefail
reports=build/reports/relay
mkdir -p "$reports"
[[ "$(adb get-serialno)" == emulator-* ]] || exit 1
adb shell run-as org.dropnet.demo mkdir -p files/shots
failed=0
runner=org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation
check() {
    local log="$reports/$1.txt" seconds=$2
    shift 2
    if ! timeout "$seconds" adb shell am instrument -w -r -e disposable true "$@" \
        "$runner" | tr -d '\r' | tee "$log" ||
       ! grep -Fxq 'INSTRUMENTATION_RESULT: dropnet_status=passed' "$log" ||
       ! grep -Fxq 'INSTRUMENTATION_CODE: -1' "$log"; then
        echo "Instrumentation failed, see $log" >&2
        failed=1
    fi
}
check schema-upgrade 120 -e only node
check platform 180 -e only platform
check file-provider 120 -e only screens -e part files
check screens 400 -e only screens
adb exec-out run-as org.dropnet.demo tar -c -C files shots > "$reports/shots.tar" || failed=1
if [[ ${1:-} == success ]]; then
    # Different certificates require a fresh installation. The public contact is a fixture.
    adb uninstall org.dropnet.demo.test
    adb uninstall org.dropnet.demo
    adb install smoke/release.apk
    adb install -t smoke/runner.apk
    code=$(sed -n '/^code=/{s/^code=//;p;q;}' ../protocol/vectors/identities.txt)
    [[ "$code" =~ ^dropnet:1:[A-Za-z0-9_-]{86}$ ]]
    runner=org.dropnet.smoke/.ReleaseSmoke
    check release 180 -e code "$code"
fi
if (( failed )); then
    adb logcat -d -b crash -b main AndroidRuntime:E TestRunner:V '*:S' | tail -n 200 | tee "$reports/crash.txt"
    exit 1
fi
