# SPDX-License-Identifier: GPL-3.0-or-later
"""One protocol/interop JSON driver. Only transport, test clocks and JSON live here."""
import asyncio
import base64
import ctypes as c
import json
import os
from pathlib import Path
import secrets
import sys

lib = c.CDLL(str(Path(__file__).resolve().parents[1] / "build" / "host.so"))
lib.host_advance.argtypes = [c.c_int64, c.c_int]
for function in (lib.host_advance, lib.host_sent, lib.host_maintain):
    function.restype = None
HOST = "127.0.0.1"


async def frame(reader):
    n = int.from_bytes(await reader.readexactly(2), "big")
    if not 1 <= n <= 1024:
        raise ValueError("bad length")
    return await reader.readexactly(n)


class Driver:
    def __init__(self, path):
        if not lib.host_open(os.fsencode(Path(path) / "flash")):
            raise OSError("cannot mount carrier store")
        self.server = self.active = None

    async def meet(self, reader, writer, initiator=False):
        if self.active or not lib.host_start(initiator):
            writer.close()
            return dict(closed="busy", outcome="failed")
        self.active = asyncio.current_task()
        out = c.create_string_buffer(1024)
        reading = None
        try:
            while not lib.host_state():
                while n := lib.host_poll(out):
                    writer.write(n.to_bytes(2, "big") + out.raw[:n])
                    await asyncio.wait_for(writer.drain(), 20)
                    lib.host_sent()
                if lib.host_state():
                    break
                reading = reading or asyncio.create_task(frame(reader))
                if (await asyncio.wait([reading], timeout=0.25))[0]:
                    raw = reading.result()
                    reading = None
                    lib.host_receive(raw, len(raw))
        except (EOFError, ValueError, OSError):
            pass
        finally:
            if reading:
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)
            self.active = None
            writer.close()
        done = lib.host_complete()
        return dict(closed="done" if done else "incomplete",
                    outcome="moved" if lib.host_moved() else "idle" if done else "failed")

    async def command(self, do, **args):
        if do == "listen":
            if not self.server:
                self.server = await asyncio.start_server(self.meet, HOST, 0)
            return dict(port=self.server.sockets[0].getsockname()[1])
        if do == "connect":
            return await self.meet(*await asyncio.open_connection(HOST, args["port"]), True)
        if do == "settle":
            while self.active:
                await self.active
            return {}
        if do == "overview":
            return dict(carried=lib.host_count(), travelling=0, unread=0,
                        held_back=0, clock_suspect=False)
        if self.active:
            raise ValueError("link active")
        if do == "maintain":
            lib.host_maintain()
            return dict(next=None)
        if do in ("wall", "advance"):
            lib.host_advance(args["ms"], do == "advance")
            return {}
        if do == "export":
            values = [[], []]
            buf = c.create_string_buffer(1024)
            for i in range(lib.host_slots()):
                n = lib.host_item(i, buf)
                if n < 0:
                    raise OSError("read failure")
                if n:
                    values[n == 53].append(n.to_bytes(2, "big") + buf.raw[:n])
            secrets.SystemRandom().shuffle(values[0])
            items = values[0] + values[1]
            data = b"DropNet4" + b"".join(items)
            return dict(items=len(items), data=base64.b64encode(data).decode())
        if do == "import":
            data = base64.b64decode(args["data"], validate=True)
            counts = (c.c_uint * 3)()
            ok = lib.host_import(data, len(data), counts)
            return dict(refused=counts[0], stored=counts[1], known=counts[2], damaged=not ok)
        raise ValueError("unsupported carrier command")

    async def run(self):
        try:
            while line := await asyncio.to_thread(sys.stdin.buffer.readline, 16 * 1024 * 1024):
                try:
                    result = await self.command(**json.loads(line))
                except Exception as exc:
                    result = dict(error=str(exc))
                print(json.dumps(result), flush=True)
        finally:
            if self.server:
                self.server.close()
                await self.server.wait_closed()
            if self.active:
                self.active.cancel()
                await asyncio.gather(self.active, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(Driver(sys.argv[1]).run())
