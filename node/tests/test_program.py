# SPDX-License-Identifier: GPL-3.0-or-later
"""Real programs on this computer that find each other with mDNS on the loopback interface. No Bluetooth."""
import importlib.util
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

NODE = Path(__file__).parent.parent
# Each test has its own mDNS name: with one address for all, its programs would also meet those of others.
# No page opens in the browser of who runs the tests, and SIGINT works also when they run in the background.
START = '''
import signal, sys, webbrowser
signal.signal(signal.SIGINT, signal.default_int_handler)
webbrowser.open = lambda *_, **__: False
from dropnet_node import cli
from dropnet_node.links import network
network.SERVICE = sys.argv.pop(1)
sys.exit(cli.main())
'''
# `dropnet status` that stays inside the folder until a signal comes.
SLOW = '''
import signal, sys, time
from dropnet_node import cli
signal.signal(int(sys.argv.pop(1)), signal.SIG_DFL)
cli.Off.state = lambda node: print('inside', flush=True) or time.sleep(60)
close = cli.app.Program.close
cli.app.Program.close = lambda program: close(program) or print('closed', flush=True)
sys.exit(cli.main())
'''
TEXT = 'The path by the bridge is closed'


class Running:
    """`dropnet run` in its own process."""

    def __init__(self, case, folder, *options):
        self.folder, self.lines = folder, []
        self.process = subprocess.Popen(
            [sys.executable, '-c', START, case.service, 'run', '--folder', folder, '--no-bluetooth', '--loopback',
             *options],
            env=case.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self._reader = threading.Thread(target=lambda: self.lines.extend(self.process.stdout))
        self._reader.start()
        case.addCleanup(self._end)
        case.until(lambda: self.lines or self.process.poll() is not None)

    def _end(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self._reader.join()
        self.process.stdout.close()

    def stop(self, number=signal.SIGTERM):
        """(exit status, everything it has printed)"""
        self.process.send_signal(number)
        status = self.process.wait(20)
        self._reader.join()
        return status, ''.join(self.lines)


@unittest.skipUnless(os.name == 'posix', 'signals of Unix')
class ProgramTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.service = f'_dn{secrets.token_hex(4)}._tcp.local.'
        self.env = {**os.environ, 'LC_ALL': 'en_US.UTF-8', 'BROWSER': 'true', 'PYTHONPATH': str(NODE), 'HOME': str(self.root)}

    def until(self, condition, seconds=40):
        end = time.monotonic() + seconds
        while not (value := condition()):
            self.assertLess(time.monotonic(), end, 'too late')
            time.sleep(.2)
        return value

    def dropnet(self, name, folder, *words):
        done = subprocess.run([sys.executable, '-m', 'dropnet_node', name, '--folder', folder, *words], env=self.env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, ''), done.stdout)
        return done.stdout

    def friends(self, *folders):
        """Verified contacts of each other. A person compares the numbers, so it is done in the store."""
        from dropnet_node import app
        for folder in folders:
            folder.mkdir()
        nodes = [app.Node(folder) for folder in folders]
        for node, other, name in (*zip(nodes, reversed(nodes), ('Bob', 'Alice')),):
            node.add_contact(name, other.me.code(), True)
        for node in nodes:
            node.close()
        for folder in folders:
            app.write_private(folder, app.SETTINGS, {'running': True, 'chosen': True})

    def ended_well(self, program, number=signal.SIGTERM):
        status, printed = program.stop(number)
        self.assertEqual(status, 0, printed)
        self.assertTrue(printed.endswith('DropNet is off.\n'), printed)
        for private in (TEXT, 'Alice', 'Bob', 'dropnet:1:', '127.0.0.1', 'Traceback', str(self.root)):
            self.assertNotIn(private, printed)
        self.assertFalse((program.folder / 'page.json').exists())

    @unittest.skipUnless(importlib.util.find_spec('zeroconf'), 'needs zeroconf')
    def test_two_programs_find_each_other(self):
        alice, bob = self.root / 'alice', self.root / 'bob'
        self.friends(alice, bob)
        programs = [Running(self, alice), Running(self, bob)]
        self.dropnet('send', alice, 'Bob', TEXT)
        self.until(lambda: TEXT in self.dropnet('messages', bob, 'Alice'))
        reply = 'Taking the other path'
        self.dropnet('send', bob, 'Alice', reply)
        self.until(lambda: reply in self.dropnet('messages', alice, 'Bob'))
        # The text arrives before the encounter ends, and an encounter can end before the link is called working.
        for folder in (alice, bob):
            self.until(lambda: re.search('Encounters in the last hour: [1-9]', self.dropnet('status', folder)))
            self.until(lambda: 'Local network: Working' in self.dropnet('status', folder))
        report = self.until(lambda: re.search(r'(?s).* net \w+ sent=\d+ received=\d+ bytes=\d+.*',
                                              self.dropnet('status', bob, '--report')))[0]
        self.assertNotIn('127.0.0.1', report)
        self.ended_well(programs[0], signal.SIGINT)
        self.ended_well(programs[1])
        self.assertIn(TEXT, self.dropnet('messages', bob, 'Alice'))
        self.assertIn(reply, self.dropnet('messages', alice, 'Bob'))

    @unittest.skipUnless(importlib.util.find_spec('zeroconf'), 'needs zeroconf')
    def test_a_computer_without_screen_carries_for_others(self):
        alice, bob, carrier = self.root / 'alice', self.root / 'bob', self.root / 'carrier'
        self.friends(alice, bob)
        self.dropnet('send', alice, 'Bob', TEXT)
        middle = Running(self, carrier, '--carrier', '--always-on')
        first = Running(self, alice)
        self.until(lambda: 'on board: 1' in self.dropnet('status', carrier))
        self.ended_well(first)
        second = Running(self, bob)  # Alice and Bob are never on together
        self.until(lambda: TEXT in self.dropnet('messages', bob, 'Alice'))
        self.ended_well(second)
        self.ended_well(middle)

    def test_stop_at_any_moment(self):
        for number, pause in ((signal.SIGTERM, 0), (signal.SIGINT, .3), (signal.SIGHUP, 1)):
            program = Running(self, self.root / 'only')
            time.sleep(pause)
            self.ended_well(program, number)

    def test_a_command_that_is_told_to_end_closes_the_node(self):
        folder = self.root / 'only'
        self.ended_well(Running(self, folder))
        for number in (signal.SIGTERM, signal.SIGHUP):
            with subprocess.Popen([sys.executable, '-c', SLOW, str(number.value), 'status', '--folder', folder],
                                  env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True) as command:
                self.assertEqual(command.stdout.readline(), 'inside\n')
                command.send_signal(number)
                self.assertEqual((command.stdout.read(), command.wait(20)), ('closed\n', -number))

    def test_one_program_for_a_folder(self):
        program = Running(self, self.root / 'only')
        second = Running(self, self.root / 'only')
        self.assertEqual(second.process.wait(20), 3)
        self.assertIn('Local network: Off', self.dropnet('status', self.root / 'only'))
        self.ended_well(program)


if __name__ == '__main__':
    unittest.main()
