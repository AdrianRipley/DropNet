#!/bin/bash
# Build Release Script — DropNet v0.5.0-three-phone-validated
#
# Usage:
#   ./scripts/build_release.sh              # Build APK + run tests
#   ./scripts/build_release.sh --sign       # Also sign with keystore (interactive)
#   ./scripts/build_release.sh --help       # Help

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ANDROID_DIR="$REPO_ROOT/android"
VERSION="0.5.0-three-phone-validated"
COMMIT="$(git -C "$REPO_ROOT" rev-parse --short HEAD)"

SIGN=false
if [[ "${1:-}" == "--sign" ]]; then
    SIGN=true
elif [[ "${1:-}" == "--help" ]]; then
    cat <<EOF
Usage: $0 [--sign] [--help]

Build DropNet Android APK for release.

Options:
  --sign    Also prompt for keystore and sign release APK
  --help    Show this help

Prerequisites:
  - JDK 17 (openjdk-17-jdk)
  - Android SDK (android-36, build-tools 36.1.0, platform-tools)
  - ANDROID_HOME and JAVA_HOME set

Output:
  - app/build/outputs/apk/debug/app-debug.apk
  - app/build/outputs/apk/release/app-release.apk (if --sign)
EOF
    exit 0
fi

echo "🔨 DropNet Build Release — $VERSION ($COMMIT)"
echo "   Repo: $REPO_ROOT"
echo "   Android dir: $ANDROID_DIR"

# Check prerequisites
check_cmd() {
    if ! command -v "$1" &> /dev/null; then
        echo "❌ Missing: $1"
        return 1
    fi
    echo "✅ Found: $1"
    return 0
}

echo ""
echo "📋 Checking prerequisites..."
check_cmd java || { echo "Install: sudo apt install openjdk-17-jdk"; exit 1; }
check_cmd adb || { echo "Install Android SDK platform-tools"; exit 1; }
check_cmd gradle || true  # wrapper will be used

# Check JAVA_HOME
if [[ -z "${JAVA_HOME:-}" ]]; then
    # Try to find it
    if [[ -d "/usr/lib/jvm/java-17-openjdk-amd64" ]]; then
        export JAVA_HOME="/usr/lib/jvm/java-17-openjdk-amd64"
        echo "✅ JAVA_HOME set to $JAVA_HOME"
    else
        echo "⚠️  JAVA_HOME not set. Trying common locations..."
        for d in /usr/lib/jvm/java-17-openjdk* /usr/lib/jvm/jdk-17*; do
            if [[ -d "$d" ]]; then
                export JAVA_HOME="$d"
                echo "✅ JAVA_HOME set to $JAVA_HOME"
                break
            fi
        done
    fi
fi

# Check ANDROID_HOME
if [[ -z "${ANDROID_HOME:-}" ]]; then
    if [[ -d "$HOME/Android/Sdk" ]]; then
        export ANDROID_HOME="$HOME/Android/Sdk"
        echo "✅ ANDROID_HOME set to $ANDROID_HOME"
    else
        echo "❌ ANDROID_HOME not set. Install Android SDK first."
        exit 1
    fi
fi

cd "$ANDROID_DIR"

# Make gradlew executable
chmod +x gradlew

echo ""
echo "🧪 Running core tests (JVM)..."
./gradlew :core:test --no-daemon
echo "✅ Core tests passed"

echo ""
echo "📦 Building debug APK..."
./gradlew :app:assembleDebug --no-daemon
DEBUG_APK="$ANDROID_DIR/app/build/outputs/apk/debug/app-debug.apk"
if [[ -f "$DEBUG_APK" ]]; then
    echo "✅ Debug APK: $DEBUG_APK"
    ls -lh "$DEBUG_APK"
else
    echo "❌ Debug APK not found"
    exit 1
fi

echo ""
echo "📦 Building debug AndroidTest APK..."
./gradlew :app:assembleDebugAndroidTest --no-daemon
TEST_APK="$ANDROID_DIR/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk"
if [[ -f "$TEST_APK" ]]; then
    echo "✅ Test APK: $TEST_APK"
    ls -lh "$TEST_APK"
fi

if [[ "$SIGN" == true ]]; then
    echo ""
    echo "🔐 Building RELEASE APK (requires keystore)..."

    if [[ ! -f "$ANDROID_DIR/app/keystore.properties" ]]; then
        echo "Creating keystore.properties template..."
        cat > "$ANDROID_DIR/app/keystore.properties" <<EOF
storeFile=../dropnet-release.jks
storePassword=CHANGE_ME
keyAlias=dropnet
keyPassword=CHANGE_ME
EOF
        echo "⚠️  Edit $ANDROID_DIR/app/keystore.properties with real values"
        echo "   Then generate keystore: keytool -genkey -v -keystore ../dropnet-release.jks -keyalg RSA -keysize 2048 -validity 10000 -alias dropnet"
        exit 1
    fi

    ./gradlew :app:assembleRelease --no-daemon
    RELEASE_APK="$ANDROID_DIR/app/build/outputs/apk/release/app-release.apk"
    if [[ -f "$RELEASE_APK" ]]; then
        echo "✅ Release APK: $RELEASE_APK"
        ls -lh "$RELEASE_APK"
    fi
fi

echo ""
echo "🎉 BUILD COMPLETE"
echo "   Version: $VERSION"
echo "   Commit: $COMMIT"
echo ""
echo "📱 Debug APK (per test 3 telefoni):"
echo "   $DEBUG_APK"
echo ""
echo "📋 Prossimi passi:"
echo "   1. Installa su 3 telefoni: adb install -r $DEBUG_APK"
echo "   2. Segui TEST_PLAN_3_PHONES.md"
echo "   3. Se tutti SUCCESS → git tag -a v$VERSION -m \"Three-phone relay validated\""
echo "   4. GitHub Release con APK + report campagna"