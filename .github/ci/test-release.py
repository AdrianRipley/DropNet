# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline Linux checks for the release jobs, run from the root of a Git checkout."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ci = Path(__file__).resolve().parent


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def test_disagreement(self):
        original = Path.read_text
        for file, field in (("app.py", "VERSION"), ("project.yml", "MARKETING_VERSION"),
                            ("Frames.kt", "MAX_FRAME_BYTES"), ("Limits.kt", "CARRIED"),
                            ("ValueCodec.swift", "maxValue"), ("Policy.swift", "total")):
            def changed(path, *args, **kwargs):
                data = original(path, *args, **kwargs)
                if path.name != file:
                    return data
                return re.sub(rf"""\b({field}\s*[:=]\s*['"]?)(\d)""", r"\g<1>9\2", data)
            with self.subTest(file=file), patch.object(Path, "read_text", changed):
                with self.assertRaisesRegex(SystemExit, "expected .*found"):
                    runpy.run_path(str(ci / "check-shared.py"))

    def test_emulator(self):
        (self.work / "protocol").symlink_to(Path("protocol").resolve())
        android = self.work / "android"
        android.mkdir()
        adb = self.work / "adb"
        adb.write_text("""#!/bin/bash
case "$*" in
    get-serialno) echo "$SERIAL" ;;
    'shell am instrument '*)
        echo 'INSTRUMENTATION_RESULT: dropnet_status=passed'
        if [[ $* == *ReleaseSmoke && $TRUNCATE == yes ]]; then exit 0; fi
        echo 'INSTRUMENTATION_CODE: -1' ;;
esac
""")
        adb.chmod(0o700)

        def run(verify, serial="emulator-test", truncate="no"):
            env = dict(os.environ, PATH=f"{self.work}:/usr/bin", SERIAL=serial, TRUNCATE=truncate)
            return subprocess.run(["bash", ci / "instrument.sh", verify], cwd=android,
                                  env=env, capture_output=True)

        full = run("success")
        self.assertEqual(full.returncode, 0, full.stderr)
        self.assertEqual(full.stdout.count(b"dropnet_status=passed"), 5)
        self.assertNotEqual(run("success", serial="other").returncode, 0)
        debug = run("failure")
        self.assertEqual(debug.returncode, 0, debug.stderr)
        self.assertEqual(debug.stdout.count(b"dropnet_status=passed"), 4)
        self.assertNotEqual(run("success", truncate="yes").returncode, 0)

    def test_bundle(self):
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        env = dict(os.environ, GITHUB_SHA=sha, RUNNER_TEMP=str(self.work), LC_ALL="C")

        def artifact(name, *files):
            directory = self.work / "built" / name
            directory.mkdir(parents=True)
            with (directory / "SHA256SUMS").open("w") as sums:
                for file in files:
                    data = f"Unsigned candidate from {sha}\n".encode()
                    (directory / file).write_bytes(data)
                    print(hashlib.sha256(data).hexdigest(), file, sep="  ", file=sums)
            return directory

        artifact(f"unsigned-android-{sha}", "app-release-unsigned.apk", "BUILD.txt")
        artifact("dropnet-carrier", "dropnet-carrier-test.pyz")
        for os_name in ("macos-26", "macos-26-intel"):
            artifact(f"dropnet-apple-unsigned-{os_name}", "DropNet-unsigned.ipa",
                     "DropNet-macOS-unsigned.zip", "DropNet-macOS.zip")
        for target in ("linux-x86_64", "linux-arm64"):
            artifact(f"dropnet-{target}", f"dropnet-test-{target}")
        windows = artifact("dropnet-windows-x64", "dropnet-test-windows-x64.exe")
        gather = ["bash", ci / "gather.sh"]
        subprocess.run(gather, env=env, capture_output=True, check=True)
        bundle = self.work / "candidates"
        sums = (bundle / "SHA256SUMS").read_text()
        self.assertEqual(len(sums.splitlines()), 11)
        self.assertIn("source.tar.gz", sums)
        self.assertNotIn("DropNet-macOS.zip", sums)
        bundle.rename(self.work / "good")
        (windows / "dropnet-test-windows-x64.exe").write_bytes(b"changed")
        bad = subprocess.run(gather, env=env, capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn(b"FAILED", bad.stdout)

    def test_advisories(self):
        def answer(request, timeout):
            queries = json.loads(request.data)["queries"]
            if "page_token" in queries[0]:
                self.assertEqual(len(queries), 1)
                results = [{"vulns": [{"id": "TEST-1"}]}]
            else:
                results = [{"next_page_token": "more"}] + [{}] * (len(queries) - 1)
            return io.BytesIO(json.dumps({"results": results}).encode())

        output = io.StringIO()
        with patch("urllib.request.urlopen", answer), redirect_stdout(output):
            runpy.run_path(str(ci / "audit.py"), run_name="__main__")
        self.assertIn("TEST-1", output.getvalue())
        with patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"results":[]}')), \
                redirect_stdout(output), self.assertRaises(ValueError):
            runpy.run_path(str(ci / "audit.py"), run_name="__main__")


if __name__ == "__main__":
    unittest.main()
