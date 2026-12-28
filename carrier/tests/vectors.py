# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the actual shared fixtures, including duplicate fields in arrival order."""
import ctypes as c
from hashlib import sha256
from pathlib import Path
import struct

root = Path(__file__).resolve().parents[2]
lib = c.CDLL(str(root / "carrier/build/fixtures.so"))
for function in (lib.reset, lib.seed_item, lib.start, lib.reset_values):
    function.restype = None
out = c.create_string_buffer(1024)
unhex = bytes.fromhex
cases = 0


def sections(file):
    global cases
    name = None
    for line in (root / "protocol/vectors" / (file + ".txt")).read_text().splitlines():
        if line.startswith("["):
            if name:
                yield name, fields
            name, fields = line, []
            cases += 1
        elif line and not line.startswith("#"):
            fields.append(line.split("=", 1))
    if name:
        yield name, fields


def item(raw):
    assert lib.item(raw, len(raw), out)
    return out.raw[:16]


def digest(data):
    return sha256(data).digest()


def synthetic(number):
    num = struct.pack(">I", number)
    token = digest(b"token" + num)[:16]
    expires = struct.pack(">I", 494072 if number < 10000 else 494000 + number // 10000)
    body = b"".join(digest(b"body" + num + struct.pack(">I", i)) for i in range(15))
    env = b"\xd4" + digest(b"DropNet/ack/4" + token)[:16] + expires + body
    receipt = b"\xa4" + expires + digest(body) + token
    return env, receipt


for file in ("envelopes", "invalid_envelopes", "unsupported_envelopes", "deliveries"):
    for name, fields in sections(file):
        values = dict(fields)
        for k, v in fields:
            if k != "envelope":
                continue
            raw = unhex(v)
            body = digest(raw[21:])
            eid = digest(b"DropNet/id/4" + raw[:21] + body)[:16]
            assert item(raw) == eid, name
            assert eid.hex() == values.get("id", eid.hex())
            if "receipt" in values:
                assert body.hex() == values["body_hash"]
                receipt = b"\xa4" + raw[17:21] + body + unhex(values["secret"])
                assert receipt.hex() == values["receipt"] and item(receipt) == eid, name

for file in ("frames", "invalid_frames"):
    for name, fields in sections(file):
        values = dict(fields)
        raw = unhex(values["frame"])
        n = lib.canonical(raw, len(raw), out)
        if file == "frames":
            assert n > 0 and out.raw[:n] == unhex(values.get("same_as", values["frame"])), name
        else:
            assert n == -1, name

for name, fields in sections("values"):
    lib.reset_values()
    size = int(name.split()[2])
    frames = [unhex(v) for k, v in fields if k.startswith("frame_")]
    for k, v in fields:
        if k != "value":
            continue
        value = unhex(v)
        frame = frames[0]
        n = lib.split(frame, len(frame), size, out)
        assert out.raw[:n] == value, name
        n = lib.join(value, len(value), out)
        if n:
            assert n > 0 and out.raw[:n] == frames.pop(0)
    assert not frames

for name, fields in sections("invalid_values"):
    lib.reset_values()
    for i, (_, v) in enumerate(fields):
        value = unhex(v)
        assert (lib.join(value, len(value), out) < 0) == (i == len(fields) - 1), name


@c.CFUNCTYPE(c.c_bool, c.c_void_p, c.c_void_p, c.c_size_t)
def visit(_, raw, size):
    ids.append(item(c.string_at(raw, size)).hex())
    return True


lib.dn_file.restype = c.c_bool
lib.dn_file.argtypes = [c.c_char_p, c.c_size_t, type(visit), c.c_void_p]
for name, fields in sections("files"):
    values = dict(fields)
    ids = []
    data = unhex(values["file"])
    ok = lib.dn_file(data, len(data), visit, None)
    assert ok == (values["damaged"] == "0") and ids == values["items"].split(), name

for file in ("encounters", "invalid_encounters"):
    for name, fields in sections(file):
        values = dict(fields)
        for side, prefix in enumerate(("initiator_", "responder_")):
            lib.reset(side, int(values[prefix + "hour"]), unhex(values[prefix + "nonce"]))
            for field, offset in (("carries", 0), ("receipts", 512), ("remembers", 1536)):
                for slot, number in enumerate(values[prefix + field].split(), offset):
                    raw = synthetic(int(number))[field == "receipts"]
                    lib.seed_item(side, slot, raw, len(raw))
            lib.start(side, *(int(values[prefix + k]) for k in ("room", "space", "listed")))
        for i, (k, v) in enumerate(fields):
            if k not in ("I", "R"):
                continue
            side = int(k == "R")
            raw = unhex(v)
            n = lib.poll_one(side, out)
            assert out.raw[:n] == raw, (name, i, k, n, out.raw[:min(n, 32)].hex(), v[:64])
            assert not lib.receive(1 - side, raw, n), (name, i, k)
        if file == "encounters":
            assert lib.complete(0) and lib.complete(1), name
        else:
            raw = unhex(values["wrong"])
            assert lib.receive(int(values["to"] == "R"), raw, len(raw)), name

print(cases, "shared vector sections passed in 11 files")
