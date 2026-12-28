# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes nodes of different languages meet over TCP on this computer; see README.md."""
import argparse
import base64
import hashlib
import itertools
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

MINUTE = 60_000
HOUR = 60 * MINUTE
DAY = 24 * HOUR
LONGEST = 150  # seconds for one scenario


class Node:
    """One running program."""

    def __init__(self, implementation, command, folder):
        self.implementation, self.command, self.folder = implementation, command, folder
        self.start()

    def start(self):
        with open(self.folder + '.err', 'ab') as errors:
            self.process = subprocess.Popen([*shlex.split(self.command), self.folder], stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=errors, encoding='utf-8')

    def __call__(self, do, **fields):
        self.process.stdin.write(json.dumps({'do': do, **fields}) + '\n')
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise AssertionError(f'{self.implementation} ended during {do}')
        answer = json.loads(line)
        if 'error' in answer:
            raise AssertionError(f'{self.implementation} {do}: {answer["error"]}')
        return answer

    def stop(self):
        self.process.stdin.close()
        try:
            status = self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            raise AssertionError(f'{self.implementation} did not end') from None
        self.process.stdout.close()
        if status:
            raise AssertionError(f'{self.implementation} exited with status {status}')

    def restart(self):
        self.stop()
        self.start()

    def texts(self, contact, state=None):
        return [m['text'] for m in self('messages', contact=contact)['messages'] if state in (None, m['state'])]

    def states(self, contact):
        return {m['text']: m['state'] for m in self('messages', contact=contact)['messages']}


def expect(value, wanted, what):
    if value != wanted:
        raise AssertionError(f'{what}: {value!r} instead of {wanted!r}')


def contact_code(node):
    """Check both public representations of a fresh identity against section 2."""
    identity = node('code')
    code = identity['code']
    prefix = 'dropnet:1:'
    raw = base64.b64decode(code.removeprefix(prefix) + '==', altchars=b'-_', validate=True)
    expect(len(raw), 64, 'public keys')
    expect(code, prefix + base64.urlsafe_b64encode(raw).decode('ascii').rstrip('='), 'canonical code')
    digest = hashlib.sha256(b'DropNet/contact/1' + raw).digest()
    number = base64.b32encode(digest).decode('ascii').rstrip('=')
    expect(identity['safety'], ' '.join(number[i:i+4] for i in range(0, len(number), 4)), 'safety number')
    return code


def friends(a, b, in_person=True):
    """Numbers under which each knows the other."""
    numbers = []
    for one, other in ((a, b), (b, a)):
        added = one('add', name=f'friend {len(numbers)}', code=contact_code(other), in_person=in_person)
        expect(added['result'], 'added', 'new contact')
        numbers.append(added['contact'])
    expect(a('code')['safety'] == b('code')['safety'], False, 'safety numbers differ')
    return numbers


def meet(initiator, responder, outcome=None):
    answer = initiator('connect', port=responder('listen')['port'])
    responder('settle')
    expect(answer['closed'], 'done', 'end of the encounter')
    if outcome:
        expect(answer['outcome'], outcome, 'outcome')


def later(ms, *nodes):
    for node in nodes:
        node('advance', ms=ms)
        node('maintain')


# Scenarios. The parameters are nodes; their number tells how many implementations take part.

def direct(a, b):
    """Two people write to each other, both messages arrive once and both receipts come back."""
    to_b, to_a = friends(a, b)
    texts = ['ciao', 'è l’ora 🌻 ' * 40]
    for text in texts:
        expect(a('send', contact=to_b, text=text, days=3)['result'], 'saved', 'send')
    expect(b('send', contact=to_a, text='risposta', days=1)['result'], 'saved', 'send')
    expect(a.states(to_b)['ciao'], 'waiting', 'state before')
    meet(a, b, 'moved')
    expect(sorted(b.texts(to_a, 'received')), sorted(t.strip() for t in texts), 'texts received')
    expect(a.texts(to_b, 'received'), ['risposta'], 'texts received')
    expect(a.states(to_b)['ciao'], 'travelling', 'state after')
    expect(b('overview')['unread'], 2, 'unread')
    sent, got = ([m['created'] for m in n('messages', contact=c)['messages'] if m['text'] == 'ciao']
                 for n, c in ((a, to_b), (b, to_a)))
    expect(got, sent, 'time of writing')
    meet(b, a, 'idle')
    later(61 * MINUTE, a, b)
    meet(b, a, 'moved')
    expect(set(a.states(to_b).values()), {'delivered', 'received'}, 'states with receipts')
    expect(b.states(to_a)['risposta'], 'delivered', 'state with receipt')
    for node in (a, b):
        expect((node('overview')['carried'], node('overview')['travelling']), (0, 0), 'nothing left to carry')
    meet(a, b, 'idle')


def carried(a, c, b):
    """Someone who knows neither carries message and receipt."""
    to_b, to_a = friends(a, b)
    a('send', contact=to_b, text='via c', days=3)
    meet(a, c, 'moved')
    expect(a.states(to_b)['via c'], 'travelling', 'state')
    expect((c('overview')['carried'], c('overview')['held_back']), (1, 0), 'the carrier sees an envelope of others')
    meet(c, b, 'moved')
    expect(b.texts(to_a), ['via c'], 'text')
    meet(b, a, 'idle')
    later(61 * MINUTE, a, b, c)
    meet(b, c, 'moved')
    expect(c('overview')['carried'], 0, 'the receipt frees the carrier')
    meet(c, a, 'moved')
    expect(a.states(to_b)['via c'], 'delivered', 'state')
    expect(b.texts(to_a), ['via c'], 'the text stays')


def cancelled(a, c, b):
    """A message stopped by its author does not reach the recipient any more."""
    to_b, to_a = friends(a, b)
    for text in ('stop', 'go'):
        a('send', contact=to_b, text=text, days=3)
    meet(a, c, 'moved')
    message = next(m['id'] for m in a('messages', contact=to_b)['messages'] if m['text'] == 'stop')
    expect(a('delete', message=message)['ok'], False, 'an own message on its way cannot just be deleted')
    expect(a('cancel', message=message)['ok'], True, 'cancel')
    expect(a('cancel', message=message)['ok'], False, 'cancel again')
    meet(c, a, 'moved')
    expect(c('overview')['carried'], 1, 'the carrier dropped it')
    meet(b, c, 'moved')
    expect(b.texts(to_a), ['go'], 'texts')
    expect(a.states(to_b)['stop'], 'cancelled', 'state')
    expect(a('delete', message=message)['ok'], True, 'delete')
    expect(a.texts(to_b), ['go'], 'texts of the author')


def by_file(a, c, b):
    """The same without any link."""
    to_b, to_a = friends(a, b)
    a('send', contact=to_b, text='in un file', days=7)
    first = a('export')
    expect(first['items'], 1, 'items')
    expect(c('import', data=first['data']), {'stored': 1, 'known': 0, 'refused': 0, 'damaged': False}, 'import')
    expect(c('import', data=first['data']), {'stored': 0, 'known': 1, 'refused': 0, 'damaged': False}, 'import again')
    expect(b('import', data=c('export')['data'])['stored'], 1, 'import from the carrier')
    expect(b.texts(to_a), ['in un file'], 'text')
    later(61 * MINUTE, a, b, c)
    a('import', data=b('export')['data'])
    expect(a.states(to_b)['in un file'], 'delivered', 'receipt in a file')


def boundaries(a, b):
    """The limit counts bytes. A damaged suffix preserves complete items, even across a restart."""
    to_b, to_a = friends(a, b)
    text = 'x' * 796 + '🌻'
    expect(a('send', contact=to_b, text=text + 'x', days=3)['result'], 'too_long', '801 bytes')
    expect(a('send', contact=to_b, text=text, days=3)['result'], 'saved', '800 bytes')
    first = a('export')
    expect(first['items'], 1, 'one item')
    data = base64.b64decode(first['data'], validate=True)
    expect(data[:10], b'DropNet4\x03\xf5', 'file header and long envelope length')
    expect(len(data), 10 + 1013, 'long envelope')
    # A complete unknown item, the original item and a partial length.
    damaged = data[:8] + b'\x00\x01\x00' + data[8:] + b'\x00'
    expect(b('import', data=base64.b64encode(damaged).decode('ascii')),
           {'stored': 1, 'known': 0, 'refused': 0, 'damaged': True}, 'damaged suffix')
    b.restart()
    expect(b('import', data=first['data']),
           {'stored': 0, 'known': 1, 'refused': 0, 'damaged': False}, 'known after restart')
    expect(b.texts(to_a, 'received'), [text], 'received once')
    message = b('messages', contact=to_a)['messages'][0]
    expect(b('delete', message=message['id'])['ok'], True, 'delete received message')
    expect(b('import', data=first['data'])['known'], 1, 'known after deletion')
    expect(b.texts(to_a), [], 'reimport does not restore deleted text')


def restarted(a, b):
    """Everything survives the end of the program."""
    to_b, to_a = friends(a, b)
    code = a('code')
    a('send', contact=to_b, text='prima', days=3)
    a.restart()
    expect(a('code'), code, 'identity')
    expect(a.states(to_b), {'prima': 'waiting'}, 'messages')
    meet(a, b, 'moved')
    b.restart()
    expect(b.texts(to_a), ['prima'], 'messages')
    meet(a, b, 'idle')
    for node in (a, b):
        node('advance', ms=61 * MINUTE)
        node('maintain')
    meet(b, a, 'moved')
    expect(a.states(to_b), {'prima': 'delivered'}, 'the receipt survived too')


def many(a, b):
    """More than fits in one encounter, in both directions."""
    to_b, to_a = friends(a, b)
    texts = {n: [f'{name} {i} ' + 'x' * (i * 7 % 700) for i in range(count)] for n, name, count in ((a, 'a', 150), (b, 'b', 90))}
    for node, contact in ((a, to_b), (b, to_a)):
        for text in texts[node]:
            expect(node('send', contact=contact, text=text, days=3)['result'], 'saved', 'send')
    for turn in range(4):
        meet(*((a, b) if turn % 2 else (b, a)))
        later(11 * MINUTE, a, b)
    expect(sorted(b.texts(to_a, 'received')), sorted(t.strip() for t in texts[a]), 'texts of a')
    expect(sorted(a.texts(to_b, 'received')), sorted(t.strip() for t in texts[b]), 'texts of b')


def weeks(a, b):
    """Receive keys change every week; messages written long before their arrival still open."""
    to_b, to_a = friends(a, b)
    for week in range(5):
        a('send', contact=to_b, text=f'a{week}', days=7)
        later(6 * DAY, a, b)
        b('send', contact=to_a, text=f'b{week}', days=7)
        meet(a, b, 'moved')
        later(DAY + HOUR, a, b)
    expect(b.texts(to_a, 'received'), [f'a{w}' for w in range(5)], 'texts of a')
    expect(a.texts(to_b, 'received'), [f'b{w}' for w in range(5)], 'texts of b')


def held_back(a, b):
    """A message from a contact not yet verified is shown when the contact is verified, without meeting again."""
    to_a = b('add', name='a', code=a('code')['code'], in_person=False)['contact']
    to_b = a('add', name='b', code=b('code')['code'], in_person=True)['contact']
    a('send', contact=to_b, text='chi sono', days=3)
    expect(b('send', contact=to_a, text='no', days=3)['result'], 'not_verified', 'send to a contact not verified')
    meet(a, b, 'moved')
    expect((b.texts(to_a), b('overview')['held_back']), ([], 1), 'before')
    expect(b('verify', contact=to_a)['ok'], True, 'verify')
    b('maintain')
    expect((b.texts(to_a), b('overview')['held_back']), (['chi sono'], 0), 'after')


def without_receipts(a, b):
    """Receipts can be turned off; then the author only sees the message expire."""
    to_b, to_a = friends(a, b)
    b('receipts', on=False)
    a('send', contact=to_b, text='silenzio', days=1)
    meet(b, a, 'moved')
    expect(b.texts(to_a), ['silenzio'], 'text')
    later(2 * HOUR, a, b)
    meet(b, a, 'idle')
    expect(a.states(to_b)['silenzio'], 'travelling', 'state')
    later(2 * DAY, a, b)
    expect(a.states(to_b)['silenzio'], 'expired', 'state at the end')
    expect(b.texts(to_a), ['silenzio'], 'the text stays')
    expect([n('overview')['carried'] for n in (a, b)], [0, 0], 'nothing is carried after its time')
    meet(a, b, 'idle')


def clocks(a, b):
    """Two hours of difference do no harm. Nine days make everything expired, without errors."""
    to_b, to_a = friends(a, b)
    b('wall', ms=2 * HOUR)
    a('send', contact=to_b, text='due ore', days=1)
    meet(a, b, 'moved')
    expect(b.texts(to_a), ['due ore'], 'text')
    b('wall', ms=9 * DAY)
    a('send', contact=to_b, text='nove giorni', days=7)
    meet(b, a)
    expect(b.texts(to_a), ['due ore'], 'texts')


SCENARIOS = direct, carried, cancelled, by_file, boundaries, restarted, many, weeks, held_back, without_receipts, clocks


def run(scenario, commands, names):
    with tempfile.TemporaryDirectory(prefix='interop-', dir=os.environ.get('INTEROP_TMP')) as base:
        nodes, started = [], time.monotonic()
        error = None
        watchdog = threading.Timer(LONGEST, lambda: [node.process.kill() for node in nodes])
        watchdog.start()
        try:
            for i, name in enumerate(names):
                folder = os.path.join(base, str(i))
                os.mkdir(folder)
                nodes.append(Node(name, commands[name], folder))
            scenario(*nodes)
            for node in nodes:
                node.stop()
        except (AssertionError, OSError, ValueError, KeyError, TypeError) as exc:
            error = f'{type(exc).__name__}: {exc}'
        finally:
            watchdog.cancel()
            watchdog.join()
            for node in nodes:
                if node.process.poll() is None:
                    node.process.kill()
                node.process.wait()
                node.process.stdout.close()
                try:
                    node.process.stdin.close()
                except BrokenPipeError:
                    pass  # The failed process may have closed its input.
        if error:
            for node in nodes:
                with open(node.folder + '.err', 'rb') as log:
                    log.seek(max(0, log.seek(0, os.SEEK_END) - 6000))
                    if tail := log.read().decode('utf-8', errors='replace')[-1500:].strip():
                        error += f'\n    {node.implementation}: ' + tail.replace('\n', '\n    ')
        return scenario, names, time.monotonic() - started, error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('programs', nargs='+', metavar='NAME=COMMAND')
    parser.add_argument('--only', help='comma separated names of scenarios')
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    commands = {}
    for program in args.programs:
        name, _, command = program.partition('=')
        name = name.strip()
        if not name or not command.strip():
            parser.error('each program needs NAME=COMMAND')
        if name in commands:
            parser.error(f'duplicate program name: {name}')
        commands[name] = command
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    wanted = {s.__name__ for s in SCENARIOS} if args.only is None else set(args.only.split(','))
    unknown = wanted.difference(s.__name__ for s in SCENARIOS)
    if unknown:
        parser.error(f'unknown scenario(s): {sorted(unknown)}')
    chosen = [s for s in SCENARIOS if s.__name__ in wanted]
    jobs = []
    for scenario in chosen:
        for names in itertools.product(commands, repeat=scenario.__code__.co_argcount):
            # Every pair in every order; with three nodes, every pair of the first two and a third that varies.
            if len(names) < 3 or (list(commands).index(names[0]) + list(commands).index(names[1])) % len(commands) \
                    == list(commands).index(names[2]):
                jobs.append((scenario, commands, names))
    failed = 0
    with ThreadPoolExecutor(args.jobs) as pool:
        for scenario, names, seconds, error in pool.map(lambda job: run(*job), jobs):
            print(f'{"FAILED" if error else "ok":6} {scenario.__name__:17} {" ".join(names):26} {seconds:5.1f} s', flush=True)
            if error:
                failed += 1
                print('    ' + error, flush=True)
    print(f'{len(jobs) - failed} of {len(jobs)} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
