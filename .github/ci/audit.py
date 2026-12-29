# SPDX-License-Identifier: GPL-3.0-or-later
"""Report published OSV advisories for the public dependencies pinned in this tree."""
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET


def dependencies():
    # The reviewed wheels include both desktop platforms and the Bluetooth bench.
    for line in Path(".github/ci/wheels.sha256").read_text().splitlines():
        name, version, _ = line.split()[1].split("-", 2)
        yield "PyPI", name.replace("_", "-"), version
    metadata = ET.parse("android/gradle/verification-metadata.xml")
    for item in metadata.findall(".//{*}component"):
        yield "Maven", f"{item.get('group')}:{item.get('name')}", item.attrib["version"]
    for pin in json.loads(Path("apple/DropNetCore/Package.resolved").read_text())["pins"]:
        # The advisory database names Swift packages without a scheme.
        yield "SwiftURL", pin["location"].removesuffix(".git").split("://", 1)[-1], pin["state"]["version"]
    for path in Path(".github").rglob("*.yml"):
        # A sub-action such as cache/restore shares the repository's commit.
        source = path.read_text()
        for pattern in (r"uses:\s+([\w.-]+/[\w.-]+)(?:/[\w./-]+)?@([0-9a-f]{40})",
                        r"repository:\s+([\w.-]+/[\w.-]+)\s+ref:\s+([0-9a-f]{40})"):
            for name, commit in re.findall(pattern, source):
                yield "Git", name, commit


def report():
    pins = sorted(set(dependencies()))
    if {kind for kind, _, _ in pins} != {"PyPI", "Maven", "SwiftURL", "Git"}:
        raise SystemExit("Incomplete dependency inventory")
    print(f"Checking {len(pins)} dependency pins against OSV. Review matches before updating.\n")
    pending = {}
    for kind, name, version in pins:
        query = {"package": {"ecosystem": kind, "name": name}, "version": version}
        pending[kind, name, version] = {"commit": version} if kind == "Git" else query
    count = 0
    while pending:
        request = Request("https://api.osv.dev/v1/querybatch",
                          json.dumps({"queries": list(pending.values())}).encode(),
                          {"Content-Type": "application/json"})
        with urlopen(request, timeout=60) as response:
            results = json.load(response)["results"]
        more = {}
        for key, result in zip(pending, results, strict=True):
            for entry in result.get("vulns", []):
                code = entry["id"]
                if not re.fullmatch(r"[a-zA-Z0-9:_.-]+", code):
                    raise ValueError("Invalid advisory identifier")
                print(f"- {' '.join(key)} [{code}](https://osv.dev/vulnerability/{code})")
                count += 1
            if token := result.get("next_page_token"):
                more[key] = dict(pending[key], page_token=token)
        pending = more
    print(f"\n{count} advisory matches. An empty result does not establish safety.")


if __name__ == "__main__":
    report()
