# SPDX-License-Identifier: GPL-3.0-or-later
"""Starting and reading the programs under test."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
WORK = Path(os.environ['DN_WORK'])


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
