# SPDX-License-Identifier: GPL-3.0-or-later
import argparse
import asyncio
import os
import subprocess
import time

from bumble.device import Device
from bumble.hci import Address
from bumble.transport import open_transport
from exchange import close_exchange, exchange
from gatt_link import Link, Profile

RUNNER = 'org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation'


def adb(*args):
    return subprocess.check_output(['adb', *args], text=True, timeout=8)


def require_bench():
    if (os.environ.get('ANDROID_SERIAL') != 'emulator-5576'
            or os.environ.get('ADB_SERVER_SOCKET') != 'tcp:localhost:5047'
            or adb('emu', 'avd', 'name').splitlines()[:1] != ['DropNet']):
        raise RuntimeError('expected the disposable DropNet emulator from testbed/env.sh')


def verify_log(log, role, mtu, scenario='echo'):
    sent, received = (4, 4)
    if scenario == 'close':
        sent, received = (1, 0) if role == 'central' else (2, 1)
    if not any(line.startswith(f'ble {role} mtu={mtu} sent={sent} received={received} ') and line.endswith(' MOVED')
               for line in log.splitlines()):
        raise ValueError('missing Android link evidence')


async def encounter(role, profile, mtu, scenario):
    require_bench()
    started = time.monotonic()
    print('Android', role, 'MTU', mtu, scenario)
    adb('logcat', '-c')
    adb('shell', f"run-as org.dropnet.demo sh -c 'echo {role} {mtu} {scenario} > cache/ble-check'")
    proc = await asyncio.create_subprocess_exec(
        'adb', 'shell', 'am', 'instrument', '-w', '-r', '-e', 'disposable', 'true',
        '-e', 'only', 'platform', RUNNER, stdout=asyncio.subprocess.PIPE)
    result = asyncio.create_task(proc.stdout.read())
    try:
        async with await open_transport('android-netsim') as hci:
            device = Device.with_hci('DropNet', Address('F0:F1:F2:F3:F4:F5'), hci.source, hci.sink)
            await device.power_on()
            link = Link(device, profile, mtu)

            async def run():
                if role == 'peripheral':
                    await link.central()
                else:
                    await link.peripheral()
                trial_exchange = close_exchange if scenario == 'close' else exchange
                await trial_exchange(link, role)

            trial = asyncio.create_task(run())
            try:
                await asyncio.wait([trial, result], return_when=asyncio.FIRST_COMPLETED)
                if result.done() and b'dropnet_status=passed' not in result.result():
                    raise RuntimeError(result.result().decode())
                await trial
                if b'dropnet_status=passed' not in await result or await proc.wait() != 0:
                    raise RuntimeError(result.result().decode())
            finally:
                trial.cancel()
                await asyncio.gather(trial, return_exceptions=True)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        result.cancel()
        await asyncio.gather(result, return_exceptions=True)
        log = adb('logcat', '-d', '-v', 'raw', 'DropNetTest:I', '*:S')
        print(log.strip())
    verify_log(log, role, mtu, scenario)
    print(f'PASS Android {role} MTU {mtu} {scenario} in {time.monotonic() - started:.1f}s')


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--role', choices=['central', 'peripheral'])
    parser.add_argument('--scenario', choices=['echo', 'close'])
    parser.add_argument('--mtu', type=int, choices=[23, 517])
    for field in ('service', 'rx', 'tx'):
        parser.add_argument('--' + field, default=getattr(Profile, field))
    options = vars(parser.parse_args())
    role = options.pop('role')
    mtu = options.pop('mtu')
    scenario = options.pop('scenario')
    profile = Profile(**options)
    for case in ([scenario] if scenario else ['echo', 'close']):
        for side in ([role] if role else ['peripheral', 'central']):
            sizes = [23, 517] if case == 'echo' else [517]
            for size in ([mtu] if mtu else sizes):
                async with asyncio.timeout(65):
                    await encounter(side, profile, size, case)


if __name__ == '__main__':
    asyncio.run(main())
