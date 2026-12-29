# SPDX-License-Identifier: GPL-3.0-or-later
"""Smoke-test a built program (the executable is run with an empty PATH)."""
import argparse
from contextlib import ExitStack, contextmanager, suppress
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit

WINDOWS = sys.platform == 'win32'
MESSAGE = 'See you at eight?'


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


class Trial:
    def __init__(self, executable, folder):
        self.executable = executable
        self.folder = folder
        self.started = time.monotonic()
        self.deadline = self.started + 38
        path = folder / 'empty-path'
        path.mkdir()
        self.env = {**os.environ, 'PATH': str(path), 'LC_ALL': 'en_US.UTF-8',
                    'XDG_DATA_HOME': str(folder / 'data'), 'LOCALAPPDATA': str(folder / 'data'),
                    'PYINSTALLER_RESET_ENVIRONMENT': '1'}
        for key in ('PYTHONHOME', 'PYTHONPATH', 'BROWSER'):
            self.env.pop(key, None)

    def remaining(self):
        left = self.deadline - time.monotonic()
        check(left > 0, 'Timed out')
        return left

    def say(self, text):
        print(f'{time.monotonic() - self.started:5.2f} s  {text}', flush=True)

    def cmd(self, *words, who=None, code=0, **env):
        args = [self.executable, *words]
        if who is not None:
            args += ['--folder', self.folder / who]
        result = subprocess.run(
            args, env=self.env | env, cwd=self.folder, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=self.remaining(), text=True, errors='replace',
        )
        check(result.returncode == code,
              f'{words[0]} returned {result.returncode}: {result.stdout} {result.stderr}')
        return result.stdout

    def until(self, text, ready):
        while self.remaining():
            if result := ready():
                self.say(text)
                return result
            time.sleep(.15)

    def page(self, folder, process):
        check(process.poll() is None, f'Node exited with code {process.returncode}')
        try:
            port = json.loads((folder / 'page.json').read_text(encoding='utf-8'))['port']
            connection = HTTPConnection('127.0.0.1', port, timeout=1)
            try:
                connection.request('GET', '/')
                response = connection.getresponse()
                return response.status == 200 and b'DropNet' in response.read()
            finally:
                connection.close()
        except (OSError, ValueError):
            return False

    @contextmanager
    def node(self, who, *options, default=False, **env):
        folder = self.folder / who
        args = [self.executable]
        if not default:
            args += ['run', '--folder', folder, '--loopback', *options]
        if not default and '--carrier' not in options:
            folder.mkdir(mode=0o700, exist_ok=True)
            (folder / 'node.lock').touch()
            (folder / 'program.json').write_text(json.dumps({'running': True, 'chosen': True}), encoding='utf-8')
        with tempfile.TemporaryFile() as output:
            before = time.monotonic()
            process = subprocess.Popen(
                args, env=self.env | env, cwd=self.folder, stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0,
            )
            try:
                self.until(f'{who}: page responds', lambda: self.page(folder, process))
                self.say(f'{who}: process to HTTP {time.monotonic() - before:.3f} s')
                yield
                process.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
                check(process.wait(timeout=min(5, self.remaining())) == 0, f'{who}: unclean exit')
                check(not (folder / 'page.json').exists(), f'{who}: stale page after shutdown')
            except BaseException:
                if process.poll() is None:
                    with suppress(OSError):
                        process.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
                    try:
                        process.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=.5)
                output.seek(0)
                print(output.read().decode(errors='replace'), file=sys.stderr)
                raise

    def add(self, who, name, code):
        import pty
        import select

        master, slave = pty.openpty()
        try:
            with subprocess.Popen(
                [self.executable, 'add', name, code, '--folder', self.folder / who],
                env=self.env, cwd=self.folder, stdin=slave, stdout=slave, stderr=slave,
            ) as process:
                os.close(slave)
                slave = None
                output = b''
                try:
                    while process.poll() is None:
                        if select.select([master], [], [], min(.2, self.remaining()))[0]:
                            output += os.read(master, 4096)
                            if b'Type YES to confirm' in output:
                                break
                    check(b'Type YES to confirm' in output, f'No verification prompt for {who}')
                    os.write(master, b'YES\n')
                    check(process.wait(timeout=self.remaining()) == 0, f'Verification failed for {who}')
                finally:
                    if process.poll() is None:
                        process.kill()
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)
        check('Verified' in self.cmd('status', who=who), f'Contact not verified for {who}')

    def bluetooth(self, expect_no_radio):
        name = 'bluetooth'
        with self.node(name, '--no-network'):
            def ready():
                status = self.cmd('status', who=name)
                line = next((line for line in status.splitlines() if line.startswith('Bluetooth:')), '')
                return line if line and not line.endswith((': Off', ': Starting')) else False

            line = self.until('Bluetooth status reported', ready)
            if expect_no_radio:
                # The native backend was loaded independently of hardware. Different OSes
                # distinguish an absent adapter from the lack of a usable Bluetooth role.
                check(any(state in line for state in ('No adapter', 'Not available', 'Not working right now')),
                      f'Expected Bluetooth unavailable, got {line}')
            self.say(line)
            export = self.folder / 'sample.dropnet'
            self.cmd('export', export, who=name)
            check(export.stat().st_size > 0, 'Empty export')
        self.say('Status, page, export and clean shutdown passed')

    def default_launch(self):
        """Without arguments the program opens its page, through a private file that sends the browser there."""
        browser = self.folder / 'browser'
        opened = self.folder / 'browser-opened'
        browser.write_text('#!/bin/sh\nprintf %s "$1" > "$0-opened.part"\n'
                           '/bin/mv "$0-opened.part" "$0-opened"\n', encoding='utf-8')
        browser.chmod(0o700)
        with self.node('data/dropnet', default=True, BROWSER=str(browser), DISPLAY=':dropnet-test'):
            self.until('Default launch opened its browser', opened.is_file)
            status = self.cmd('status', who='data/dropnet')
            check('Bluetooth: Off' in status and 'Local network: Off' in status, 'Links started without consent')
            address = opened.read_text(encoding='utf-8')
            check(address.startswith('file:///') and '#' not in address, f'The browser was given {address}')
            page = Path(unquote(urlsplit(address).path))
            check(page.stat().st_mode & 0o077 == 0, 'Other users can read the ticket')
            check(re.search(r'url=http://127\.0\.0\.1:\d+/#[\w-]{43}"', page.read_text(encoding='ascii')),
                  'The file does not lead to the page')
        check(not page.exists(), 'The ticket is still there after shutdown')

    def relay(self):
        with ExitStack() as carrier, self.node('A', '--no-bluetooth'):
            with self.node('C', '--no-bluetooth', '--no-network'):
                codes = {who: re.search(r'dropnet:1:\S+', self.cmd('code', who=who))[0] for who in 'AC'}
                self.add('A', 'Carla', codes['C'])
                self.add('C', 'Anna', codes['A'])
            self.cmd('send', 'Carla', MESSAGE, who='A')
            carrier.enter_context(self.node('B', '--no-bluetooth', '--carrier'))
            self.until('B picked up the message', lambda: 'carried 1 time' in self.cmd('messages', 'Carla', who='A'))
            status = self.cmd('status', who='B')
            check("only carries other people's messages" in status
                  and "Other people's messages on board: 1 " in status,
                  'B did not store the message as a carrier')
        with self.node('B', '--no-bluetooth', '--carrier'), self.node('C', '--no-bluetooth'):
            self.until('C received the message after B restarted',
                       lambda: MESSAGE in self.cmd('messages', 'Anna', who='C'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('program', type=Path)
    parser.add_argument('--expect-no-radio', action='store_true', help='Require CI status for absent Bluetooth hardware')
    args = parser.parse_args()
    if WINDOWS:
        from ctypes import WinDLL, byref, c_ulong
        kernel = WinDLL('kernel32', use_last_error=True)
        if not kernel.GetConsoleProcessList(byref(c_ulong()), 1):
            check(kernel.AllocConsole(), 'Cannot allocate a console for Ctrl+Break')
    with tempfile.TemporaryDirectory(prefix='dropnet-program-') as folder:
        trial = Trial(args.program.resolve(strict=True), Path(folder))
        check('Bluetooth backend loaded' in trial.cmd('--check-bluetooth'), 'Bluetooth backend failed to load')
        licenses = trial.cmd('licenses')
        for component in ('Python/LICENSE.txt', 'OpenSSL/LICENSE.txt', 'pyinstaller-6.22.3/', 'cryptography-51.0.1/',
                          'OFL-RethinkSans.txt', 'OFL-SplineSansMono.txt'):
            check(component in licenses, f'Missing bundled notices for {component}')
        for language, wording in (('en', 'as a service'), ('it', 'come servizio'), ('fr', 'comme service'),
                                  ('es', 'como servicio'), ('de', 'als Dienst'), ('pt', 'como serviço')):
            message = trial.cmd('service', 'install', '--carrier', who='service', code=1, LC_ALL=language)
            check('pipx' in message and wording in message and not (trial.folder / 'service').exists(),
                  'Service install should refer to pipx in the selected language')
        trial.bluetooth(args.expect_no_radio)
        if WINDOWS:
            trial.say('Windows smoke test uses no pseudo-terminal and omits the three-node relay.')
        else:
            trial.default_launch()
            trial.relay()
        trial.say('All checks passed')


if __name__ == '__main__':
    main()
