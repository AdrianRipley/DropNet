# SPDX-License-Identifier: GPL-3.0-or-later
"""Can a neighbour with a few addresses keep the others away? Loopback only.

usage: a_slots.py ADDRESSES SECONDS [always]   (ADDRESSES 0 = no attack)
"""
import asyncio
import sys
import time

import lib

count, seconds, *flags = sys.argv[1:]
count, seconds = int(count), int(seconds)
V, H = 47611, 47612


async def hold(source):
    while True:
        try:
            reader, writer = await asyncio.open_connection('127.0.0.1', V, local_addr=(source, 0))
            await reader.read()  # says nothing; waits for the node to give up
            writer.close()
        except OSError:
            pass
        await asyncio.sleep(.02)


async def main():
    victim = lib.start('victim', V, 'nomdns', *flags)
    tasks = [asyncio.create_task(hold(f'127.0.0.{n + 2}')) for n in range(count)]
    await asyncio.sleep(3)
    honest = lib.start('honest', H, 'nomdns', f'peer={V}', *flags)
    began, first, full, samples = time.monotonic(), None, 0, 0
    while time.monotonic() - began < seconds:
        await asyncio.sleep(.5)
        m = lib.last(victim)
        samples += 1
        full += m['node_full']
        if first is None and m['counters']['encounters_done']:
            first = time.monotonic() - began
            if not count:
                break
    for task in tasks:
        task.cancel()
    m, h = lib.last(victim), lib.last(honest)
    print(f'addresses={count} limits={"always" if flags else "phone"} seconds={seconds} '
          f'first_complete_encounter={"never" if first is None else f"{first:.1f} s"} '
          f'victim done={m["counters"]["encounters_done"]} broken={m["counters"]["encounters_broken"]} '
          f'node_full_samples={full}/{samples} honest_events={h["events"]}')
    print('victim', lib.brief(m))
    print('exit', lib.stop(honest), lib.stop(victim))

asyncio.run(main())
