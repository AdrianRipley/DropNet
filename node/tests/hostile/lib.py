# SPDX-License-Identifier: GPL-3.0-or-later
"""Starting and reading the programs under test, and saying what was expected of them."""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
WORK = Path(os.environ['DN_WORK'])
JSON = {'Content-Type': 'application/json'}
_failed = []


def check(name, good, detail=''):
    """One line for one rule; `finish` makes the exit status of the tool out of all of them."""
    print(f'{"ok  " if good else "FAIL"} {name}' + (f': {detail}' if detail != '' else ''), flush=True)
    if not good:
        _failed.append(name)


def finish():
    print(f'{len(_failed)} rule(s) broken: {_failed}' if _failed else 'all rules held', flush=True)
    sys.exit(1 if _failed else 0)


def start(name, port, *flags):
    folder, out = WORK / name / 'data', WORK / name / 'measures.jsonl'
    shutil.rmtree(WORK / name, ignore_errors=True)
    (WORK / name).mkdir(parents=True)
    err = open(WORK / name / 'stderr.txt', 'w')
    process = subprocess.Popen([sys.executable, str(HERE / 'srv.py'), str(folder), str(out), str(port), *flags],
                               stdout=err, stderr=err)
    process.out, process.err_path, process.folder = out, WORK / name / 'stderr.txt', folder
    deadline = time.time() + 20
    while time.time() < deadline:
        if out.exists() and (last(process) or {}).get('state') == 'on':
            return process
        time.sleep(.2)
    raise SystemExit(f'{name} did not start: ' + process.err_path.read_text()[-500:])


def last(process):
    lines = process.out.read_text().splitlines()
    return json.loads(lines[-1]) if lines else None


def stop(process):
    process.send_signal(signal.SIGTERM)
    try:
        process.wait(15)
    except subprocess.TimeoutExpired:
        process.kill()
    return process.returncode


def brief(m, *names):
    names = names or ('rss_kb', 'fds', 'tasks', 'cpu_s', 'write_kb', 'syscw', 'active', 'node_links', 'labels',
                      'pauses', 'events')
    return ' '.join(f'{n}={m[n]}' for n in names)


def rows(process):
    return [json.loads(line) for line in process.out.read_text().splitlines()]


def ask(port, method, target, headers, body=b'', wait=5):
    """One HTTP request written by hand: (status or the name of the error, headers, body)."""
    lines = [f'{method} {target} HTTP/1.1', *(f'{n}: {v}' for n, v in headers.items())]
    if body:
        lines.append(f'Content-Length: {len(body)}')
    with socket.create_connection(('127.0.0.1', port), timeout=wait) as sock:
        try:
            sock.sendall('\r\n'.join(lines).encode() + b'\r\n\r\n' + body)
            data = b''
            while chunk := sock.recv(65536):
                data += chunk
        except OSError as error:
            return type(error).__name__, {}, b''
    head, _, rest = data.partition(b'\r\n\r\n')
    lines = head.decode('latin-1').split('\r\n')
    return int(lines[0].split()[1]) if lines[0] else 0, dict(line.split(': ', 1) for line in lines[1:]), rest


class Terminal:
    """What a command of the same user does: it reads the port and the secret of the page and enters."""

    def __init__(self, process):
        page = json.loads((process.folder / 'page.json').read_text())
        self.port, self.secret = page['port'], page['secret']
        self.own = f'127.0.0.1:{self.port}'
        self.origin = {'Host': self.own, 'Origin': f'http://{self.own}'}
        status, headers, body = self.enter(secret=self.secret)
        self.base = json.loads(body)['base']
        self.set_cookie = headers['Set-Cookie']
        self.cookie = self.set_cookie.split(';')[0]
        self.good = {'Host': self.own, 'Cookie': self.cookie}

    def enter(self, **body):
        return ask(self.port, 'POST', '/api/login', {**self.origin, **JSON}, json.dumps(body).encode())

    def get(self, name, wait=5):
        status, _, body = ask(self.port, 'GET', self.base + name, self.good, wait=wait)
        return status, body

    def post(self, name, body=None, wait=5, **fields):
        """A command, or a file when `body` is bytes; (status, answer)."""
        kind = JSON if body is None else {'Content-Type': 'application/octet-stream'}
        data = json.dumps(fields).encode() if body is None else body
        status, _, answer = ask(self.port, 'POST', self.base + name, {**self.good, **self.origin, **kind}, data, wait)
        try:
            return status, json.loads(answer)
        except ValueError:
            return status, None

    def answers(self):
        try:
            return self.get('state')[0] == 200
        except OSError:
            return False
