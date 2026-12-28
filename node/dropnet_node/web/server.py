# SPDX-License-Identifier: GPL-3.0-or-later
"""A strict, minimal HTTP/1.1 server for the page, on the loopback address only.

A browser enters with a ticket: an address that works once and for a short time, so that it is worth
nothing in the history of the browser or in the list of processes afterwards. The terminal enters with
the permanent secret, which is never part of an address. Either way the answer is a session with a
cookie of its own and a random path prefix; both are needed for everything but the static files. The
prefix keeps the cookie away from other programs that listen on other ports of this computer, which
browsers treat as the same site.
"""
import asyncio
import contextlib
import dataclasses
import hmac
import json
import logging
import re
import secrets
import tempfile
import time
from importlib.resources import files
from pathlib import Path

from ..api import Imported
from . import views

ADDRESS = '127.0.0.1'
MAX_HEAD_BYTES = 8192
MAX_HEADERS = 48
MAX_BODY_BYTES = 8192
MAX_LOGIN_BYTES = 256
MAX_CONNECTIONS = 32
MAX_STREAMS = 8
MAX_TICKETS = 4
MAX_TICKET_SECONDS = 600
TICKET_SECONDS = 60
MAX_SESSIONS = 8
"""Of browsers, and as many again of terminals: a command of the terminal never closes a page."""
SESSION_SECONDS = 12 * 3600
FIRST_SECONDS = 3
HEAD_SECONDS = 10
LOGIN_SECONDS = 3
BODY_SECONDS = 30
FILE_SECONDS = 120
WRITE_SECONDS = 30
CHUNK_BYTES = 65536
EVENT_PAUSE_SECONDS = 0.2
PING_SECONDS = 15

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
HEADERS = (('Content-Security-Policy', CSP), ('X-Content-Type-Options', 'nosniff'),
           ('Referrer-Policy', 'no-referrer'), ('Cache-Control', 'no-store'),
           ('Cross-Origin-Resource-Policy', 'same-origin'), ('Cross-Origin-Opener-Policy', 'same-origin'))
STATIC = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/style.css': ('style.css', 'text/css; charset=utf-8'),
          '/strings.json': ('strings.json', 'application/json'),
          '/icon.svg': ('icon.svg', 'image/svg+xml'),
          '/RethinkSans.ttf': ('RethinkSans.ttf', 'font/ttf'),
          '/SplineSansMono.ttf': ('SplineSansMono.ttf', 'font/ttf'),
          '/OFL-RethinkSans.txt': ('OFL-RethinkSans.txt', 'text/plain; charset=utf-8'),
          '/OFL-SplineSansMono.txt': ('OFL-SplineSansMono.txt', 'text/plain; charset=utf-8')}
REASONS = {200: 'OK', 400: 'Bad Request', 403: 'Forbidden', 404: 'Not Found', 405: 'Method Not Allowed',
           413: 'Content Too Large', 415: 'Unsupported Media Type', 429: 'Too Many Requests',
           431: 'Request Header Fields Too Large', 500: 'Internal Server Error'}
_REQUEST_LINE = re.compile(r'([A-Z]{1,10}) (/[!-~]*) HTTP/1\.1')
_HEADER = re.compile(r"([!#$%&'*+.^_`|~0-9A-Za-z-]+):[ \t]*([^\x00-\x08\x0a-\x1f\x7f]*?)[ \t]*")
_SINGLE = {'host', 'content-length', 'content-type', 'origin', 'cookie', 'sec-fetch-site'}
_CHAT = re.compile(r'chat/(\d{1,18})/(\d{1,6})')
_JSON, _BYTES = ('application/json', 'application/json; charset=utf-8'), ('application/octet-stream',)
log = logging.getLogger('dropnet.web')


class Refused(Exception):
    def __init__(self, status):
        self.status = status


def _same(given, expected):
    return hmac.compare_digest(given.encode('utf-8', 'replace'), expected.encode())


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError('duplicate field')
    return value


def _invalid_constant(value):
    raise ValueError('invalid JSON number')


def parse_head(head):
    """(method, target, headers) of the bytes up to the empty line, or Refused(400)."""
    lines = head.decode('latin-1').split('\r\n')[:-2]
    line = _REQUEST_LINE.fullmatch(lines[0]) if lines else None
    if not line or len(lines) - 1 > MAX_HEADERS:
        raise Refused(400)
    headers = {}
    for text in lines[1:]:
        header = _HEADER.fullmatch(text)
        if not header:
            raise Refused(400)
        name = header[1].lower()
        if name == 'transfer-encoding' or (name in _SINGLE and name in headers):
            raise Refused(400)
        headers[name] = header[2]
    return line[1], line[2], headers


class Session:
    def __init__(self, terminal, now):
        self.token = secrets.token_urlsafe(32)
        self.terminal = terminal
        self.used = now
        self.streams = {}
        """Event streams and file transfers to close when the session ends."""


class Page:
    """The running server.

    `secret` is for the commands of the terminal only: keep it in a private file, never in an address,
    on a command line or on the screen. `ticket` gives the address for a browser.
    """

    def __init__(self, host):
        self.host = host
        self.port = 0
        self.secret = secrets.token_urlsafe(32)
        self._base = f'/s/{secrets.token_urlsafe(16)}/'
        self._files = {path: ((files(__package__) / 'static' / name).read_bytes(), kind)
                       for path, (name, kind) in STATIC.items()}
        self._server = self._node = self._previous = None
        self._writers, self._quiet, self._tasks, self._streams = set(), {}, set(), {}
        """`_quiet`: the connections that have not shown the cookie of a session, the oldest first."""
        self._tickets, self._sessions = {}, []
        self._redirects = {}
        self._clock = time.monotonic
        self._busy = False
        self._erasing = False
        self._switching = False

    async def start(self, port):
        self._server = await asyncio.start_server(self._accept, ADDRESS, port, limit=MAX_HEAD_BYTES)
        self.port = self._server.sockets[0].getsockname()[1]
        self._watch()

    def ticket(self, seconds):
        """An address that opens the page in a browser, once and within `seconds`. Only a few exist at a
        time: a new one takes the place of the oldest."""
        if not 0 < seconds <= MAX_TICKET_SECONDS:
            raise ValueError('seconds')
        now = self._clock()
        self._tickets = {ticket: until for ticket, until in self._tickets.items() if until > now}
        while len(self._tickets) >= MAX_TICKETS:
            self._forget(next(iter(self._tickets)))
        ticket = secrets.token_urlsafe(32)
        self._tickets[ticket] = now + seconds
        return f'http://{ADDRESS}:{self.port}/#{ticket}'

    def browser_file(self):
        """Keep the one-time address out of the browser command line."""
        url = self.ticket(TICKET_SECONDS)
        ticket = url.partition('#')[2]
        try:
            with tempfile.NamedTemporaryFile('w', encoding='ascii', dir=self.host.folder,
                                             suffix='.html', delete=False) as out:
                path = Path(out.name)
                self._redirects[ticket] = path
                out.write(f'<meta http-equiv="refresh" content="0;url={url}">')
        except OSError:
            self._forget(ticket)
            return None
        asyncio.get_running_loop().call_later(TICKET_SECONDS, self._forget, ticket)
        return str(path)

    def _forget(self, ticket):
        path = self._redirects.pop(ticket, None)
        if path:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        return self._tickets.pop(ticket, 0)

    def lock(self, keep=None):
        """Forgets every ticket and closes every session but `keep`: whoever has the page open must enter again."""
        for ticket in list(self._redirects):
            self._forget(ticket)
        self._tickets.clear()
        for session in [s for s in self._sessions if s is not keep]:
            self._end(session)

    def changed(self, kind='other'):
        """Tells open pages to read again."""
        for event, kinds in self._streams.items():
            kinds.add(kind)
            event.set()

    async def close(self):
        self._server.close()
        if self._node is not None and self._node.on_change == self._hook:
            self._node.on_change = self._previous
        for writer in list(self._writers):
            writer.transport.abort()
        for event in list(self._streams):
            event.set()
        if self._tasks:
            _, late = await asyncio.wait(list(self._tasks), timeout=2)
            for task in late:
                task.cancel()
        await self._server.wait_closed()
        self.lock()

    def _watch(self):
        """Adds itself to the listener of the node, which others (the links) may already use."""
        node = self.host.node
        if node is not self._node:
            self._node, self._previous = node, node.on_change
            node.on_change = self._hook

    def _hook(self, change):
        if self._previous:
            self._previous(change)
        self.changed(change.value)

    # Sessions

    def _live(self):
        now = self._clock()
        for session in [s for s in self._sessions if now - s.used > SESSION_SECONDS]:
            self._end(session)
        return now

    def _check(self, session):
        self._live()
        if session not in self._sessions:
            raise Refused(403)

    def _begin(self, terminal):
        now = self._live()
        same = [s for s in self._sessions if s.terminal == terminal]
        if len(same) >= MAX_SESSIONS:
            self._end(min(same, key=lambda s: s.used))
        session = Session(terminal, now)
        self._sessions.append(session)
        return session

    def _end(self, session):
        self._sessions.remove(session)
        for writer, event in session.streams.items():
            writer.close()
            event.set()

    def _redeem(self, given):
        """Whether `given` is a ticket that still counts; it never counts again."""
        found = [ticket for ticket in self._tickets if _same(given, ticket)]
        return bool(found) and self._forget(found[0]) > self._clock()

    # Connections

    async def _accept(self, reader, writer):
        """A connection keeps its place for as long as it likes only after it has shown the cookie of a
        session. Among the others, when all places are taken, the oldest one makes room for the new one:
        a program of this computer that opens connections and says nothing cannot keep the user out."""
        if len(self._writers) >= MAX_CONNECTIONS:
            if not self._quiet:
                writer.close()
                return
            oldest = next(iter(self._quiet))
            del self._quiet[oldest]
            self._writers.discard(oldest)
            oldest.transport.abort()
        task = asyncio.current_task()
        self._writers.add(writer)
        self._quiet[writer] = None
        self._tasks.add(task)
        try:
            await self._serve_one(reader, writer)
        except (ConnectionError, TimeoutError, asyncio.TimeoutError, asyncio.IncompleteReadError, OSError):
            pass
        except Exception as exc:  # no traceback or message: they could hold texts, names or keys
            log.error('request failed: %s', type(exc).__name__)
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), WRITE_SECONDS)
            except (TimeoutError, OSError):
                writer.transport.abort()
            except asyncio.CancelledError:
                writer.transport.abort()
                raise
            finally:
                self._writers.discard(writer)
                self._quiet.pop(writer, None)
                self._tasks.discard(task)

    async def _head(self, reader):
        """The bytes up to the empty line. Whoever says nothing at all is cut much sooner than a slow head."""
        try:
            async with asyncio.timeout(HEAD_SECONDS):
                head = await asyncio.wait_for(reader.readuntil(b'\r\n'), FIRST_SECONDS)
                while not head.endswith(b'\r\n\r\n'):
                    head += await reader.readuntil(b'\r\n')
                    if len(head) > MAX_HEAD_BYTES:
                        raise Refused(431)
        except asyncio.LimitOverrunError:
            raise Refused(431) from None
        return head

    async def _serve_one(self, reader, writer):
        try:
            await self._route(*parse_head(await self._head(reader)), reader, writer)
        except Refused as refused:
            await self._answer(writer, refused.status, b'', 'text/plain')
            # Unread bytes would turn the close into a reset that loses the answer.
            writer.write_eof()
            await asyncio.wait_for(reader.read(65536), 1)

    def _begin_answer(self, writer, status, kind, length, extra=()):
        lines = [f'HTTP/1.1 {status} {REASONS[status]}', f'Content-Type: {kind}', f'Content-Length: {length}',
                 'Connection: close', *(f'{n}: {v}' for n, v in (*HEADERS, *extra))]
        writer.write('\r\n'.join(lines).encode('ascii') + b'\r\n\r\n')

    async def _answer(self, writer, status, body, kind, extra=()):
        self._begin_answer(writer, status, kind, len(body), extra)
        writer.write(body)
        await asyncio.wait_for(writer.drain(), WRITE_SECONDS)

    async def _json(self, writer, value, extra=()):
        await self._answer(writer, 200, json.dumps(value).encode('ascii'), 'application/json', extra)

    # Requests

    async def _route(self, method, target, headers, reader, writer):
        own = f'{ADDRESS}:{self.port}'
        if headers.get('host') != own:  # DNS rebinding: a foreign name that resolves to this computer
            raise Refused(403)
        if method not in ('GET', 'POST'):
            raise Refused(405)
        origin, site = headers.get('origin'), headers.get('sec-fetch-site')
        if method == 'GET':
            if headers.get('content-length', '0') != '0':
                raise Refused(400)
            if target in self._files:
                body, kind = self._files[target]
                await self._answer(writer, 200, body, kind)
                return
            if origin not in (None, f'http://{own}') or site not in (None, 'same-origin', 'none'):
                raise Refused(403)
        else:
            if origin != f'http://{own}' or site not in (None, 'same-origin'):
                raise Refused(403)
            kind = headers.get('content-type', '').lower()
            if kind not in _JSON + _BYTES:
                raise Refused(415)
            if target == '/api/login':
                if kind not in _JSON:
                    raise Refused(415)
                await self._login(headers, reader, writer)
                return
        name, session = self._authorised(target, headers)
        self._quiet.pop(writer, None)
        if self._erasing:  # the old sessions must never read the replacement node
            raise Refused(429)
        if method == 'GET':
            await self._get(name, session, reader, writer)
        elif (name == 'import') != (kind in _BYTES):
            raise Refused(415)
        else:
            await self._post(name, session, headers, reader, writer)

    def _authorised(self, target, headers):
        """The part of the target after the prefix, and the session."""
        prefix, name = target[:len(self._base)], target[len(self._base):]
        cookie = f'dropnet_{self.port}='
        given = [part.strip()[len(cookie):] for part in headers.get('cookie', '').split(';')
                 if part.strip().startswith(cookie)][:4]
        now = self._live()
        found = [session for session in self._sessions if any([_same(value, session.token) for value in given])]
        if not (_same(prefix, self._base) & bool(found)):
            raise Refused(403)
        found[0].used = now
        return name, found[0]

    def _length(self, headers, limit):
        length = headers.get('content-length', '')
        if not re.fullmatch(r'\d{1,10}', length):
            raise Refused(400)
        if int(length) > limit:
            raise Refused(413)
        return int(length)

    async def _body(self, headers, reader, limit, seconds):
        data = await asyncio.wait_for(reader.readexactly(self._length(headers, limit)), seconds)
        try:
            value = json.loads(data.decode('utf-8'), object_pairs_hook=_object, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            raise Refused(400) from None
        if not isinstance(value, dict):
            raise Refused(400)
        return value

    async def _login(self, headers, reader, writer):
        body = await self._body(headers, reader, MAX_LOGIN_BYTES, LOGIN_SECONDS)
        secret, ticket = body.get('secret'), body.get('ticket')
        if isinstance(secret, str) and _same(secret, self.secret):
            session = self._begin(True)
        elif isinstance(ticket, str) and self._redeem(ticket):
            session = self._begin(False)
        else:
            raise Refused(403)
        cookie = f'dropnet_{self.port}={session.token}; HttpOnly; SameSite=Strict; Path={self._base}'
        await self._json(writer, {'base': self._base}, [('Set-Cookie', cookie)])

    async def _get(self, name, session, reader, writer):
        self._watch()
        if name == 'events':
            return await self._events(session, reader, writer)
        if name == 'export.dropnet':
            session.streams[writer] = asyncio.Event()
            try:
                return await self._export(writer)
            finally:
                session.streams.pop(writer, None)
        try:
            if name == 'state':
                reply = self._json(writer, views.state(self.host))
            elif chat := _CHAT.fullmatch(name):
                reply = self._json(writer, views.messages(self.host, int(chat[1]), int(chat[2])))
            elif name == 'report':
                reply = self._answer(writer, 200, self.host.report().encode('utf-8'), 'text/plain; charset=utf-8')
            elif name == 'code.svg' and self.host.node.me and (svg := views.qr_svg(self.host.node.me.code())):
                reply = self._answer(writer, 200, svg, 'image/svg+xml')
            else:
                raise Refused(404)
        except Refused:
            raise
        except Exception as exc:
            log.error('read failed: %s', type(exc).__name__)
            raise Refused(500) from None
        await reply

    def _file(self):
        """A file without a name that only this program can read, in the folder of the data: files of
        messages never pass through the memory of the program as a whole, nor through a shared folder."""
        if self._busy or self._erasing:
            raise Refused(429)
        self._busy = True
        try:
            return tempfile.TemporaryFile(dir=self.host.folder)
        except OSError:
            self._busy = False
            raise Refused(500) from None

    async def _export(self, writer):
        with self._file() as file:
            try:
                try:
                    self.host.node.export(file)
                    size = file.tell()
                    file.seek(0)
                except Exception as exc:
                    log.error('command failed: %s', type(exc).__name__)
                    raise Refused(500) from None
                self._begin_answer(writer, 200, 'application/octet-stream', size,
                                   [('Content-Disposition', 'attachment; filename="messages.dropnet"')])
                while chunk := file.read(CHUNK_BYTES):
                    self._live()
                    if writer.is_closing():
                        return
                    writer.write(chunk)
                    await asyncio.wait_for(writer.drain(), WRITE_SECONDS)
            finally:
                self._busy = False

    async def _import(self, session, headers, reader, writer):
        """Takes the file a piece at a time, then lets the node read it a step at a time: links and
        pages are served in between, however large the file is."""
        size = left = self._length(headers, views.MAX_IMPORT_BYTES)
        result = Imported(0, 0, 0, False)
        with self._file() as file:
            try:
                session.streams[writer] = asyncio.Event()
                try:
                    async with asyncio.timeout(FILE_SECONDS):
                        while left:
                            data = await reader.read(min(left, CHUNK_BYTES))
                            if not data:
                                raise ConnectionError
                            self._check(session)
                            file.write(data)
                            left -= len(data)
                    file.seek(0)
                finally:
                    session.streams.pop(writer, None)
                self._check(session)
                self._watch()
                try:
                    for result in self.host.node.import_steps(file):
                        await asyncio.sleep(0)
                        self._check(session)
                    limited = not result.damaged and file.tell() < size
                except Refused:
                    raise
                except Exception as exc:
                    log.error('command failed: %s', type(exc).__name__)
                    raise Refused(500) from None
            finally:
                self._busy = False
        self._watch()
        answer = dataclasses.asdict(result)
        if limited:
            answer['limited'] = True
        await self._json(writer, answer)
        self.changed()

    async def _post(self, name, session, headers, reader, writer):
        if name not in views.NAMES:
            raise Refused(404)
        if name == 'import':
            try:
                await self._import(session, headers, reader, writer)
            except (ConnectionError, TimeoutError):
                raise
            except OSError:  # the temporary file can fail even on close
                raise Refused(500) from None
            return
        node = self.host.node
        body = await self._body(headers, reader, MAX_BODY_BYTES, BODY_SECONDS)
        # A lock or erase can run while the bytes are arriving.
        self._check(session)
        if self._erasing or node is not self.host.node or (name == 'erase' and self._busy):
            raise Refused(429)
        if self._switching and name in ('running', 'erase'):
            raise Refused(429)
        self._watch()
        if name == 'quit':
            await self._json(writer, {'ok': True})
            self.host.quit()
            return
        if name == 'lock':
            self.lock(session)
            await self._json(writer, {'ok': True})
            return
        if name == 'ticket':
            seconds = body.get('seconds', TICKET_SECONDS)
            if not session.terminal:  # a page has no use for another way in
                raise Refused(403)
            if type(seconds) is not int or not 0 < seconds <= MAX_TICKET_SECONDS:
                raise Refused(400)
            if body.get('browser') is True:
                await self._json(writer, {'file': self.browser_file()})
            else:
                await self._json(writer, {'url': self.ticket(seconds)})
            return
        if name == 'erase':
            self._erasing = True
        if name == 'running':
            self._switching = True
        try:
            answer = await views.command(self.host, name, body)
        except views.Invalid:
            raise Refused(400) from None
        except Exception as exc:
            log.error('command failed: %s', type(exc).__name__)
            self.changed()  # a failed save can still change the running program
            raise Refused(500) from None
        finally:
            if name == 'running':
                self._switching = False
            if name == 'erase':
                self._erasing = False
                if node is not self.host.node:
                    self.lock(session)
        self._watch()
        await self._json(writer, answer)
        self.changed()

    async def _events(self, session, reader, writer):
        """Server-sent events that only say what kind of thing changed."""
        if len(self._streams) >= MAX_STREAMS:
            raise Refused(429)
        event, kinds = asyncio.Event(), set()
        self._streams[event] = kinds
        session.streams[writer] = event
        gone = asyncio.ensure_future(reader.read(1))  # ends when the browser closes the connection
        gone.add_done_callback(lambda task: (task.cancelled() or task.exception(), event.set()))
        try:
            lines = ['HTTP/1.1 200 OK', 'Content-Type: text/event-stream', 'Connection: close',
                     *(f'{n}: {v}' for n, v in HEADERS)]
            writer.write('\r\n'.join(lines).encode('ascii') + b'\r\n\r\nretry: 3000\n\n')
            while not (writer.is_closing() or gone.done()):
                await asyncio.wait_for(writer.drain(), WRITE_SECONDS)
                try:
                    await asyncio.wait_for(event.wait(), PING_SECONDS)
                except (TimeoutError, asyncio.TimeoutError):
                    self._live()
                    if not writer.is_closing():
                        writer.write(b': ping\n\n')
                    continue
                if gone.done() or writer.is_closing():
                    break
                await asyncio.sleep(EVENT_PAUSE_SECONDS)  # many changes at once become one event
                self._live()
                if writer.is_closing():
                    break
                event.clear()
                for kind in sorted(kinds):
                    writer.write(f'event: change\ndata: {kind}\n\n'.encode('ascii'))
                kinds.clear()
        finally:
            gone.cancel()
            del self._streams[event]
            session.streams.pop(writer, None)


async def serve(host, port: int = 0) -> Page:
    """Starts the page on 127.0.0.1. Set `node.on_change` before this call, never after."""
    page = Page(host)
    await page.start(port)
    return page
