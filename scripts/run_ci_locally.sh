#!/bin/bash
# Run CI Locally — Esegue gli stessi controlli della GitHub Actions CI in locale
#
# Usage:
#   ./scripts/run_ci_locally.sh           # Tutto (simulator + android-core + docs)
#   ./scripts/run_ci_locally.sh --fast    # Solo simulator tests + demo
#   ./scripts/run_ci_locally.sh --help    # Help

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SIMULATOR_DIR="$REPO_ROOT/simulator"
ANDROID_DIR="$REPO_ROOT/android"

FAST=false
if [[ "${1:-}" == "--fast" ]]; then
    FAST=true
elif [[ "${1:-}" == "--help" ]]; then
    cat <<EOF
Usage: $0 [--fast] [--help]

Esegue controlli CI in locale (stessi job di GitHub Actions).

Options:
  --fast    Solo simulator unit tests + local demo (veloce, ~1 min)
  --help    Mostra questo help

Jobs eseguiti (default):
  1. simulator: unit tests (66) + local demo + campagna ridotta
  2. android-core: :core:test JVM (serve JDK 17 + Android SDK)
  3. docs-check: link markdown (serve markdown-link-check)

Output:
  - Exit code 0 se tutto PASS, 1 se qualcosa FAIL
  - Log colorati per ogni job
EOF
    exit 0
fi

echo "🔍 DropNet CI Local Runner"
echo "   Repo: $REPO_ROOT"
echo "   Fast mode: $FAST"
echo ""

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

run_job() {
    local name="$1"
    local cmd="$2"
    local cwd="${3:-$REPO_ROOT}"

    echo -e "${BLUE}━━━ $name ━━━${NC}"
    echo -e "${YELLOW}Running:${NC} $cmd"
    echo -e "${YELLOW}Dir:${NC} $cwd"
    echo ""

    if eval "$cmd"; then
        echo -e "${GREEN}✅ $name: PASS${NC}"
        return 0
    else
        echo -e "${RED}❌ $name: FAIL${NC}"
        return 1
    fi
}

FAILED_JOBS=()

# Job 1: Simulator (always)
if ! run_job "Simulator Unit Tests" \
    "python3 -m unittest discover -s tests -v" \
    "$SIMULATOR_DIR"; then
    FAILED_JOBS+=("simulator-tests")
fi

if ! run_job "Simulator Local UDP Demo" \
    "python3 scripts/run_local_demo.py" \
    "$SIMULATOR_DIR"; then
    FAILED_JOBS+=("simulator-demo")
fi

if [[ "$FAST" == false ]]; then
    CI_CAMPAIGN_DIR="$SIMULATOR_DIR/scripts/outputs/ci-local-$(date +%s)"
    if ! run_job "Simulator Campaign (reduced)" \
        "python3 scripts/run_experiments.py --output $CI_CAMPAIGN_DIR --contacts 40,100 --loss 0.0,0.75 --capacity 2048 --seed-count 5" \
        "$SIMULATOR_DIR"; then
        FAILED_JOBS+=("simulator-campaign")
    fi

    if ! run_job "Simulator Campaign Validation" \
        "python3 scripts/validate_campaign.py $CI_CAMPAIGN_DIR" \
        "$SIMULATOR_DIR"; then
        FAILED_JOBS+=("simulator-validation")
    fi
fi

# Job 2: Android Core (if JDK+SDK available)
if [[ "$FAST" == false ]]; then
    if command -v java &> /dev/null && [[ -n "${ANDROID_HOME:-}" ]]; then
        if ! run_job "Android Core Tests (JVM)" \
            "./gradlew :core:test --no-daemon" \
            "$ANDROID_DIR"; then
            FAILED_JOBS+=("android-core")
        fi
    else
        echo -e "${YELLOW}⚠️  Skipping Android Core: JDK 17 or ANDROID_HOME not found${NC}"
        echo "   Install: sudo apt install openjdk-17-jdk"
        echo "   Setup: export ANDROID_HOME=~/Android/Sdk"
    fi
fi

# Job 3: Docs check (if markdown-link-check available)
if [[ "$FAST" == false ]]; then
    if command -v markdown-link-check &> /dev/null; then
        if ! run_job "Documentation Link Check" \
            "markdown-link-check -c .markdown-link-check.json README.md docs/*.md simulator/README.md" \
            "$REPO_ROOT"; then
            FAILED_JOBS+=("docs-check")
        fi
    else
        echo -e "${YELLOW}⚠️  Skipping docs check: markdown-link-check not installed${NC}"
        echo "   Install: npm install -g markdown-link-check"
    fi
fi

# Summary
echo ""
echo -e "${BLUE}━━━ CI SUMMARY ━━━${NC}"

if [[ ${#FAILED_JOBS[@]} -eq 0 ]]; then
    echo -e "${GREEN}✅ ALL JOBS PASSED${NC}"
    exit 0
else
    echo -e "${RED}❌ FAILED JOBS:${NC}"
    for job in "${FAILED_JOBS[@]}"; do
        echo -e "${RED}   - $job${NC}"
    done
    exit 1
fi