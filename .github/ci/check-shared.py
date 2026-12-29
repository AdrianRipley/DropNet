# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the release version, frame sizes and phone limits without building the apps."""
from pathlib import Path
import re
import runpy

root = Path(__file__).resolve().parents[2]
kotlin = root / "android/core/src/main/kotlin/org/dropnet/core"
swift = root / "apple/DropNetCore/Sources"
python = root / "node/dropnet_node"


def read(path, pattern):
    hits = re.findall(pattern, path.read_text("utf-8"), re.MULTILINE)
    if len(hits) != 1:
        raise SystemExit(f"{path.name}: expected one match for {pattern}, found {len(hits)}")
    return hits[0]


def check(label, expected, actual):
    if actual != expected:
        raise SystemExit(f"{label}: expected {expected}, found {actual}")


# Apple marketing versions are numeric. Each platform has its own update counter.
version = read(root / "android/app/build.gradle.kts", r'^\s*versionName\s*=\s*"([^"]+)"')
if not re.fullmatch(r"\d+\.\d+\.\d+(-dev)?", version):
    raise SystemExit(f"Unknown version format: {version}")
check("Python version", version.replace("-dev", ".dev0"),
      read(python / "app.py", r"""^VERSION\s*=\s*['"]([^'"]+)['"]"""))
check("Apple version", version.removesuffix("-dev"),
      read(root / "apple/project.yml", r"^\s*MARKETING_VERSION:\s*(\S+)$"))


def constants(path):
    return {name: int(value) for name, value in re.findall(
        r"^(?:\s*(?:internal )?const val )?(\w+)\s*=\s*([\d_]+)L?\s*$",
        path.read_text("utf-8"), re.MULTILINE)}


frames = constants(python / "frames.py")
android = constants(kotlin / "Frames.kt")
for name in ("VERSION", "MAX_FRAME_BYTES", "TOKENS_PER_LIST", "BITMAP_BYTES", "RECEIPTS_PER_FRAME"):
    check(f"Android {name}", frames[name], android[name])
codec = swift / "DropNetLinks/ValueCodec.swift"
for name, apple, macro in (("MAX_FRAME_BYTES", "maxFrame", "DN_FRAME"),
                           ("MAX_VALUE_BYTES", "maxValue", "DN_VALUE")):
    check(f"Apple {apple}", frames[name], int(read(codec, rf"let {apple}\s*=\s*([\d_]+)")))
    check(macro, frames[name], int(read(root / "carrier/core/carrier.h", rf"^#define {macro}\s+(\d+)$")))
decoder = swift / "DropNetCore/Frames.swift"
check("Apple frame decoder", frames["MAX_FRAME_BYTES"],
      int(read(decoder, r"guard \(1\.\.\.([\d_]+)\)\.contains\(raw.count\)")))
check("Apple hello version", frames["VERSION"], int(read(decoder, r"try r\.byte\(\) == (\d+)")))
check("Android value decoder", frames["MAX_VALUE_BYTES"],
      int(read(kotlin / "GattFrames.kt", r"value.size in 2\.\.([\d_]+)")))

policy = runpy.run_path(str(python / "policy.py"))
limits = constants(kotlin / "Limits.kt")
check("FILE_SEEN", frames["MAX_FILE_ITEMS"], limits["FILE_SEEN"])
check("WINDOW_MILLIS", policy["WINDOW"], limits["WINDOW_MILLIS"])
for field, name in (
    ("envelopes", "CARRIED"), ("receipts", "RECEIPTS"), ("remembered", "OTHER_IDS"),
    ("room", "ROOM"), ("stored", "STORED_PER_WINDOW"), ("share", "NEIGHBOUR_SHARE"),
    ("ceiling", "STORED_CEILING"), ("tries", "TRIED_PER_WINDOW"), ("links", "LINKS"),
    ("file_items", "FILE_ITEMS"), ("peer_tries", "TRIED_PER_NEIGHBOUR"),
    ("new_receipts", "RECEIPTS_PER_WINDOW"), ("incoming", "LINKS_INCOMING"),
    ("per_contact", "DELIVERED_PER_CONTACT"), ("travelling", "ON_THE_WAY"),
    ("delivered", "DELIVERED"),
):
    check(name, getattr(policy["PHONE"], field), limits[name])

# The Swift budget has inline values. Compare only expressions with a clear, unique role.
for name, pattern in (
    ("LINKS", r"\blinks\s*<\s*(\d+)"), ("LINKS_INCOMING", r"\bincoming\s*<\s*(\d+)"),
    ("TRIED_PER_WINDOW", r"let total\s*=\s*([\d_]+)\s*-\s*attempts"),
    ("TRIED_PER_NEIGHBOUR", r"let local\s*=\s*([\d_]+)\s*-\s*attempts"),
    ("ROOM", r"let room\s*=\s*\[(\d+),"),
    ("RECEIPTS_PER_WINDOW", r"return\s+([\d_]+)\s*-\s*receipts\.count"),
):
    check(f"Apple {name}", limits[name], int(read(swift / "DropNetCore/Policy.swift", pattern)))
print(f"Versions and shared constants agree for {version}")
