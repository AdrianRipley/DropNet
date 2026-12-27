# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline: set DROPNET_SOURCES to the folder containing the five verified source archives."""
import ast
import asyncio
import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from dropnet_node import app, frames
from dropnet_node.api import LinkKind, Outcome, SendResult
from dropnet_node.links.framing import Framing
from dropnet_node.links.network import NetworkLink
from dropnet_node.node import Node
from scripts.make_carrier import NODE, build

PYTHON = [sys.executable, '-I', '-S']
SOURCES = os.environ.get('DROPNET_SOURCES')


class IdentityTest(unittest.TestCase):
    def test_carrier_does_not_even_try_to_import_cryptography(self):
        subprocess.run([*PYTHON, '-c', """
import sys, tempfile
from pathlib import Path

def check(event, args):
    if event == 'import' and args[0].split('.')[0] == 'cryptography':
        raise AssertionError(args[0])

sys.addaudithook(check)
sys.path.insert(0, sys.argv[1])
from dropnet_node import app
with tempfile.TemporaryDirectory() as root:
    app.Program(Path(root), app.Options(carrier=True)).close()
""", NODE], check=True)

    def test_missing_before_creating_or_changing_a_folder(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'new'
            for lang in ('it', 'en', 'fr', 'es', 'de', 'pt'):
                result = subprocess.run([sys.executable, '-S', '-m', 'dropnet_node', 'run', '--folder', folder],
                                        cwd=NODE, env=dict(os.environ, LC_ALL=lang, PYTHONPATH=''),
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertIn('cryptography', result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                if lang == 'it':
                    self.assertFalse(folder.exists())
                    folder.mkdir(mode=0o755)
                    mode = folder.stat().st_mode
                else:
                    self.assertEqual(folder.stat().st_mode, mode)
                    self.assertEqual(list(folder.iterdir()), [])


@unittest.skipUnless(SOURCES, 'set DROPNET_SOURCES to test the standalone build offline')
class CarrierFileTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.file = build(cls.root / 'program folder', Path(SOURCES))
        cls.env = dict(os.environ, XDG_DATA_HOME=tmp.name, LC_ALL='C', BROWSER='true', DISPLAY='', WAYLAND_DISPLAY='')

    def command(self, *args, status=0):
        result = subprocess.run([*PYTHON, self.file, *args], env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stdout + result.stderr

    def test_even_an_explicit_folder_cannot_erase_an_identity(self):
        folder = self.root / 'identity'
        Node(folder).close()
        keys = (folder / 'keys.bin').read_bytes()
        self.command('erase', '--yes', '--folder', folder, status=3)
        self.assertEqual((folder / 'keys.bin').read_bytes(), keys)

    def test_reject_modified_sources(self):
        with tempfile.TemporaryDirectory() as root:
            name = (NODE / 'scripts/carrier.sha256').read_text('ascii').split()[1]
            (Path(root) / name).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                build(self.root, Path(root))

    def test_archive(self):
        self.assertEqual(self.file.name, f'dropnet-carrier-{app.VERSION}.pyz')
        self.assertEqual(self.file.read_bytes(), build(self.root, Path(SOURCES)).read_bytes())
        self.assertTrue(self.file.read_bytes().startswith(b'#!/usr/bin/env python3\n'))
        self.assertTrue(os.access(self.file, os.X_OK))
        with zipfile.ZipFile(self.file) as archive:
            ast.parse(archive.read('__main__.py'), feature_version=(3, 8))
            self.assertEqual({name.split('/')[0] for name in archive.namelist()},
                             {'LICENSE', 'licenses', '__main__.py', 'dropnet_node', 'ifaddr', 'dbus_fast', 'zeroconf',
                              'bleak', 'typing_extensions.py'})
            self.assertEqual({name.split('/')[2] for name in archive.namelist()
                              if name.startswith('bleak/backends/') and name.count('/') > 2}, {'bluezdbus'})
            self.assertEqual(len([n for n in archive.namelist() if n.startswith('licenses/')]), 5)
            self.assertFalse(any(n.endswith(('.so', '.pyc')) for n in archive.namelist()))
        subprocess.run([*PYTHON, '-c', '''
import importlib.util, runpy, sys, types
assert all(importlib.util.find_spec(m) is None for m in ('dbus_fast', 'zeroconf', 'ifaddr', 'cryptography',
                                                        'bleak', 'typing_extensions'))
sys.path.insert(0, sys.argv[1])
import dbus_fast.aio, zeroconf.asyncio, ifaddr, bleak, typing_extensions
import bleak.backends.bluezdbus.scanner, bleak.backends.bluezdbus.client
assert "cryptography" not in sys.modules
cli = sys.modules['dropnet_node.cli'] = types.ModuleType('cli')
cli.main = lambda args: args
sys.argv.pop(0)
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
except SystemExit as result:
    assert result.code == ['run', '--carrier'], result.code
else:
    raise AssertionError("entry point did not call main")
''', self.file], check=True)
        for command in ('code', 'send', 'add'):
            self.assertIn('only carries', self.command(command, status=1))

    @unittest.skipUnless(sys.platform == 'linux' and shutil.which('systemctl'), 'needs systemctl')
    def test_service_preview_only(self):
        unit = self.command('service', 'install', status=1)
        self.assertIn(f'ExecStart={sys.executable} -I -S "{self.file}" run', unit)
        self.assertIn(f'"{self.file}"', next(l for l in unit.splitlines() if 'BindReadOnlyPaths=' in l))
        self.assertIn('dropnet-carrier.service', unit)

    async def bluetooth(self, fake, peer):
        session = peer.open(True, 'carrier', LinkKind.BLUETOOTH)
        codec = Framing(517)
        with await fake.subscribe(1, 517) as sock:
            session.start()
            while session.closed is None:
                if raw := session.poll():
                    for value in codec.split(raw):
                        self.assertTrue(await fake.write(1, value, 517))
                elif session.closed is None:
                    value = await asyncio.get_running_loop().sock_recv(sock, 513)
                    self.assertTrue(value)
                    if frame := codec.feed(value):
                        session.received(frame)
            self.assertEqual(session.end(), Outcome.MOVED)

    @unittest.skipUnless(sys.platform == 'linux' and shutil.which('dbus-daemon') and
                         importlib.util.find_spec('dbus_fast'), 'needs Linux, dbus-daemon and dbus-fast')
    async def test_carry(self):
        from bluez_fake import FakeBlueZ

        fake = FakeBlueZ()
        await fake.start()
        self.addAsyncCleanup(fake.stop)
        a, b = Node(self.root / 'a'), Node(self.root / 'b')
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        _, contact = a.add_contact('B', b.me.code(), True)
        b.add_contact('A', a.me.code(), True)
        self.assertEqual(a.send(contact.id, 'by the bridge'), SendResult.SAVED)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        folder = self.root / 'dropnet-carrier'
        process = await asyncio.create_subprocess_exec(*PYTHON, self.file, 'run', '--loopback', '--port', str(port),
                                                       env=dict(self.env, DBUS_SYSTEM_BUS_ADDRESS=fake.address),
                                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            async with asyncio.timeout(10):
                while not {'StartDiscovery', 'RegisterAdvertisement'} <= set(fake.calls) or not (folder / app.PAGE).exists():
                    self.assertIsNone(process.returncode)
                    await asyncio.sleep(.02)
                self.assertIn('only carries', await asyncio.to_thread(self.command, 'status'))
                await asyncio.to_thread(self.command, 'open')
                events = []
                link = NetworkLink(a, events.append, peers=[('127.0.0.1', port)], loopback=True)
                await link.start()
                try:
                    while not any(line.endswith(Outcome.MOVED.value) for line in events):
                        await asyncio.sleep(.02)
                finally:
                    await link.stop()
                await self.bluetooth(fake, b)
                b.maintain()
                self.assertEqual(b.overview().unread, 1)
        finally:
            if process.returncode is None:
                process.terminate()
            out, err = await asyncio.wait_for(process.communicate(), 5)
            self.assertEqual(process.returncode, 0, (out, err))
        self.assertIn('StopDiscovery', fake.calls)
        self.assertIn('UnregisterAdvertisement', fake.calls)
        self.assertFalse((folder / app.PAGE).exists())
        self.assertFalse((folder / 'keys.bin').exists())
        self.assertFalse((self.root / 'dropnet').exists())
        first, second = self.root / 'first', self.root / 'second'
        await asyncio.to_thread(self.command, 'export', first)
        self.assertEqual(len(list(frames.read_file(first.read_bytes()))), 1)
        await asyncio.to_thread(self.command, 'erase', '--yes')
        self.assertFalse((folder / 'node.db').exists())
        program = app.Program(folder, app.Options(carrier=True))
        try:
            self.assertEqual(program.node.overview().carried, 0)
        finally:
            program.close()
        await asyncio.to_thread(self.command, 'import', first)
        await asyncio.to_thread(self.command, 'export', second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
