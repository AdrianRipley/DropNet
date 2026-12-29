# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the C parsers with the Python node on reproducible synthetic inputs."""
import ctypes as c
from pathlib import Path
import random
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "node"))
from dropnet_node.frames import decode, read_file

lib = c.CDLL(str(root / "carrier/build/fixtures.so"))
lib.canonical.argtypes = [c.c_char_p, c.c_uint, c.c_void_p]
out = c.create_string_buffer(1024)
items = []


@c.CFUNCTYPE(c.c_bool, c.c_void_p, c.c_void_p, c.c_size_t)
def visit(_, raw, size):
    items.append(c.string_at(raw, size))
    return True


lib.dn_file.argtypes = [c.c_char_p, c.c_size_t, type(visit), c.c_void_p]
lib.dn_file.restype = c.c_bool


def frame(data):
    n = lib.canonical(data, len(data), out)
    actual = None if n < 0 else out.raw[:n]
    try:
        expected = decode(data).encode()
    except ValueError:
        expected = None
    return actual == expected


def file(data):
    items.clear()
    ok = lib.dn_file(data, len(data), visit, None)
    prefix = []
    try:
        prefix.extend(item.raw for item in read_file(data))
        valid = True
    except ValueError:
        valid = False
    return ok == valid and items == prefix


def mutate(data, start):
    at = rng.choice((start, start + 1, rng.randrange(len(data) + 1)))
    change = rng.randrange(6)
    if change == 0:
        return data[:at]
    if change == 1:
        return data[:at] + rng.randbytes(1) + data[at + 1:]
    if change == 2:
        return data[:at] + data[at + 1:]
    if change == 3:
        return data[:at] + rng.randbytes(rng.randrange(1, 40)) + data[at:]
    if change == 4:
        return rng.randbytes(rng.randrange(1027))
    return data


seed = int(sys.argv[1]) if len(sys.argv) > 1 else 246813579
rng = random.Random(seed)
rounds = 10000
for i in range(rounds):
    env = b"\xd4" + rng.randbytes(rng.choice((500, 1012)))
    receipt = b"\xa4" + rng.randbytes(52)
    exponent = rng.randrange(8)
    frames = (
        b"\x01\x04" + rng.randbytes(13) + bytes([rng.randrange(33)]) + rng.randbytes(rng.randrange(10, 49)),
        bytes([2, exponent]) + rng.randbytes(4 << exponent),
        b"\x03" + rng.randbytes(rng.randrange(1, 17)),
        b"\x04\x01" + b"".join(k.to_bytes(4, "big") for k in range(rng.randrange(256))),
        b"\x05\x01" + rng.randbytes(rng.randrange(1023)),
        b"\x06" + env, b"\x07" + rng.randbytes(16) + bytes([rng.randrange(3)]),
        b"\x08" + receipt * rng.randrange(1, 20), b"\x09",
    )
    data = b"DropNet4"
    for raw in rng.choices((env, receipt, rng.randbytes(31)), k=rng.randrange(1, 6)):
        start = len(data)
        data += len(raw).to_bytes(2, "big") + raw
    for check, sample in ((frame, mutate(frames[i % 9], 0)), (file, mutate(data, start))):
        if not check(sample):
            raise AssertionError((seed, i, check.__name__, sample.hex()))

# Unknown items count towards the limit. The damaged suffix is ignored only at the cap.
for count in (99999, 100000):
    if not file(b"DropNet4" + b"\0\1x" * count + b"\0"):
        raise AssertionError(("file limit", count))
print(f"Seed {seed}: C and Python agree on {rounds} frames and {rounds + 2} files")
