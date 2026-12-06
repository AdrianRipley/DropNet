#!/usr/bin/env python3
"""
Verify DropNet Pipeline — Esegue controlli completi in sequenza.

Usage:
    python3 scripts/verify_pipeline.py              # Tutto
    python3 scripts/verify_pipeline.py --fast       # Solo test unitari + demo
    python3 scripts/verify_pipeline.py --campaign   # Include campagna completa
"""

import subprocess
import sys
import os
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
SIMULATOR_DIR = REPO_ROOT / "simulator"
ANDROID_DIR = REPO_ROOT / "android"

def run(cmd, cwd=None, description=""):
    """Esegue comando e restituisce (success, output)."""
    print(f"\n{'='*60}")
    print(f"🔧 {description or cmd}")
    print(f"{'='*60}")
    try:
        result = subprocess.run(
            cmd, shell=True, cwd=cwd or REPO_ROOT,
            capture_output=True, text=True, timeout=300
        )
        if result.stdout:
            print(result.stdout[-2000:])  # Ultime 2000 char
        if result.stderr:
            print("STDERR:", result.stderr[-1000:])
        return result.returncode == 0, result
    except subprocess.TimeoutExpired:
        print(f"❌ TIMEOUT ({cmd})")
        return False, None
    except Exception as e:
        print(f"❌ ERROR: {e}")
        return False, None

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Verify DropNet pipeline")
    parser.add_argument("--fast", action="store_true", help="Solo test unitari + demo")
    parser.add_argument("--campaign", action="store_true", help="Include campagna completa")
    parser.add_argument("--android", action="store_true", help="Test Android (serve JDK+SDK)")
    args = parser.parse_args()

    print("🔍 DropNet Pipeline Verification")
    print(f"   Repo: {REPO_ROOT}")
    print(f"   Fast: {args.fast}, Campaign: {args.campaign}, Android: {args.android}")

    results = {}

    # 1. Simulator unit tests (sempre)
    ok, _ = run(
        "python3 -m unittest discover -s tests -v",
        cwd=SIMULATOR_DIR,
        description="Simulator unit tests (66 test)"
    )
    results["simulator_tests"] = ok

    if not ok:
        print("\n❌ Unit tests FALLITI — stop")
        return 1

    # 2. Local UDP demo (sempre)
    ok, _ = run(
        "python3 scripts/run_local_demo.py",
        cwd=SIMULATOR_DIR,
        description="Local UDP demo (processi + SQLite + restart)"
    )
    results["local_demo"] = ok

    if not ok:
        print("\n❌ Local demo FALLITO — stop")
        return 1

    # 3. Campaign (opzionale)
    if args.campaign or not args.fast:
        campaign_dir = SIMULATOR_DIR / "scripts" / "outputs" / "verify-campaign"
        ok, _ = run(
            f"python3 scripts/run_experiments.py --output {campaign_dir}",
            cwd=SIMULATOR_DIR,
            description="Full experimental campaign (2160 run)"
        )
        results["campaign"] = ok

        if ok:
            ok, _ = run(
                f"python3 scripts/validate_campaign.py {campaign_dir}",
                cwd=SIMULATOR_DIR,
                description="Validate campaign vs baselines"
            )
            results["validation"] = ok

    # 4. Android tests (opzionale, serve JDK+SDK)
    if args.android:
        ok, _ = run(
            "./gradlew :core:test --no-daemon",
            cwd=ANDROID_DIR,
            description="Android core tests (JVM)"
        )
        results["android_core"] = ok

        ok, _ = run(
            "./gradlew :app:assembleDebug :app:assembleDebugAndroidTest --no-daemon",
            cwd=ANDROID_DIR,
            description="Build APK debug + AndroidTest"
        )
        results["android_build"] = ok

    # Summary
    print(f"\n{'='*60}")
    print("📊 VERIFICATION SUMMARY")
    print(f"{'='*60}")
    all_ok = True
    for name, ok in results.items():
        status = "✅ PASS" if ok else "❌ FAIL"
        print(f"   {name:20s} : {status}")
        if not ok:
            all_ok = False

    print(f"\n{'✅ ALL CHECKS PASSED' if all_ok else '❌ SOME CHECKS FAILED'}")
    return 0 if all_ok else 1

if __name__ == "__main__":
    sys.exit(main())