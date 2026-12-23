# SPDX-License-Identifier: GPL-3.0-or-later
# Source from the repository root.
export BENCH=${BENCH:-$HOME/.cache/dropnet-banco}
export ANDROID_USER_HOME=$BENCH/home ANDROID_AVD_HOME=$BENCH/avd
export TMPDIR=$BENCH/tmp XDG_RUNTIME_DIR=$BENCH/tmp
export ANDROID_ADB_SERVER_PORT=5047 ANDROID_SERIAL=emulator-5576
export ADB_SERVER_SOCKET=tcp:localhost:$ANDROID_ADB_SERVER_PORT
export PATH="$BENCH/sdk/platform-tools:$BENCH/venv/bin:$PATH"
export ANDROID_HOME=$BENCH/sdk ANDROID_SDK_ROOT=$BENCH/sdk
