# SPDX-License-Identifier: GPL-3.0-or-later
"""The `dropnet` command. While the program is running the other commands ask it, through the server of
its page: the data of a folder are never opened twice."""
import argparse
import asyncio
import contextlib
import dataclasses
import http.client
import json
import locale
import logging
import os
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import webbrowser
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from . import CARRIER_FILE, app
from .api import same_name
from .envelope import MAX_TEXT_BYTES, PublicIdentity
from .frames import FILE_MAGIC, MAX_FRAME_BYTES
from .keys import locked
from .links.network import parse_peer
from .web import views

HERE = files(__package__)
UNIT = 'dropnet-carrier.service' if CARRIER_FILE else 'dropnet.service'
EXIT_FOLDER = 3  # also in dropnet.service
EXIT_LATER = 75
FOR_PERSON = 600  # seconds that a printed address lasts
BROWSER_WAIT = 3
_BIDI = re.compile('[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]')
_texts = {}


class Stop(Exception):
    """Ends the command with one of the sentences of cli_strings.json."""

    def __init__(self, key, status=1, **fields):
        self.key, self.status, self.fields = key, status, fields


# Texts

def language():
    names = [os.environ.get(name) for name in ('LC_ALL', 'LC_MESSAGES', 'LANG')]
    name = next((n for n in names if n), None)
    if name is None:
        try:
            locale.setlocale(locale.LC_CTYPE, '')
            name = locale.getlocale()[0]
        except (locale.Error, ValueError):
            pass
    base = re.split(r'[-_.@]', (name or '').lower(), maxsplit=1)[0]
    return base if base in ('en', 'it', 'fr', 'es', 'de', 'pt') else 'en'


def load_texts(lang):
    for path in (HERE / 'web/static/strings.json', HERE / 'cli_strings.json'):
        _texts.update(json.loads(path.read_text('utf-8'))[lang])


def text(key, **fields):
    count = 'stored' if key == 'import.done' else 'refused' if key.startswith('import.') else 'n'
    if fields.get(count) == 1 and key + '.one' in _texts:
        key += '.one'
    for field in ('file', 'folder'):
        if field in fields:
            fields[field] = safe(str(fields[field]))
    return _texts[key].format(**fields)


def say(key, **fields):
    print(text(key, **fields), flush=True)


def safe(value, lines=False):
    """What others wrote must not move the cursor, change colours or reorder the line."""
    value = _BIDI.sub('', value)
    return ''.join(c if unicodedata.category(c) != 'Cc' or lines and c == '\n' else ' ' for c in value)


def ask(key, **fields):
    if not sys.stdin.isatty():
        return ''
    try:
        return input(text(key, **fields)).strip()
    except EOFError:
        return ''


def agreed(key, **fields):
    return ask(key, **fields).lower()[:1] == text('ask.yes')


# Folder

def usual_folder():
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local') / 'DropNet'
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/DropNet'
    base = os.environ.get('XDG_DATA_HOME', '')
    return (Path(base) if os.path.isabs(base) else Path.home() / '.local/share') / 'dropnet'


def chosen_folder(args):
    folder = Path(args.folder).expanduser().absolute() if args.folder else usual_folder()
    if CARRIER_FILE:
        if not args.folder:
            folder = folder.with_name(folder.name + '-carrier')
        if (folder / 'keys.bin').exists():
            raise Stop('bad.carrier', EXIT_FOLDER)
    return folder


def started(folder):
    return (folder / 'node.db').exists()


def prepare(folder, *, create=True):
    """Creates the folder, or makes sure that it is of this user and holds nothing else."""
    try:
        if create:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == 'posix' and folder.is_symlink():
            raise Stop('bad.folder_make', EXIT_FOLDER, folder=folder)
        if not (folder / 'node.lock').exists() and any(folder.iterdir()):
            raise Stop('bad.folder', EXIT_FOLDER, folder=folder)
        if os.name == 'posix':
            info = folder.stat()
            if info.st_uid != os.getuid():
                raise Stop('bad.folder_other', EXIT_FOLDER, folder=folder)
            if info.st_mode & 0o777 != 0o700:
                folder.chmod(0o700)
    except (PermissionError, FileExistsError, NotADirectoryError):
        raise Stop('bad.folder_make', EXIT_FOLDER, folder=folder) from None
    except OSError:
        raise Stop('bad.folder_now', EXIT_LATER, folder=folder) from None


def _passing(error):
    """Whether it is worth trying again later: a full or busy disk, not damaged or foreign data."""
    if isinstance(error, sqlite3.OperationalError):
        return (getattr(error, 'sqlite_errorcode', 0) or 0) & 255 in (
            sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED,
            sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN)
    return isinstance(error, (OSError, MemoryError))


def check_identity(options):
    if not options.carrier:
        if CARRIER_FILE:
            raise Stop('bad.no_identity')
        try:
            from . import _crypto  # noqa: F401
        except ImportError:
            raise Stop('bad.crypto', EXIT_FOLDER) from None


def take(folder, options):
    """The program of this folder, not running. FolderInUse if another one has it."""
    check_identity(options)
    try:
        return app.Program(folder, options)
    except app.FolderInUse:
        raise
    except PermissionError:
        raise Stop('bad.folder_make', EXIT_FOLDER, folder=folder) from None
    except Exception as error:
        if _passing(error):
            raise Stop('bad.folder_now', EXIT_LATER, folder=folder) from None
        raise Stop('bad.data', EXIT_FOLDER, folder=folder) from None


# The node, wherever it is

class Off:
    """The program is off: this command opens the folder itself."""

    on = False

    def __init__(self, folder):
        saved = app.read_private(folder, app.SETTINGS)
        self.program = take(folder, app.Options(carrier=saved.get('carrier') is True,
                                                always_on=saved.get('always_on') is True))
        self.close = self.program.close

    def state(self):
        return views.state(self.program)

    def messages(self, contact, limit):
        return views.messages(self.program, contact, limit)['messages']

    def command(self, name, /, **body):
        return views.COMMANDS[name](self.program.node, body)

    def report(self):
        return self.program.report()

    def export(self, out):
        self.program.node.export(out)

    def import_(self, source):
        node = self.program.node
        for result in node.import_steps(source):
            pass
        for _ in range(1000):  # opens what is for this user, a batch at a time
            if node.maintain() > time.time() * 1000 + 100:
                break
        answer = dataclasses.asdict(result)
        if not result.damaged and source.seekable() and source.tell() < source.seek(0, os.SEEK_END):
            answer['limited'] = True
        return answer


class On:
    """The program is running: this command asks it. The secret enters here and is never shown."""

    on = True

    def __init__(self, port, secret, folder=None):
        self._own = f'127.0.0.1:{port}'
        self._folder = folder
        self._secret = secret
        self._login()

    def _login(self):
        self._base, self._cookie = '/api/', ''
        self._base = self._ask('POST', 'login', {'secret': self._secret}).get('base')
        if not isinstance(self._base, str) or not re.fullmatch(r'/s/[A-Za-z0-9_-]{22}/', self._base):
            raise Stop('bad.answer')

    def close(self):
        pass

    def _ask(self, method, name, body=None, **options):
        if body is not None and name != 'import':
            body = json.dumps(body)
        raw = b''.join(self._answer(method, name, body, **options))
        try:
            if name == 'report':
                return raw.decode()
            answer = json.loads(raw)
            if isinstance(answer, dict):
                return answer
        except (ValueError, RecursionError):
            pass
        raise Stop('bad.answer')

    def _answer(self, method, name, body=None, kind='application/json', timeout=120, length=None):
        """The answer in pieces, to the last one or not at all."""
        until = time.monotonic() + 3
        # A session can also end during a change, after an import has partly succeeded.
        renew = method == 'GET' or name == 'ticket'
        while True:
            headers = {'Cookie': self._cookie}
            if body is not None:
                headers |= {'Origin': f'http://{self._own}', 'Content-Type': kind}
            if length is not None:
                headers['Content-Length'] = str(length)
            connection = http.client.HTTPConnection(self._own, timeout=timeout)
            sent = False
            try:
                connection.connect()
                sent = True
                connection.request(method, self._base + name, body, headers)
                answer = connection.getresponse()
            except (OSError, http.client.HTTPException):
                connection.close()
                # Never repeat a change that the program may already have made.
                if (sent and method == 'POST' and name != 'login') or time.monotonic() >= until:
                    raise Stop('bad.answer') from None
                time.sleep(.1)
                continue
            if answer.status != 403 or not renew:
                break
            connection.close()
            renew = False
            self._login()
        try:
            if answer.status != 200:
                raise Stop('bad.answer')
            self._cookie = (answer.getheader('Set-Cookie') or self._cookie).partition(';')[0]
            size = answer.getheader('Content-Length')
            if not re.fullmatch(r'[0-9]{1,10}', size or ''):
                raise Stop('bad.answer')
            left = int(size)
            while left:
                data = answer.read(min(left, 65536))
                if not data:
                    raise Stop('bad.answer')
                left -= len(data)
                yield data
        except (OSError, http.client.HTTPException):
            raise Stop('bad.answer') from None
        finally:
            connection.close()

    def ticket(self, seconds):
        """An address that opens the page in a browser once."""
        return self.command('ticket', seconds=seconds)['url']

    def state(self):
        return self._ask('GET', 'state')

    def messages(self, contact, limit):
        return self._ask('GET', f'chat/{contact}/{limit}')['messages']

    def command(self, name, /, **body):
        return self._ask('POST', name, body)

    def report(self):
        return self._ask('GET', 'report')

    def export(self, out):
        for data in self._answer('GET', 'export.dropnet'):
            out.write(data)

    def import_(self, source):
        # HTTP requires the length up front. Only pipes need a temporary copy.
        if not source.seekable():
            with tempfile.TemporaryFile(dir=self._folder) as copy:
                while data := source.read(65536):
                    if copy.tell() + len(data) > views.MAX_IMPORT_BYTES:
                        raise Stop('bad.file_big')
                    copy.write(data)
                copy.seek(0)
                return self.import_(copy)
        start = source.tell()
        length = source.seek(0, os.SEEK_END) - start
        source.seek(start)
        if not 0 <= length <= views.MAX_IMPORT_BYTES:
            raise Stop('bad.file_big')

        def pieces(left):
            while left:
                chunk = source.read(min(left, 65536))
                if not chunk:
                    raise OSError('short import file')
                left -= len(chunk)
                yield chunk

        # A small computer can need minutes to read a large file.
        return self._ask('POST', 'import', pieces(length), kind='application/octet-stream', timeout=1800, length=length)


def reach_running(folder):
    """Call it only when the folder is in use: then page.json comes from the program that has it now."""
    for _ in range(30):
        page = app.read_private(folder, app.PAGE)
        port, secret = page.get('port'), page.get('secret')
        if port is not None:
            if type(port) is not int or not 0 < port <= 65535 or not isinstance(secret, str) or not re.fullmatch(
                    r'[A-Za-z0-9_-]{43}', secret):
                raise Stop('bad.answer')
            return On(port, secret, folder)
        if page:
            break
        time.sleep(.1)  # it is just starting
    raise Stop('bad.no_page')


def reach(folder):
    if not started(folder):
        raise Stop('bad.not_started')
    prepare(folder, create=False)
    try:
        return Off(folder)
    except app.FolderInUse:
        return reach_running(folder)


# Commands

def options_of(args, folder):
    saved = app.read_private(folder, app.SETTINGS) if started(folder) else {}
    if args.carrier and saved.get('carrier') is False:
        raise Stop('bad.carrier', EXIT_FOLDER)
    # Also recognise existing user services whose unit predates this version.
    service = args.command == 'service' or (sys.platform == 'linux' and args.folder is not None
                                             and not getattr(sys, 'frozen', False)
                                             and os.environ.get('SYSTEMD_EXEC_PID') == str(os.getpid()))
    carrier = args.carrier or saved.get('carrier') is True
    if args.scan_every_4s and not carrier:
        raise Stop('bad.scan')
    return app.Options(carrier=carrier, always_on=args.always_on, scan_every_4s=args.scan_every_4s,
                       start=args.carrier or service,
                       page=not args.no_page, bluetooth=not args.no_bluetooth, network=not args.no_network,
                       port=args.port, peers=tuple(args.peer), loopback=args.loopback)


def has_screen():
    return sys.platform in ('win32', 'darwin') or bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))


def launch_browser(filename, wait=False):
    if not filename:
        return False
    path = Path(filename)
    failed = threading.Event()

    def launch():
        try:
            if webbrowser.open(path.as_uri()):
                return
        except (OSError, webbrowser.Error):
            pass
        failed.set()

    threading.Thread(target=launch, daemon=True).start()
    if wait:
        until = time.monotonic() + BROWSER_WAIT
        while time.monotonic() < until and not failed.wait(.05):
            if not path.exists():  # the page consumed the ticket
                return True
    return False


def run(args):
    folder = chosen_folder(args)
    options = options_of(args, folder)
    check_identity(options)
    prepare(folder)
    try:
        program = take(folder, options)
    except app.FolderInUse:
        raise Stop('bad.in_use', EXIT_FOLDER) from None

    def ready(program):
        program.on_warning = say
        say('run.on', version=program.version)
        if program.options.carrier:
            say('run.carrier')
        if not program.running:
            say('run.paused')
        elif program.clock_waiting:
            say('banner.clockWaiting')
        if program.page and sys.stdout.isatty():
            say('run.page', url=program.page.ticket(FOR_PERSON), minutes=FOR_PERSON // 60)
            if has_screen():
                launch_browser(program.page.browser_file())
        elif program.page:  # the address would end up in the journal of the system
            say('run.open')

    async def main():
        app.stop_on_signals(program)
        return await program.run(ready)

    try:
        well = asyncio.run(main())
    finally:
        program.close()  # if a signal came before the program could take care of it
    say('run.off')
    return 0 if well else 1


def open_page(args):
    node = reach(chosen_folder(args))
    node.close()
    if not node.on:
        raise Stop('bad.off')
    if has_screen() and launch_browser(node.command('ticket', browser=True).get('file'), wait=True):
        say('open.opened')
        return
    url = node.ticket(FOR_PERSON)
    say('open.print', url=url, minutes=FOR_PERSON // 60)
    if os.environ.get('SSH_CONNECTION'):
        say('open.remote', port=urlsplit(url).port)


def status(args):
    node = reach(chosen_folder(args))
    try:
        if args.report:
            print(node.report(), end='')
            return
        state = node.state()
    finally:
        node.close()
    say('status.off' if not node.on else 'status.on' if state['running'] else 'status.paused',
        version=state['version'])
    if node.on:
        for link in state['links']:
            print(f'{text("link." + link["kind"])}: {text("link." + link["state"])}')
    if state.get('privacyWarning'):
        say(state['privacyWarning'])
    if not state['identity']:
        say('run.carrier')
    overview = state['overview']
    for key in ['encounters', 'carried'] + (['travelling', 'unread'] if state['identity'] else []):
        say('status.' + key, **overview)
    if overview['held_back']:
        say('status.held', **overview)
    if state.get('clockWaiting'):
        say('banner.clockWaiting')
    if overview['clock_suspect']:
        say('status.clock')
    if state['contacts']:
        say('status.contacts')
        for contact in state['contacts']:
            print(f'  {safe(contact["name"])} · {text("contact." + contact["state"])}')


def with_identity(node):
    state = node.state()
    if not state['identity']:
        raise Stop('bad.no_identity')
    return state


def code(args):
    node = reach(chosen_folder(args))
    try:
        me = with_identity(node)['identity']
    finally:
        node.close()
    if sys.stdout.isatty():
        try:
            import segno
            segno.make(me['code'], error='m', micro=False).terminal(compact=True)
        except (ImportError, UnicodeError):
            pass
    print(me['code'])
    say('code.number')
    print(me['number'])


def _several(contacts):
    return Stop('bad.contact_many', names='\n  '.join(safe(c['name']) for c in contacts))


def contact_named(state, name):
    """The one with exactly this name; else the one people would call so, if there is no doubt who is meant."""
    found = ([c for c in state['contacts'] if c['name'] == name.strip()]
             or [c for c in state['contacts'] if same_name(c['name'], name)])
    if not found:
        raise Stop('bad.contact')
    if len(found) > 1:
        raise _several(found)
    return found[0]


def _surely(state, name, code):
    """A new code for a name that exists goes to that contact: only if it is the same person. Who that is, or None."""
    same = [c for c in state['contacts'] if same_name(c['name'], name)]
    if len(same) > 1:  # folders of the first versions can hold them
        raise _several(same)
    try:
        code = PublicIdentity.parse(code).code()
    except ValueError:
        return None
    if not same:
        return None
    # The node itself refuses the code of another contact.
    if code not in [state['identity']['code'], *(c['code'] for c in state['contacts'])]:
        if not agreed('add.same', name=safe(same[0]['name'])):
            raise Stop('add.other')
    return same[0]['id']


def add(args):
    node = reach(chosen_folder(args))
    try:
        same = _surely(with_identity(node), args.name, args.code)
        answer = node.command('add', name=args.name, code=args.code, **({} if same is None else {'same': same}))
        if answer['result'] == 'same_name':  # added from the page in the meantime
            raise Stop('add.other')
        if answer['contact'] is None:
            print(text('add.' + answer['result']))
            return 1
        contact = next(c for c in node.state()['contacts'] if c['id'] == answer['contact'])
        if contact['state'] == 'verified':
            print(text('add.' + answer['result']))
            return 0
        if contact['state'] == 'key_changed':
            say('add.key_changed')
            say('cancel.how')
        name = safe(contact['name'])
        say('add.shown', name=name)
        print(contact['number'])
        say('add.compare', name=name)
        yes = text('add.yes')
        plain = unicodedata.normalize('NFKD', ask('add.ask')).encode('ascii', 'ignore').decode().lower()
        if plain != unicodedata.normalize('NFKD', yes).encode('ascii', 'ignore').decode():
            say('add.later')
            return 0
        verified = node.command('verify', contact=contact['id'], key=contact['code'])['ok']
        print(text('detail.verified' if verified else 'detail.verifyFailed'))
        return 0 if verified else 1
    finally:
        node.close()


def cancel_pending(args):
    node = reach(chosen_folder(args))
    try:
        contact = contact_named(with_identity(node), args.name)
        if contact['state'] != 'key_changed':
            raise Stop('cancel.changed')
        say('detail.stopText')
        answer = node.command('cancelall', contact=contact['id'], key=contact['code'])
        if not answer['ok']:
            raise Stop('cancel.changed')
        say('detail.stopped', n=answer['n'])
    finally:
        node.close()


def send(args):
    words = ' '.join(args.text)
    if not words:
        words = ask('send.ask') if sys.stdin.isatty() else sys.stdin.read(65537)
        if len(words) > 65536:  # never send a prefix when the pipe still has data
            raise Stop('send.too_long')
    words = words.strip()
    if len(words.encode()) > MAX_TEXT_BYTES:
        raise Stop('send.too_long')
    node = reach(chosen_folder(args))
    try:
        state = with_identity(node)
        people = [contact_named(state, name) for name in [args.name, *args.also]]
        targets = [{'contact': c['id'], 'key': c['code']} for c in people]
        if args.also:
            if len(targets) > views.MAX_RECIPIENTS or len({c['id'] for c in people}) != len(people):
                raise Stop('send.invalid_contacts')
            say('chat.separate', n=len(targets))
            result = node.command('sendmany', contacts=targets, text=words, days=args.days)['result']
        else:
            result = node.command('send', **targets[0], text=words, days=args.days)['result']
    finally:
        node.close()
    if args.also and result == 'saved':
        say('chat.saved', n=len(targets))
    else:
        print(text('send.' + result))
    return 0 if result == 'saved' else 1


def when(milliseconds):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(milliseconds / 1000))


def _unread(state, contact):
    return next((chat['unread'] for chat in state['chats'] if chat['contact'] == contact['id']), 0)


def _newest(node, contact, count, unread):
    """(the newest `count` messages and all unread ones, how many of the latter are left out, how many were read)"""
    limit = count
    while True:
        found = node.messages(contact['id'], limit)
        pending = [i for i, message in enumerate(found) if message.get('unread', not message['mine'])]
        missing = max(0, unread - len(pending))
        if not missing or limit == views.MAX_MESSAGES or len(found) < limit:
            first = pending[-unread:][0] if unread and pending else len(found)
            shown = found[min(first, max(0, len(found) - count)):]
            return shown, missing, len(shown)
        limit = min(2 * limit + missing, views.MAX_MESSAGES)


def messages(args):
    node = reach(chosen_folder(args))
    try:
        state = with_identity(node)
        if args.name is None:
            names = {c['id']: safe(c['name']) for c in state['contacts']}
            for chat in state['chats']:
                unread = f' · {text("messages.unread", unread=chat["unread"])}' if chat['unread'] else ''
                print(f'{when(chat["last"]["time"])} · {names[chat["contact"]]}{unread}')
            if not state['chats']:
                say('messages.none')
            return
        contact = contact_named(state, args.name)
        unread = _unread(state, contact)
        found, missing, shown = _newest(node, contact, args.count, unread)
        for message in found:
            who = text('messages.me') if message['mine'] else safe(contact['name'])
            how = f' · {text("state." + message["state"], n=message["takenBy"])}' if message['mine'] else ''
            if message['mine'] and message.get('priorCode') is not False:
                how += ' · ' + text('msg.earlier' if message.get('priorCode') else 'msg.unknown')
            body = text('msg.unsupported') if message['unsupported'] else safe(message['text'], lines=True)
            print(f'{when(message["time"])} · {who}{how}')
            print('  ' + body.replace('\n', '\n  '))
        if not found:
            say('messages.none')
        elif missing:
            say('messages.missing', n=missing)
        elif unread:
            sys.stdout.flush()  # an error here means that nobody has read them
            # The node refuses if something has arrived in the meantime.
            node.command('read', contact=contact['id'], shown=shown, last=found[-1]['id'],
                         highest=max(m['id'] for m in found))
    finally:
        node.close()


def count_items(file):
    n = 0
    file.seek(0)
    if file.read(len(FILE_MAGIC)) != FILE_MAGIC:
        raise OSError('incomplete export')
    while head := file.read(2):
        size = int.from_bytes(head, 'big')
        if len(head) != 2 or not 1 <= size <= MAX_FRAME_BYTES or len(file.read(size)) != size:
            raise OSError('incomplete export')
        n += 1
    return n


def export(args):
    path = Path(args.file).expanduser()
    node = reach(chosen_folder(args))
    try:
        if node.state().get('clockWaiting'):
            raise Stop('banner.clockWaiting')
        out = open(path, 'x+b', opener=lambda name, flags: os.open(name, flags, 0o600))
        try:
            with out:
                node.export(out)
                n = count_items(out)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    except FileExistsError:
        raise Stop('bad.file_exists', file=path) from None
    except OSError:
        raise Stop('bad.file', file=path) from None
    finally:
        node.close()
    say('export.done', n=n, file=path)


def import_(args):
    path = Path(args.file).expanduser()
    node = reach(chosen_folder(args))
    try:
        if node.state().get('clockWaiting'):
            raise Stop('banner.clockWaiting')
        with path.open('rb') as source:
            result = node.import_(source)
    except OSError:
        raise Stop('bad.file', file=path) from None
    finally:
        node.close()
    say('import.done', **result)
    if result.get('limited'):
        print(text('net.tooBig'))
        return 1
    if result['refused']:
        say('import.more' if result['stored'] else 'import.stuck', **result)
    if result['damaged']:
        print(text('net.damaged'))
    return 1 if result['damaged'] else 0


def confirmed(args, answer):
    if not (args.yes or answer()):
        raise Stop('bad.confirm')


def _quoted(word):
    word = word.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$')
    return word if re.fullmatch(r'[\w@%+=:,./-]+', word) else f'"{word}"'


def _bound(paths):
    """Other rules than those of a command: a colon separates even between quotes."""
    return ' '.join('"' + re.sub(r'([\\:])', r'\\\1', str(path)).replace('%', '%%') + '"' for path in paths)


def _program_places():
    """Where Python and this program are when the system does not have them: the unit hides the home folder."""
    places = {Path(os.path.abspath(place)) for place in (sys.prefix, sys.base_prefix, CARRIER_FILE or HERE.parent)}
    places |= {place.resolve() for place in places}
    places = {place for place in places if not place.is_relative_to('/usr')}
    return sorted(place for place in places if not places & set(place.parents))


def _unit(words, folder, isolated):
    entry = ['-I', '-S', os.path.abspath(CARRIER_FILE)] if CARRIER_FILE else ['-P', '-m', 'dropnet_node']
    fields = {'COMMAND': ' '.join(map(_quoted, [os.path.abspath(sys.executable), *entry, *words])),
              'FOLDER': _bound([folder]), 'PROGRAM': _bound(_program_places())}
    parts = (HERE / 'dropnet.service').read_text('utf-8').split('\n\n')
    unit = '\n\n'.join(part for part in parts if isolated or '@FOLDER@' not in part)
    return re.sub('@([A-Z]+)@', lambda field: fields[field[1]], unit)


def unit_text(args, folder, isolated=True):
    words = ['run', '--folder', str(folder)]
    words += [flag for flag, on in (('--carrier', args.carrier), ('--always-on', args.always_on),
                                    ('--scan-every-4s', args.scan_every_4s), ('--no-page', args.no_page),
                                    ('--no-bluetooth', args.no_bluetooth), ('--no-network', args.no_network),
                                    ('--loopback', args.loopback)) if on]
    if args.port:
        words += ['--port', str(args.port)]
    for host, port in args.peer:
        words += ['--peer', f'[{host}]:{port}' if ':' in host else f'{host}:{port}']
    if any(c == '"' or unicodedata.category(c) in ('Cc', 'Cs')
           for word in (sys.executable, CARRIER_FILE or '', *words, *map(str, _program_places())) for c in word):
        raise Stop('service.strange')  # a line break would begin another line of the unit
    return _unit(words, folder, isolated)


def trial_text(folder, isolated=True):
    """A unit that opens the node once with the same restrictions, and says nothing about it in the journal."""
    unit = re.sub(r'(?m)^Restart(Sec|PreventExitStatus)?=.*\n', '', _unit(['status', '--folder', str(folder)], folder, isolated))
    return unit.replace('[Service]\n', '[Service]\nType=oneshot\nTimeoutStartSec=60\n'
                                       'StandardOutput=null\nStandardError=null\n')


def works_as_service(folder, isolated):
    base = os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}'
    path = Path(base) / 'systemd/user' / f'dropnet-trial-{secrets.token_hex(4)}.service'

    def systemctl(*words):
        return subprocess.run(['systemctl', '--user', *words], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(trial_text(folder, isolated), 'utf-8')
        if not systemctl('daemon-reload'):
            raise Stop('service.no_systemd')
        return systemctl('start', path.name)
    except OSError:
        raise Stop('service.no_systemd') from None
    finally:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
            systemctl('reset-failed', path.name)
            systemctl('daemon-reload')


def service(args):
    if sys.platform != 'linux' or not shutil.which('systemctl'):
        raise Stop('service.linux')
    base = os.environ.get('XDG_CONFIG_HOME', '')
    path = (Path(base) if os.path.isabs(base) else Path.home() / '.config') / 'systemd/user' / UNIT
    reload = ['systemctl', '--user', 'daemon-reload']
    if args.action == 'install':
        folder = chosen_folder(args)
        options = options_of(args, folder)
        check_identity(options)
        unit = unit_text(args, folder)
        if (folder / 'node.lock').exists():  # nothing is created or opened before the user agrees
            try:
                with locked(folder):
                    pass
            except app.FolderInUse:
                raise Stop('bad.in_use') from None
            except OSError:
                raise Stop('bad.folder_make', EXIT_FOLDER, folder=folder) from None
        commands = [reload, ['systemctl', '--user', 'enable', '--now', UNIT], ['loginctl', 'enable-linger']]
        say('service.write', file=path)
        print('\n' + '\n'.join('  ' + line for line in unit.splitlines()) + '\n')
    else:
        if not path.exists():
            raise Stop('service.none')
        commands = [['systemctl', '--user', 'disable', '--now', UNIT], reload]
        say('service.delete', file=path)
    say('service.commands')
    for command in commands:
        print('  ' + ' '.join(command))
    if args.action == 'install':
        say('service.linger')
        say('service.trial')
    else:
        say('service.kept')
    confirmed(args, lambda: agreed('service.ask'))

    def execute(command):
        if subprocess.run(command, stdin=subprocess.DEVNULL).returncode:
            raise Stop('service.failed', command=' '.join(command), file=path)

    if args.action == 'install':
        prepare(folder)
        try:
            take(folder, options).close()
        except app.FolderInUse:
            raise Stop('bad.in_use') from None
        if not works_as_service(folder, True):
            if not works_as_service(folder, False):
                raise Stop('service.refused')
            unit = unit_text(args, folder, False)
            say('service.fewer')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(unit, 'utf-8')
        for command in commands:
            execute(command)
        say('service.installed')
    else:
        execute(commands[0])
        path.unlink()
        execute(commands[1])
        say('service.removed')


def erase(args):
    folder = chosen_folder(args)
    if not (folder / 'node.lock').exists():
        raise Stop('bad.not_started')
    prepare(folder, create=False)
    say('erase.warn', folder=folder)
    confirmed(args, lambda: ask('erase.ask') == text('erase.word'))
    try:
        app.erase(folder)
    except app.FolderInUse:
        reach_running(folder).command('erase', confirm=True)
    except OSError:
        raise Stop('bad.folder_make', folder=folder) from None
    say('erase.done')


# The command line

class _Formatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        super().add_usage(usage, actions, groups, text('help.usage') if prefix is None else prefix)


class _Parser(argparse.ArgumentParser):
    def __init__(self, **options):
        super().__init__(formatter_class=_Formatter, add_help=False, allow_abbrev=False, **options)
        self._positionals.title, self._optionals.title = text('help.arguments'), text('help.options')
        self.add_argument('-h', '--help', action='help', help=text('help.help'))

    def error(self, message):
        # argparse can quote message text, names and codes. Only repeat known option names.
        if message.startswith('the following arguments are required: '):
            detail = f'{text("usage.missing")}: {message.partition(": ")[2]}'
        elif message.startswith('unrecognized arguments:'):
            detail = text('usage.unknown')
        else:
            detail = text('usage.value')
            option = message.removeprefix('argument ').partition(':')[0]
            if option in self._option_string_actions:
                if option in ('--peer', '--port') and message.endswith(text('bad.' + option[2:])):
                    detail = text('bad.' + option[2:])
                detail = f'{option}: {detail}'
        raise Stop('bad.usage', 2, detail=detail)


def _peer(value):
    try:
        return parse_peer(value)
    except ValueError:
        raise argparse.ArgumentTypeError(text('bad.peer')) from None


def _port(value):
    if value.isascii() and value.isdigit() and 1024 <= int(value) <= 65535:
        return int(value)
    raise argparse.ArgumentTypeError(text('bad.port'))


def _count(value):
    return min(max(int(value), 1), views.MAX_MESSAGES)


def parser():
    top = _Parser(prog='dropnet', description=text('about'))
    top.add_argument('--version', action='version', version=f'DropNet {app.VERSION}', help=text('help.version'))
    commands = top.add_subparsers(title=text('help.commands'), metavar=text('help.command'), required=True, dest='command')

    def command(name, action, *flags):
        sub = commands.add_parser(name, help=text('help.' + name), description=text('help.' + name))
        sub.set_defaults(action_of=action)
        sub.add_argument('--folder', metavar='F', help=text('help.folder'))
        for flag in flags:
            sub.add_argument('--' + flag, action='store_true', help=text('help.' + flag.replace('-', '_')))
        return sub

    def running(name, action, *flags):
        sub = command(name, action, 'carrier', 'always-on', 'scan-every-4s', 'no-page', 'no-bluetooth',
                      'no-network', 'loopback', *flags)
        sub.add_argument('--port', type=_port, default=0, metavar='N', help=text('help.port'))
        sub.add_argument('--peer', type=_peer, action='append', default=[], metavar='IP:N', help=text('help.peer'))
        return sub

    running('run', run)
    command('open', open_page)
    command('status', status, 'report')
    command('code', code)
    sub = command('add', add)
    sub.add_argument('name', metavar=text('arg.name'), help=text('help.name'))
    sub.add_argument('code', metavar=text('arg.code'), help=text('help.contact_code'))
    command('cancel-pending', cancel_pending).add_argument('name', metavar=text('arg.name'), help=text('help.name'))
    sub = command('send', send)
    sub.add_argument('--also', action='append', default=[], metavar=text('arg.name'), help=text('help.also'))
    sub.add_argument('--days', type=int, choices=(1, 3, 7), default=3, help=text('help.days'))
    sub.add_argument('name', metavar=text('arg.name'), help=text('help.name'))
    sub.add_argument('text', nargs='*', metavar=text('arg.text'), help=text('help.text'))
    sub = command('messages', messages)
    sub.add_argument('--count', type=_count, default=20, metavar='N', help=text('help.count'))
    sub.add_argument('name', nargs='?', metavar=text('arg.name'), help=text('help.name'))
    command('export', export).add_argument('file', help=text('help.file'))
    command('import', import_).add_argument('file', help=text('help.file'))
    running('service', service, 'yes').add_argument('action', choices=('install', 'remove'), metavar='install|remove', help=text('help.action'))
    command('erase', erase, 'yes')
    return top


class _Ended(BaseException):
    pass


@contextlib.contextmanager
def _closing_on_signals():
    """Also a command that is told to end closes the node first. `run` has its own way, once it is running."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def end(number, frame):
        raise _Ended(number)
    names = [name for name in ('SIGTERM', 'SIGHUP', 'SIGINT', 'SIGBREAK') if hasattr(signal, name)]
    before = {number: signal.getsignal(number) for number in (getattr(signal, name) for name in names)}
    for number, handler in before.items():
        if number in (signal.SIGTERM, getattr(signal, 'SIGHUP', None)) and handler is signal.SIG_DFL:
            signal.signal(number, end)
    try:
        yield
    except _Ended as ended:
        number, = ended.args
        with contextlib.suppress(OSError):
            sys.stdout.flush()
        signal.signal(number, signal.SIG_DFL)
        os.kill(os.getpid(), number)
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


@contextlib.contextmanager
def _private_logs():
    """Keep library messages with local addresses out of the terminal and service log."""
    with contextlib.ExitStack() as stack:
        for name in ['dropnet', *(module for module, _, _ in app.LIBRARIES)]:
            logger = logging.getLogger(name)
            stack.callback(setattr, logger, 'handlers', logger.handlers)
            stack.callback(setattr, logger, 'propagate', logger.propagate)
            logger.propagate = False
            logger.handlers = [logging.NullHandler()]
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter('%(name)s: %(message)s'))
        logging.getLogger('dropnet').handlers = [handler]
        stack.callback(setattr, logging, 'lastResort', logging.lastResort)
        logging.lastResort = logging.NullHandler()
        yield


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')
    load_texts(language())
    try:
        if CARRIER_FILE and argv and argv[0] in ('code', 'add', 'send', 'cancel-pending'):
            raise Stop('bad.no_identity')
        args = parser().parse_args(argv)
        if CARRIER_FILE:
            args.carrier = True
        with _private_logs(), _closing_on_signals():
            return args.action_of(args) or 0
    except Stop as stop:
        print(text(stop.key, **stop.fields), file=sys.stderr)
        return stop.status
    except UnicodeError:
        print(text('bad.encoding'), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        return 1
    except Exception as error:
        if isinstance(error, sqlite3.OperationalError) and _passing(error):
            print(text('bad.folder_now', folder=chosen_folder(args)), file=sys.stderr)
            return EXIT_LATER
        print(text('bad.unexpected', kind=type(error).__name__), file=sys.stderr)
        return 1
