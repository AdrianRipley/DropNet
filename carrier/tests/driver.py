# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the real JSON driver, including a damaged suffix and a clock rollback."""
import base64
import hashlib
import json
import socket
import subprocess
import sys
import tempfile
import time

with tempfile.TemporaryDirectory(dir="build") as root:
    with subprocess.Popen([sys.executable, "-B", "host/interop.py", root], text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as node:
        def command(do, **fields):
            print(json.dumps(dict(do=do, **fields)), file=node.stdin, flush=True)
            out = json.loads(node.stdout.readline())
            assert "error" not in out, out
            return out

        expires = int(time.time() // 3600) + 4
        item = b"\xd4" + bytes(16) + expires.to_bytes(4, "big") + bytes(480)
        data = b"DropNet4" + len(item).to_bytes(2, "big") + item
        result = command("import", data=base64.b64encode(data + b"\x00").decode())
        assert result == dict(damaged=True, refused=0, stored=1, known=0)
        assert base64.b64decode(command("export")["data"]) == data
        assert command("import", data=base64.b64encode(data).decode())["known"] == 1
        assert command("overview")["carried"] == 1
        command("advance", ms=4 * 3600000)
        assert command("overview")["carried"] == 0
        command("wall", ms=-4 * 3600000)
        assert command("overview")["carried"] == 0
        command("maintain")
        assert command("export")["items"] == 0

        # Every peer of this loopback driver has the same address. Four
        # encounters exhaust that address's attempts even with no stores.
        port = command("listen")["port"]
        def send(conn, raw):
            conn.sendall(len(raw).to_bytes(2, "big") + raw)

        def receive(stream):
            n = int.from_bytes(stream.read(2), "big")
            assert n
            return stream.read(n)

        for expected in [64, 64, 64, 64, 0]:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as conn, conn.makefile("rb") as stream:
                # Empty inventory on both sides.
                send(conn, b"\x01\x04" + bytes(16) + hashlib.sha256(b"DropNet/inv/4" + bytes(8)).digest()[:8])
                hello = receive(stream)
                assert int.from_bytes(hello[16:18], "big") == expected
                assert receive(stream) == b"\x09"
                for _ in range(expected):
                    send(conn, b"\x06" + item)
                    ack = receive(stream)
                    assert ack[0] == 7 and ack[17] == 0
                send(conn, b"\x09")
            command("settle")
        node.stdin.close()
        assert node.wait(timeout=5) == 0
        print("JSON driver, file recovery, clock rollback and reconnect quota passed")
