# SPDX-License-Identifier: GPL-3.0-or-later
"""The page server over real loopback sockets, including the attacks it has to refuse."""
import asyncio
import base64
import hmac
import importlib.util
import json
import logging
import os
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

from dropnet_node.api import ContactState, Imported, MessageState
from dropnet_node.web import serve, server
from fake_node import FakeHost, FakeNode, sample_identity

SEGNO = importlib.util.find_spec('segno') is not None
BYTES = {'Content-Type': 'application/octet-stream'}


class Reply:
    def __init__(self, data):
        head, _, self.body = data.partition(b'\r\n\r\n')
        lines = head.decode('latin-1').split('\r\n')
        self.status = int(lines[0].split()[1])
        self.headers = dict(line.split(': ', 1) for line in lines[1:])

    def json(self):
        return json.loads(self.body)


class Case(unittest.IsolatedAsyncioTestCase):
    identity = True

    async def asyncSetUp(self):
        self.host = FakeHost(FakeNode(identity=self.identity))
        self.node = self.host.node
        self.page = await serve(self.host)
        self.addAsyncCleanup(self.page.close)
        self.own = f'127.0.0.1:{self.page.port}'
        self.secret = self.page.secret
        self.base = self.cookie = None
        self.now = 1000.0
        self.page._clock = lambda: self.now

    async def connect(self, raw=b''):
        reader, writer = await asyncio.open_connection('127.0.0.1', self.page.port)
        self.addCleanup(writer.close)
        writer.write(raw)
        return reader, writer

    async def raw(self, data):
        reader, writer = await self.connect(data)
        answer = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        return Reply(answer)

    def head(self, method, target, headers):
        lines = [f'{method} {target} HTTP/1.1', *(f'{n}: {v}' for n, v in headers.items() if v is not None)]
        return '\r\n'.join(lines).encode('latin-1') + b'\r\n\r\n'

    async def request(self, method, target, body=b'', headers=None):
        sent = {'Host': self.own}
        if method == 'POST':
            sent.update({'Origin': f'http://{self.own}', 'Content-Type': 'application/json',
                         'Content-Length': str(len(body))})
        sent.update(headers or {})
        return await self.raw(self.head(method, target, sent) + body)

    async def enter(self, **body):
        return await self.request('POST', '/api/login', json.dumps(body).encode())

    async def login(self, browser=False):
        """As the terminal does, with the secret, or as a browser does, with a ticket."""
        reply = await (self.enter(ticket=self.page.ticket(60).partition('#')[2]) if browser
                       else self.enter(secret=self.secret))
        self.assertEqual(200, reply.status)
        self.base = reply.json()['base']
        self.cookie = reply.headers['Set-Cookie'].partition(';')[0]
        return reply

    async def status(self, cookie):
        return (await self.request('GET', self.base + 'state', headers={'Cookie': cookie})).status

    async def stream(self):
        reader, writer = await self.connect(self.head('GET', self.base + 'events',
                                                      {'Host': self.own, 'Cookie': self.cookie}))
        await asyncio.wait_for(reader.readuntil(b'retry: 3000\n\n'), 5)
        return reader, writer

    async def get(self, name, headers=None):
        if not self.base:
            await self.login()
        return await self.request('GET', self.base + name, headers={'Cookie': self.cookie, **(headers or {})})

    async def post(self, name, value, headers=None):
        if not self.base:
            await self.login()
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        return await self.request('POST', self.base + name, body, {'Cookie': self.cookie, **(headers or {})})

    async def state(self):
        reply = await self.get('state')
        self.assertEqual(200, reply.status)
        return reply.json()

    def contact(self, name):
        return next(c for c in self.node.contacts() if c.name == name)

    def untouched(self):
        self.assertEqual([], self.node.sent)
        self.assertEqual(0, self.host.erased)
        self.assertTrue(self.host.running)
        self.assertFalse(self.host.stop.is_set())


class Addresses(Case):
    async def test_listens_on_loopback_only(self):
        self.assertEqual(['127.0.0.1'], [s.getsockname()[0] for s in self.page._server.sockets])

    async def test_foreign_host_name_is_refused(self):
        await self.login()
        port = self.page.port
        for name in (f'evil.example:{port}', f'localhost:{port}', '127.0.0.1', f'127.0.0.1.evil.example:{port}',
                     f'0.0.0.0:{port}', None):
            for target, headers in (('/', {}), (self.base + 'state', {'Cookie': self.cookie})):
                reply = await self.request('GET', target, headers={'Host': name, **headers})
                self.assertEqual(403, reply.status, (name, target))
            reply = await self.request('POST', '/api/login', json.dumps({'secret': self.secret}).encode(),
                                       {'Host': name, 'Origin': f'http://{name}'})
            self.assertEqual(403, reply.status, name)
            self.assertNotIn('Set-Cookie', reply.headers)


def random_bytes(text):
    return len(base64.urlsafe_b64decode(text + '=' * (-len(text) % 4)))


class Access(Case):
    async def test_no_state_during_replacement(self):
        await self.login()
        replaced, finish = asyncio.Event(), asyncio.Event()

        async def erase():
            self.host.node = FakeNode(sample=False)
            replaced.set()
            await finish.wait()

        self.host.erase = erase
        task = asyncio.create_task(self.post('erase', {'confirm': True}))
        try:
            await asyncio.wait_for(replaced.wait(), 2)
            for name in ('state', 'chat/1/10', 'report', 'export.dropnet'):
                with self.subTest(name=name):
                    self.assertEqual(429, (await self.get(name)).status)
        finally:
            finish.set()
            self.assertEqual(200, (await task).status)
        self.assertEqual([], (await self.state())['contacts'])

    async def test_one_running_change_at_a_time(self):
        await self.login()
        started, finish = asyncio.Event(), asyncio.Event()

        async def change(on):
            if not on:
                started.set()
                await finish.wait()

        self.host.set_running = change
        task = asyncio.create_task(self.post('running', {'on': False}))
        try:
            await asyncio.wait_for(started.wait(), 2)
            self.assertEqual(429, (await self.post('running', {'on': True})).status)
            self.assertEqual(429, (await self.post('erase', {'confirm': True})).status)
        finally:
            finish.set()
            self.assertEqual(200, (await task).status)
        self.assertEqual(200, (await self.post('running', {'on': True})).status)

    async def test_lock_releases_a_waiting_file(self):
        await self.login()
        reader, _ = await self.connect(self.head('POST', self.base + 'import', {
            'Host': self.own, 'Origin': f'http://{self.own}', 'Content-Type': 'application/octet-stream',
            'Cookie': self.cookie, 'Content-Length': '1000'}) + b'DropNet4')
        async with asyncio.timeout(2):
            while not self.page._busy:
                await asyncio.sleep(.01)
        self.page.lock()
        self.assertEqual(b'', await asyncio.wait_for(reader.read(), 1))
        self.assertFalse(self.node.imported)
        self.assertEqual(200, (await self.login()).status)
        self.assertEqual(200, (await self.post('import', b'DropNet4', BYTES)).status)

    async def test_revocation_while_reading_a_command_prevents_it(self):
        await self.login()
        original = self.page._body

        async def revoke(*args):
            body = await original(*args)
            self.page.lock()
            return body

        with mock.patch.object(self.page, '_body', revoke):
            self.assertEqual(403, (await self.post('quit', {})).status)
        self.untouched()

    async def test_erase_invalidates_other_sessions_and_unused_tickets(self):
        await self.login(browser=True)
        previous = self.cookie
        ticket = self.page.ticket(60).partition('#')[2]
        await self.login()
        self.assertEqual(200, (await self.post('erase', {'confirm': True})).status)
        self.assertEqual(403, await self.status(previous))
        self.assertEqual(403, (await self.enter(ticket=ticket)).status)

    async def test_revoke_between_import_steps_stops_later_batches(self):
        def partial(source):
            self.page.lock()
            yield Imported(1, 0, 0, False)
            self.node.imported.append('second batch')
        self.node.import_steps = partial
        self.assertEqual(403, (await self.post('import', b'DropNet4', BYTES)).status)
        self.assertFalse(self.node.imported)
        self.assertFalse(self.page._busy)

    async def test_erase_waits_for_the_open_file_to_close(self):
        with self.page._file():
            try:
                self.assertEqual(429, (await self.post('erase', {'confirm': True})).status)
                self.untouched()
            finally:
                self.page._busy = False

    async def test_the_secret_is_fresh_and_in_no_address(self):
        self.assertEqual(32, random_bytes(self.secret))
        other = await serve(FakeHost())
        self.addAsyncCleanup(other.close)
        self.assertNotEqual(self.secret, other.secret)
        self.assertFalse(hasattr(self.page, 'url'))
        self.assertNotIn(self.secret, self.page.ticket(60))

    async def test_a_ticket_is_a_fresh_address_of_32_random_bytes(self):
        first, second = self.page.ticket(60), self.page.ticket(60)
        start, _, ticket = first.partition('#')
        self.assertEqual(f'http://127.0.0.1:{self.page.port}/', start)
        self.assertEqual(32, random_bytes(ticket))
        self.assertNotEqual(first, second)

    async def test_a_ticket_opens_the_page_once(self):
        ticket = self.page.ticket(60).partition('#')[2]
        self.assertEqual(200, (await self.enter(ticket=ticket)).status)
        again = await self.enter(ticket=ticket)
        self.assertEqual(403, again.status)
        self.assertNotIn('Set-Cookie', again.headers)

    async def test_a_ticket_ends_with_its_time(self):
        early, late = (self.page.ticket(60).partition('#')[2] for _ in range(2))
        self.now += 59
        self.assertEqual(200, (await self.enter(ticket=early)).status)
        self.now += 2
        self.assertEqual(403, (await self.enter(ticket=late)).status)
        for seconds in (0, -1, 601):
            with self.assertRaises(ValueError):
                self.page.ticket(seconds)

    async def test_few_tickets_at_a_time(self):
        tickets = [self.page.ticket(600).partition('#')[2] for _ in range(server.MAX_TICKETS + 1)]
        self.assertEqual(server.MAX_TICKETS, len(self.page._tickets))
        self.assertEqual(403, (await self.enter(ticket=tickets[0])).status)
        for ticket in tickets[1:]:
            self.assertEqual(200, (await self.enter(ticket=ticket)).status)
        self.assertEqual({}, self.page._tickets)

    async def test_every_entrance_is_a_session_of_its_own(self):
        cookies = []
        for browser in (True, True, False):
            await self.login(browser)
            cookies.append(self.cookie)
        self.assertEqual(3, len(set(cookies)))
        for cookie in cookies:
            self.assertEqual(200, await self.status(cookie))

    async def test_a_session_ends_after_twelve_hours_without_use(self):
        await self.login(True)
        used = self.cookie
        await self.login(True)
        for _ in range(3):
            self.now += 11 * 3600
            self.assertEqual(200, await self.status(used))
        self.assertEqual(403, await self.status(self.cookie))
        self.now += 12 * 3600 + 1
        self.assertEqual(403, await self.status(used))
        self.assertEqual([], self.page._sessions)

    async def test_sessions_are_few_and_the_terminal_never_takes_those_of_browsers(self):
        with mock.patch.object(server, 'MAX_SESSIONS', 2):
            cookies = []
            for _ in range(3):
                self.now += 1
                await self.login(True)
                cookies.append(self.cookie)
            self.assertEqual([403, 200, 200], [await self.status(cookie) for cookie in cookies])
            self.now += 1
            self.assertEqual(200, await self.status(cookies[1]))  # used last: the other one goes first
            for _ in range(4):
                self.now += 1
                await self.login()
            self.assertEqual(4, len(self.page._sessions))
            for cookie in reversed(cookies[1:]):
                self.now += 1
                self.assertEqual(200, await self.status(cookie))
            await self.login(True)
            self.assertEqual([200, 403], [await self.status(cookie) for cookie in cookies[1:]])

    async def test_only_the_terminal_gets_tickets(self):
        await self.login(True)
        self.assertEqual(403, (await self.post('ticket', {})).status)
        self.assertEqual({}, self.page._tickets)
        await self.login()
        for body in ({'seconds': 0}, {'seconds': 601}, {'seconds': '60'}, {'seconds': True}, {'seconds': 1.5}):
            self.assertEqual(400, (await self.post('ticket', body)).status, body)
        url = (await self.post('ticket', {'seconds': 600})).json()['url']
        start, _, ticket = url.partition('#')
        self.assertEqual(f'http://127.0.0.1:{self.page.port}/', start)
        self.assertNotIn(self.secret, url)
        self.now += 599
        self.assertEqual(200, (await self.enter(ticket=ticket)).status)
        short = (await self.post('ticket', {})).json()['url'].partition('#')[2]
        self.now += 61
        self.assertEqual(403, (await self.enter(ticket=short)).status)

    async def test_lock_closes_every_other_session_and_ticket(self):
        await self.login(True)
        other = self.cookie
        reader, _ = await self.stream()
        waiting = self.page.ticket(600).partition('#')[2]
        await self.login()
        terminal = self.cookie
        await self.login(True)
        self.assertEqual({'ok': True}, (await self.post('lock', {})).json())
        self.assertEqual(b'', await asyncio.wait_for(reader.read(), 2))
        self.assertEqual([403, 403, 200], [await self.status(cookie) for cookie in (other, terminal, self.cookie)])
        self.assertEqual(403, (await self.enter(ticket=waiting)).status)
        self.page.ticket(60)
        self.page.lock()
        self.assertEqual(403, await self.status(self.cookie))
        self.assertEqual(({}, []), (self.page._tickets, self.page._sessions))

    async def test_login_sets_a_strict_http_only_cookie_for_a_private_path(self):
        cookie = (await self.login()).headers['Set-Cookie']
        parts = cookie.split('; ')
        self.assertIn('HttpOnly', parts)
        self.assertIn('SameSite=Strict', parts)
        self.assertIn(f'Path={self.base}', parts)
        self.assertNotEqual('/', self.base)
        self.assertNotIn(self.secret, cookie + self.base)

    async def test_wrong_secret_or_ticket_gets_nothing(self):
        ticket = self.page.ticket(60).partition('#')[2]
        for body in ({'secret': 'x'}, {'secret': self.secret[:-1]}, {'secret': 5}, {}, {'secret': 'é\ud800'},
                     {'ticket': 'x'}, {'ticket': ticket[:-1]}, {'ticket': 5}, {'ticket': 'é\ud800'},
                     {'ticket': self.secret}, {'secret': ticket}, {'ticket': ''}):
            reply = await self.request('POST', '/api/login', json.dumps(body).encode())
            self.assertEqual(403, reply.status, body)
            self.assertNotIn('Set-Cookie', reply.headers)
        self.assertEqual([], self.page._sessions)
        self.assertEqual(200, (await self.enter(ticket=ticket)).status)  # refusals did not use it up

    async def test_secrets_are_compared_in_constant_time(self):
        with mock.patch.object(server.hmac, 'compare_digest', wraps=hmac.compare_digest) as compare:
            await self.login()
            compare.assert_any_call(self.secret.encode(), self.secret.encode())
            ticket = self.page.ticket(60).partition('#')[2]
            self.assertEqual(200, (await self.enter(ticket=ticket)).status)
            compare.assert_any_call(ticket.encode(), ticket.encode())
            compare.reset_mock()
            await self.state()
            self.assertGreaterEqual(compare.call_count, 3)  # the path prefix and the cookie of each session

    async def test_nothing_without_both_the_cookie_and_the_path(self):
        await self.login()
        value = self.cookie.partition('=')[2]
        for cookie, base in ((None, self.base), (self.cookie, '/s/wrong/'), (self.cookie, '/'),
                             (f'dropnet_{self.page.port}=wrong', self.base), (f'dropnet_1={value}', self.base)):
            for name in ('state', f'chat/{self.contact("Alice").id}/10', 'events', 'report', 'code.svg',
                         'export.dropnet'):
                reply = await self.request('GET', base + name, headers={'Cookie': cookie})
                self.assertEqual(403, reply.status, (cookie, base, name))
                self.assertNotIn(b'Alice', reply.body)
            for name, body in (('send', {'contact': self.contact('Alice').id, 'text': 'x', 'days': 3}),
                               ('erase', {'confirm': True}), ('running', {'on': False}), ('quit', {})):
                reply = await self.request('POST', base + name, json.dumps(body).encode(), {'Cookie': cookie})
                self.assertEqual(403, reply.status, (cookie, base, name))
        self.untouched()

    async def test_the_page_without_access_holds_no_data(self):
        reply = await self.request('GET', '/')
        self.assertEqual(200, reply.status)
        for private in (b'Alice', self.secret.encode()):
            self.assertNotIn(private, reply.body)


class CrossSite(Case):
    async def test_changes_need_the_exact_origin(self):
        await self.login()
        alice = self.contact('Alice').id
        body = {'contact': alice, 'text': 'x', 'days': 3}
        port = self.page.port
        for origin in (None, 'null', 'http://evil.example', f'http://localhost:{port}', f'https://{self.own}',
                       'http://127.0.0.1:1'):
            self.assertEqual(403, (await self.post('send', body, {'Origin': origin})).status, origin)
        for site in ('cross-site', 'same-site', 'none'):
            self.assertEqual(403, (await self.post('send', body, {'Sec-Fetch-Site': site})).status, site)
        self.untouched()
        self.assertEqual(200, (await self.post('send', body, {'Sec-Fetch-Site': 'same-origin'})).status)

    async def test_login_from_another_site_is_refused(self):
        body = json.dumps({'secret': self.secret}).encode()
        self.assertEqual(403, (await self.request('POST', '/api/login', body, {'Origin': 'http://evil.example'})).status)
        self.assertEqual(403, (await self.request('POST', '/api/login', body, {'Sec-Fetch-Site': 'cross-site'})).status)

    async def test_reads_from_another_site_are_refused(self):
        for headers in ({'Origin': 'http://evil.example'}, {'Sec-Fetch-Site': 'cross-site'},
                        {'Sec-Fetch-Site': 'same-site'}):
            self.assertEqual(403, (await self.get('state', headers)).status, headers)

    async def test_changes_only_as_json(self):
        await self.login()
        for kind in (None, 'text/plain', 'application/x-www-form-urlencoded', 'multipart/form-data; boundary=a',
                     'application/jsonx'):
            self.assertEqual(415, (await self.post('erase', {'confirm': True}, {'Content-Type': kind})).status, kind)
        self.assertEqual(415, (await self.post('erase', {'confirm': True}, BYTES)).status)
        self.assertEqual(415, (await self.post('import', {'data': ''})).status)
        self.assertEqual(415, (await self.request('POST', '/api/login', json.dumps({'secret': self.secret}).encode(),
                                                  BYTES)).status)
        self.untouched()
        self.assertEqual([], self.node.imported)

    async def test_changes_only_by_post(self):
        for name in ('send', 'erase', 'quit', 'running', 'remove'):
            self.assertEqual(404, (await self.get(name)).status, name)
        for method in ('PUT', 'DELETE', 'PATCH', 'OPTIONS', 'HEAD'):
            reply = await self.request(method, self.base + 'erase', headers={'Cookie': self.cookie})
            self.assertEqual(405, reply.status, method)
            self.assertFalse([h for h in reply.headers if h.lower().startswith('access-control')])
        self.untouched()


class Headers(Case):
    def check(self, reply):
        self.assertEqual(
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            reply.headers['Content-Security-Policy'])
        self.assertEqual('same-origin', reply.headers['Cross-Origin-Resource-Policy'])
        self.assertEqual('same-origin', reply.headers['Cross-Origin-Opener-Policy'])
        self.assertEqual('nosniff', reply.headers['X-Content-Type-Options'])
        self.assertEqual('no-referrer', reply.headers['Referrer-Policy'])
        self.assertEqual('no-store', reply.headers['Cache-Control'])
        self.assertNotIn('Server', reply.headers)

    async def test_local_typefaces_and_licences(self):
        static = Path(server.__file__).parent / 'static'
        for face in ('RethinkSans', 'SplineSansMono'):
            for name, kind in ((face + '.ttf', 'font/ttf'), (f'OFL-{face}.txt', 'text/plain; charset=utf-8')):
                with self.subTest(name=name):
                    reply = await self.request('GET', '/' + name)
                    self.check(reply)
                    self.assertEqual((200, kind), (reply.status, reply.headers['Content-Type']))
                    self.assertEqual((static / name).read_bytes(), reply.body)
                    self.assertNotIn('Set-Cookie', reply.headers)

    async def test_every_answer_carries_them(self):
        self.check(await self.login())
        for target in ('/', '/app.js', '/style.css', '/strings.json', '/icon.svg', '/nothing'):
            self.check(await self.request('GET', target))
        self.check(await self.get('state'))
        self.check(await self.get('nothing'))
        self.check(await self.request('PUT', '/'))
        reader, _ = await self.connect(self.head('GET', self.base + 'events',
                                                 {'Host': self.own, 'Cookie': self.cookie}))
        self.check(Reply(await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 5)))


class Files(Case):
    async def test_static_files_are_a_fixed_list(self):
        self.assertEqual({'/', '/app.js', '/style.css', '/strings.json', '/icon.svg',
                          '/RethinkSans.ttf', '/SplineSansMono.ttf', '/OFL-RethinkSans.txt',
                          '/OFL-SplineSansMono.txt'}, set(server.STATIC))
        await self.login()
        for name in ('../server.py', '..%2fserver.py', 'static/app.js', '/etc/passwd', 'state/../../server.py',
                     'state?x=1', 'index.html', 'Unknown.ttf', 'rethinkSans.ttf', 'SplineSansMono.ttf?x',
                     'static/RethinkSans.ttf', 'OFL-Unknown.txt'):
            for target, headers in (('/' + name, {}), (self.base + name, {'Cookie': self.cookie})):
                reply = await self.request('GET', target, headers=headers)
                self.assertIn(reply.status, (403, 404), target)
                self.assertEqual(b'', reply.body)


class Limits(Case):
    async def test_no_request_bodies_on_reads(self):
        for value in ('1', '-1', 'invalid'):
            self.assertEqual(400, (await self.get('state', {'Content-Length': value})).status)
        self.assertEqual(200, (await self.get('state', {'Content-Length': '0'})).status)

    async def test_oversized_and_ambiguous_requests(self):
        host = f'Host: {self.own}\r\n'.encode()
        line = b'GET / HTTP/1.1\r\n' + host
        many = b''.join(b'X-%d: a\r\n' % i for i in range(60))
        long = b''.join(b'X-%d: %s\r\n' % (i, b'a' * 500) for i in range(20))
        for request, status in (
                (line + b'X: ' + b'a' * 9000 + b'\r\n\r\n', 431),
                (line + long + b'\r\n', 431),
                (line + many + b'\r\n', 400),
                (line + host + b'\r\n', 400),
                (line + b'Transfer-Encoding: chunked\r\n\r\n', 400),
                (line + b'Content-Length: 1\r\nContent-Length: 2\r\n\r\n', 400),
                (line + b'Bad Header: x\r\n\r\n', 400),
                (line + b' folded\r\n\r\n', 400),
                (b'GET / HTTP/1.0\r\n' + host + b'\r\n', 400),
                (f'GET http://{self.own}/ HTTP/1.1\r\n'.encode() + host + b'\r\n', 400),
                (b'\r\n\r\n', 400)):
            self.assertEqual(status, (await self.raw(request)).status, request[:60])

    async def test_bodies_are_limited_before_they_are_read(self):
        await self.login()
        for name, length, status in (('send', 8193, 413), ('erase', 100_000, 413), ('import', 10**9, 413),
                                     ('import', 32 * 1024 * 1024 + 1, 413), ('import', 'x', 400),
                                     ('send', 'x', 400), ('send', None, 400), ('send', '-1', 400)):
            headers = {'Cookie': self.cookie, 'Content-Length': None if length is None else str(length),
                       **(BYTES if name == 'import' else {})}
            self.assertEqual(status, (await self.request('POST', self.base + name, headers=headers)).status,
                             (name, length))
        self.assertEqual([], self.node.imported)
        reply = await self.request('POST', '/api/login', headers={'Content-Length': '257'})
        self.assertEqual(413, reply.status)
        for body in (b'{', b'[1]', b'"a"', b'\xff', b'[' * 5000):
            self.assertEqual(400, (await self.post('send', body)).status, body[:8])

    async def gone(self, reader):
        """Whether the server closed this connection without an answer."""
        try:
            return await asyncio.wait_for(reader.read(), 0.2) == b''
        except ConnectionError:
            return True
        except (TimeoutError, asyncio.TimeoutError):
            return False

    async def test_a_full_page_gives_the_place_of_the_oldest_silent_connection(self):
        with (mock.patch.object(server, 'MAX_CONNECTIONS', 3), mock.patch.object(server, 'FIRST_SECONDS', 30),
              mock.patch.object(server, 'LOGIN_SECONDS', 30)):
            silent = [await self.connect(), await self.connect(b'GET / HTTP/1.1\r\n'),
                      await self.connect(b'POST /api/login HTTP/1.1\r\nHost: ' + self.own.encode()
                                         + b'\r\nOrigin: http://' + self.own.encode()
                                         + b'\r\nContent-Type: application/json\r\nContent-Length: 50\r\n\r\n')]
            await asyncio.sleep(0.1)
            for at in range(3):  # also who sent half a head, or a whole one without the cookie of a session
                self.assertEqual(200, (await self.request('GET', '/')).status)
                self.assertEqual([True] * (at + 1) + [False] * (2 - at), [await self.gone(r) for r, _ in silent])
                await self.connect()
                await asyncio.sleep(0.05)

    async def test_connections_of_a_session_keep_their_place(self):
        await self.login()
        with mock.patch.object(server, 'MAX_CONNECTIONS', 2):
            first, second = await self.stream(), await self.stream()
            reader, _ = await self.connect(self.head('GET', '/', {'Host': self.own}))
            self.assertTrue(await self.gone(reader))
            self.assertFalse(await self.gone(first[0]) or await self.gone(second[0]))
            second[1].close()
            await asyncio.sleep(0.1)
            silent, _ = await self.connect()
            await asyncio.sleep(0.1)
            await self.state()
            self.assertTrue(await self.gone(silent))
            self.assertFalse(await self.gone(first[0]))

    async def test_who_says_nothing_is_cut_soon(self):
        with mock.patch.object(server, 'FIRST_SECONDS', 0.2):
            silent, _ = await self.connect()
            started, _ = await self.connect(b'GET / HTTP/1.1\r\n')
            await asyncio.sleep(0.4)
            self.assertTrue(await self.gone(silent))
            self.assertFalse(await self.gone(started))
        self.assertLessEqual(server.FIRST_SECONDS, 3)

    async def test_an_unread_response_keeps_its_place_until_aborted(self):
        writer = mock.Mock()
        waiting = asyncio.Event()

        async def stalled():
            waiting.set()
            await asyncio.Future()

        writer.wait_closed = stalled
        with (mock.patch.object(server, 'WRITE_SECONDS', .1),
              mock.patch.object(self.page, '_serve_one', new_callable=mock.AsyncMock)):
            task = asyncio.create_task(self.page._accept(None, writer))
            await asyncio.wait_for(waiting.wait(), 1)
            self.assertIn(writer, self.page._writers)
            self.assertIn(writer, self.page._quiet)
            await asyncio.wait_for(task, 1)
        writer.transport.abort.assert_called_once()
        self.assertNotIn(writer, self.page._writers)
        self.assertNotIn(writer, self.page._quiet)

    async def test_shutdown_ends_outstanding_writes(self):
        writer = mock.Mock()
        self.page._writers.add(writer)
        await self.page.close()
        writer.transport.abort.assert_called_once()
        self.page._writers.clear()

    async def test_write_deadline(self):
        self.assertLessEqual(server.WRITE_SECONDS, 30)
        writer = mock.Mock()
        writer.drain.return_value = asyncio.Future()
        with mock.patch.object(server, 'WRITE_SECONDS', .05):
            async with asyncio.timeout(1):
                with self.assertRaises(TimeoutError):
                    await self.page._answer(writer, 200, b'body', 'text/plain')

    async def test_refusal_waits_for_unread_input(self):
        reader, writer = await self.connect(self.head('GET', '/', {'Host': 'wrong'}))
        self.assertIn(b'403', await asyncio.wait_for(reader.read(), 1))
        await asyncio.sleep(.05)  # let a premature close finish
        self.assertTrue(self.page._quiet)
        writer.close()

    async def test_a_slow_head_is_cut(self):
        with mock.patch.object(server, 'HEAD_SECONDS', 0.2):
            reader, _ = await self.connect(b'GET / HTTP/1.1\r\n')
            self.assertEqual(b'', await asyncio.wait_for(reader.read(), 2))

    async def test_a_slow_entrance_is_cut(self):
        self.assertLessEqual(server.LOGIN_SECONDS, 3)
        with mock.patch.object(server, 'LOGIN_SECONDS', 0.2):
            reader, _ = await self.connect(self.head('POST', '/api/login', {
                'Host': self.own, 'Origin': f'http://{self.own}', 'Content-Type': 'application/json',
                'Content-Length': '40'}) + b'{')
            self.assertEqual(b'', await asyncio.wait_for(reader.read(), 2))
        self.assertEqual([], self.page._sessions)

    async def test_a_slow_body_is_cut(self):
        await self.login()
        self.assertLessEqual(server.BODY_SECONDS, 30)
        with mock.patch.object(server, 'BODY_SECONDS', 0.2):
            reader, _ = await self.connect(self.head('POST', self.base + 'send', {
                'Host': self.own, 'Origin': f'http://{self.own}', 'Content-Type': 'application/json',
                'Cookie': self.cookie, 'Content-Length': '40'}) + b'{')
            self.assertEqual(b'', await asyncio.wait_for(reader.read(), 2))
        self.untouched()

    async def test_event_streams_are_counted_and_freed(self):
        await self.login()
        request = self.head('GET', self.base + 'events', {'Host': self.own, 'Cookie': self.cookie})
        with mock.patch.object(server, 'MAX_STREAMS', 1):
            reader, writer = await self.connect(request)
            await asyncio.wait_for(reader.readuntil(b'retry: 3000\n\n'), 5)
            self.assertEqual(429, (await self.raw(request)).status)
            writer.close()
            await asyncio.sleep(0.1)
            self.assertEqual({}, self.page._streams)

    async def test_one_file_at_a_time(self):
        await self.login()
        _, writer = await self.connect(self.head('POST', self.base + 'import', {
            'Host': self.own, 'Origin': f'http://{self.own}', 'Content-Type': 'application/octet-stream',
            'Cookie': self.cookie, 'Content-Length': '1000'}))
        await asyncio.sleep(0.1)
        self.assertEqual(429, (await self.post('import', b'DropNet4', BYTES)).status)
        self.assertEqual(429, (await self.get('export.dropnet')).status)
        self.assertEqual([], self.node.imported)
        writer.close()
        await asyncio.sleep(0.1)
        self.assertEqual(200, (await self.get('export.dropnet')).status)

    async def test_a_slow_file_is_cut(self):
        await self.login()
        self.assertLessEqual(server.FILE_SECONDS, 120)
        with mock.patch.object(server, 'FILE_SECONDS', 0.2):
            reader, _ = await self.connect(self.head('POST', self.base + 'import', {
                'Host': self.own, 'Origin': f'http://{self.own}', 'Content-Type': 'application/octet-stream',
                'Cookie': self.cookie, 'Content-Length': '1000'}) + b'DropNet4')
            self.assertEqual(b'', await asyncio.wait_for(reader.read(), 2))
        self.assertEqual([], self.node.imported)
        self.assertFalse(self.page._busy)


class Logs(Case):
    async def test_a_failed_read_returns_an_empty_error(self):
        await self.login()
        for path, obj, name in (('chat/1/10', self.node, 'messages'), ('state', self.node, 'overview'),
                                ('report', self.host, 'report'), ('code.svg', server.views, 'qr_svg')):
            with (self.subTest(path=path), mock.patch.object(obj, name, side_effect=OSError('private words')),
                  self.assertLogs('dropnet.web') as logs):
                reply = await self.get(path)
                self.assertEqual((500, b''), (reply.status, reply.body))
                self.assertNotIn('private', str(logs.output))
                self.assertEqual('no-store', reply.headers['Cache-Control'])

    async def test_an_import_that_cannot_be_saved_releases_the_file(self):
        await self.login()
        for close_error in (False, True):
            with self.subTest(close_error=close_error), mock.patch.object(server.tempfile, 'TemporaryFile') as opened:
                opened.return_value.__enter__.return_value.write.side_effect = OSError('private words')
                if close_error:
                    opened.return_value.__exit__.side_effect = OSError('private words')
                reply = await self.post('import', b'DropNet4', BYTES)
                self.assertEqual((500, b''), (reply.status, reply.body))
                self.assertFalse(self.page._busy)
                self.assertFalse(self.node.imported)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        noisy = logging.getLogger('asyncio')  # the test loop runs in debug mode
        self.addCleanup(noisy.setLevel, noisy.level)
        noisy.setLevel(logging.WARNING)

    async def test_a_failing_command_logs_only_the_kind_of_error(self):
        await self.login()
        self.node.send = mock.Mock(side_effect=RuntimeError('private words of Alice'))
        with self.assertLogs(level=logging.DEBUG) as logs:
            reply = await self.post('send', {'contact': 1, 'text': 'private words', 'days': 3})
        self.assertEqual(500, reply.status)
        self.assertEqual(b'', reply.body)
        self.assertEqual(['ERROR:dropnet.web:command failed: RuntimeError'], logs.output)

    async def test_use_and_refusals_log_nothing(self):
        with self.assertNoLogs(level=logging.DEBUG):
            await self.post('add', {'name': 'Dana', 'code': sample_identity(9).code()})
            await self.post('send', {'contact': self.contact('Alice').id, 'text': 'private words', 'days': 1})
            await self.state()
            await self.request('GET', '/', headers={'Host': 'evil.example'})
            await self.post('send', b'{')


class Commands(Case):
    async def test_late_arrival_with_the_same_last_message_is_not_read(self):
        contact = self.node.contacts()[1].id
        last = self.node.messages(contact, 1)[0].id
        self.node._message(contact, 'late', MessageState.RECEIVED, 1)
        self.node._unread[contact] += 1
        asked = {'contact': contact, 'shown': 100, 'last': last, 'highest': last}
        self.assertFalse((await self.post('read', asked)).json()['ok'])
        self.assertFalse(self.node.read)
        asked['highest'] = max(m.id for m in self.node.messages(contact, 100))
        self.assertTrue((await self.post('read', asked)).json()['ok'])

    async def test_ambiguous_or_non_json_values_are_refused(self):
        for body in (b'{"on":true,"on":false}', b'{"on":false,"extra":NaN}'):
            self.assertEqual(400, (await self.post('running', body)).status)
        self.untouched()

    async def test_send_checks_the_key_seen_while_composing(self):
        person = self.node.contacts()[0]
        body = {'contact': person.id, 'text': 'test', 'days': 3, 'key': sample_identity(20).code()}
        self.assertEqual('not_verified', (await self.post('send', body)).json()['result'])
        self.untouched()
        body['key'] = person.key.code()
        self.assertEqual('saved', (await self.post('send', body)).json()['result'])

    async def test_separate_messages_check_every_code_and_stop_checks_the_change(self):
        first, second = self.node.contacts()[:2]
        contacts = [{'contact': c.id, 'key': c.key.code()} for c in (first, second)]
        body = {'contacts': contacts, 'text': 'separate', 'days': 3}
        for invalid in [[], contacts * 6, [1], [{}]]:
            self.assertEqual(400, (await self.post('sendmany', dict(body, contacts=invalid))).status)
        contacts[1]['key'] = first.key.code()
        self.assertEqual('not_verified', (await self.post('sendmany', body)).json()['result'])
        self.untouched()
        contacts[1]['key'] = second.key.code()
        self.assertEqual('saved', (await self.post('sendmany', body)).json()['result'])
        self.assertEqual([(c.id, 'separate', 3) for c in (first, second)], self.node.sent)
        changed = sample_identity(20).code()
        self.node.add_contact(second.name, changed, False)
        self.assertFalse((await self.post('cancelall', contacts[1])).json()['ok'])
        self.assertEqual({'ok': True, 'n': 1},
                         (await self.post('cancelall', dict(contacts[1], key=changed))).json())

    async def test_read_respects_the_server_cap(self):
        person = self.node.contacts()[0]
        for _ in range(3):
            self.node.receive(person.id, 'text')
        last = self.node.messages(person.id, 1)[0].id
        with mock.patch.object(server.views, 'MAX_MESSAGES', 2):
            body = {'contact': person.id, 'shown': 3, 'last': last}
            self.assertFalse((await self.post('read', body)).json()['ok'])
        self.assertFalse(self.node.read)

    async def test_state(self):
        state = await self.state()
        self.assertEqual(self.node.me.code(), state['identity']['code'])
        self.assertEqual(13, len(state['identity']['number'].split()))
        self.assertEqual(['Alice', 'Bob', 'Carol', 'Rifugio Nord'], [c['name'] for c in state['contacts']])
        changed = self.contact('Rifugio Nord')
        self.assertEqual(changed.pending_key.code(), state['contacts'][3]['code'])
        self.assertEqual(['bluetooth', 'network'], [link['kind'] for link in state['links']])
        self.assertIn(['segno', 'BSD-3-Clause'], state['notices'])
        self.assertEqual(SEGNO, state['qr'])

    async def test_only_what_was_shown_is_marked_as_read(self):
        bob = self.contact('Bob').id
        for text in ('one', 'two', 'three'):
            self.node.receive(bob, text)
        ids = [m.id for m in self.node.messages(bob, 10)]
        self.assertEqual(4, self.node.chats()[0].unread)
        for shown, last in ((2, ids[-1]), (3, ids[-1]), (4, ids[-2]), (10, 0)):
            self.assertEqual({'ok': False}, (await self.post('read', {'contact': bob, 'shown': shown, 'last': last})).json())
        self.assertEqual([], self.node.read)
        self.node.receive(bob, 'four')  # arrives while the page asks: it was not shown
        self.assertFalse((await self.post('read', {'contact': bob, 'shown': 4, 'last': ids[-1]})).json()['ok'])
        self.assertEqual([], self.node.read)
        newest = self.node.messages(bob, 1)[0].id
        self.assertTrue((await self.post('read', {'contact': bob, 'shown': 5, 'last': newest})).json()['ok'])
        self.assertEqual([bob], self.node.read)

    async def test_a_whole_conversation_is_read_and_the_terminal_says_what_it_showed(self):
        alice, bob = self.contact('Alice').id, self.contact('Bob').id
        self.node._unread[alice] = 5  # more than the messages there are: nothing is further back
        last = self.node.messages(alice, 1)[0].id
        self.assertTrue((await self.post('read', {'contact': alice, 'shown': 100, 'last': last})).json()['ok'])
        self.assertTrue((await self.post('read', {'contact': bob})).json()['ok'])
        self.assertEqual([alice, bob], self.node.read)
        for body in ({'contact': bob, 'shown': 5}, {'contact': bob, 'last': 5}, {'contact': bob, 'shown': '5', 'last': 5},
                     {'contact': bob, 'shown': 5, 'last': -1}, {'shown': 5, 'last': 5}):
            self.assertEqual(400, (await self.post('read', body)).status, body)

    async def test_conversation_send_cancel_delete_read(self):
        alice, bob = self.contact('Alice').id, self.contact('Bob').id
        reply = await self.post('send', {'contact': alice, 'text': 'ciao <b>', 'days': 7})
        self.assertEqual({'result': 'saved'}, reply.json())
        self.assertEqual([(alice, 'ciao <b>', 7)], self.node.sent)
        last = (await self.get(f'chat/{alice}/2')).json()['messages']
        self.assertEqual(['ciao <b>', True, 'waiting'], [last[-1][k] for k in ('text', 'mine', 'state')])
        self.assertEqual(2, len(last))
        self.assertTrue((await self.post('cancel', {'message': last[-1]['id']})).json()['ok'])
        self.assertTrue((await self.post('delete', {'message': last[-1]['id']})).json()['ok'])
        await self.post('read', {'contact': bob})
        self.assertEqual([bob], self.node.read)

    async def test_values_the_page_never_sends_are_refused(self):
        alice = self.contact('Alice').id
        for body in ({'contact': alice, 'text': 'x', 'days': 2}, {'contact': alice, 'text': 'x', 'days': True},
                     {'contact': True, 'text': 'x', 'days': 1}, {'contact': -1, 'text': 'x', 'days': 1},
                     {'contact': 2**70, 'text': 'x', 'days': 1}, {'contact': alice, 'text': '\ud800', 'days': 1},
                     {'contact': alice, 'text': 1, 'days': 1}, {'text': 'x', 'days': 1}):
            self.assertEqual(400, (await self.post('send', body)).status, body)
        self.untouched()
        self.assertEqual(404, (await self.post('open', {})).status)

    async def test_a_pasted_code_is_never_verified(self):
        for extra in ({}, {'in_person': True}, {'inPerson': True}):
            name = f'Dana{len(extra)}{"".join(extra)}'
            reply = await self.post('add', {'name': name, 'code': sample_identity(20 + len(name)).code(), **extra})
            self.assertEqual('added', reply.json()['result'])
            self.assertIs(ContactState.PENDING, self.contact(name).state)

    async def test_every_answer_to_a_new_contact_reaches_the_page(self):
        alice, carol = self.contact('Alice').id, self.contact('Carol').id
        for name, code, same, result in (
                ('', 'x', None, 'invalid_name'), ('Dana', 'x', None, 'invalid_code'),
                ('Dana', self.node.me.code(), None, 'self'),
                ('Dana', self.contact('Alice').key.code(), None, 'duplicate_key'),
                ('Alice', 'x', None, 'invalid_code'),
                ('Alice', self.contact('Alice').key.code(), None, 'unchanged'),
                ('Alice', sample_identity(30).code(), alice, 'key_changed'),
                ('Carol', sample_identity(31).code(), carol, 'replaced')):
            body = {'name': name, 'code': code} | ({} if same is None else {'same': same})
            self.assertEqual(result, (await self.post('add', body)).json()['result'], name)

    async def test_a_name_that_exists_gets_another_code_only_after_the_question(self):
        alice, carol = self.contact('Alice'), self.contact('Carol')
        code = sample_identity(30).code()
        for name, same in (('Alice', None), (' ALICE\n', None), ('Alice', carol.id), ('Alice', 0)):
            body = {'name': name, 'code': f' {code}\n'} | ({} if same is None else {'same': same})
            self.assertEqual({'result': 'same_name', 'contact': alice.id, 'name': 'Alice'},
                             (await self.post('add', body)).json(), body)
        self.assertEqual({'result': 'same_name', 'contact': carol.id, 'name': 'Carol'},
                         (await self.post('add', {'name': 'carol', 'code': code})).json())
        self.assertEqual((alice, carol), (self.contact('Alice'), self.contact('Carol')))
        for same in ('1', True, -1, None):
            self.assertEqual(400, (await self.post('add', {'name': 'Alice', 'code': code, 'same': same})).status)
        reply = await self.post('add', {'name': 'Alice', 'code': code, 'same': alice.id})
        self.assertEqual({'result': 'key_changed', 'contact': alice.id}, reply.json())
        self.assertIs(ContactState.KEY_CHANGED, self.contact('Alice').state)

    async def test_verification_is_bound_to_the_key_that_was_shown(self):
        carol = self.contact('Carol')
        shown = carol.shown_key.code()
        await self.post('add', {'name': 'Carol', 'code': sample_identity(40).code(), 'same': carol.id})
        self.assertFalse((await self.post('verify', {'contact': carol.id, 'key': shown})).json()['ok'])
        self.assertIs(ContactState.PENDING, self.contact('Carol').state)
        now = self.contact('Carol').shown_key.code()
        self.assertTrue((await self.post('verify', {'contact': carol.id, 'key': now})).json()['ok'])
        self.assertIs(ContactState.VERIFIED, self.contact('Carol').state)
        self.assertEqual(400, (await self.post('verify', {'contact': carol.id, 'key': 'x'})).status)
        self.assertEqual(400, (await self.post('verify', {'contact': carol.id})).status)

    async def test_rename_remove_receipts(self):
        carol = self.contact('Carol').id
        self.assertEqual('replaced', (await self.post('rename', {'contact': carol, 'name': 'Carla'})).json()['result'])
        await self.post('remove', {'contact': carol})
        self.assertNotIn('Carla', [c.name for c in self.node.contacts()])
        await self.post('receipts', {'on': False})
        self.assertFalse(self.node.receipts)

    async def test_files(self):
        reply = await self.get('export.dropnet')
        self.assertEqual(b'DropNet4', reply.body)
        self.assertIn('attachment', reply.headers['Content-Disposition'])
        self.node.left_out = 7
        reply = await self.post('import', b'DropNet4' + bytes(20_000), BYTES)
        self.assertEqual({'stored': 3, 'known': 1, 'refused': 7, 'damaged': False}, reply.json())
        self.assertEqual([(b'DropNet4', 20_008)], self.node.imported)
        for body in (b'!!!', b''):
            self.assertEqual({'stored': 0, 'known': 0, 'refused': 0, 'damaged': True},
                             (await self.post('import', body, BYTES)).json())
        self.assertFalse(self.page._busy)

    async def test_a_failing_import_or_export_frees_the_place(self):
        logging.getLogger('dropnet.web').setLevel(logging.CRITICAL)
        self.addCleanup(logging.getLogger('dropnet.web').setLevel, logging.NOTSET)
        self.node.import_steps = mock.Mock(side_effect=OSError('disk'))
        self.assertEqual(500, (await self.post('import', b'DropNet4', BYTES)).status)
        self.node.export = mock.Mock(side_effect=OSError('disk'))
        self.assertEqual(500, (await self.get('export.dropnet')).status)
        self.assertFalse(self.page._busy)

    async def test_program_commands(self):
        self.assertIn(b'test report', (await self.get('report')).body)
        await self.post('running', {'on': False})
        self.assertFalse((await self.state())['running'])
        for body in ({}, {'confirm': 1}, {'confirm': 'true'}, {'confirm': False}):
            self.assertEqual(400, (await self.post('erase', body)).status, body)
        self.assertEqual(0, self.host.erased)
        self.assertEqual(200, (await self.post('erase', {'confirm': True})).status)
        self.assertEqual(1, self.host.erased)
        self.assertEqual([], (await self.state())['contacts'])
        self.assertEqual(200, (await self.post('quit', {})).status)
        self.assertTrue(self.host.stop.is_set())

    @unittest.skipUnless(SEGNO, 'segno is not installed')
    async def test_refresh_does_not_render_a_qr_code(self):
        with mock.patch('segno.make') as make:
            self.assertTrue((await self.state())['qr'])
            make.assert_not_called()

    @unittest.skipUnless(SEGNO, 'segno is not installed')
    async def test_qr_code(self):
        reply = await self.get('code.svg')
        self.assertEqual((200, 'image/svg+xml'), (reply.status, reply.headers['Content-Type']))
        self.assertTrue(reply.body.startswith(b'<svg'))
        self.assertNotIn(b'<script', reply.body)

    async def test_without_segno_the_code_stays_usable(self):
        with mock.patch.dict('sys.modules', {'segno': None}):
            state = await self.state()
            self.assertFalse(state['qr'])
            self.assertTrue(state['identity']['code'])
            self.assertEqual(404, (await self.get('code.svg')).status)


class Persistence(Case):
    async def test_real_states_after_reopening_and_a_failed_cancel(self):
        from dropnet_node.node import Node
        from dropnet_node.policy import HOUR
        from test_node import exchange

        now = 494_000 * HOUR
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def open_node(name):
            node = Node(root / name, wall=lambda: now)
            self.addCleanup(node.close)
            return node

        a = self.host.node = open_node('a')
        b = open_node('b')
        _, peer = a.add_contact('Peer', b.me.code(), True)
        b.add_contact('Peer', a.me.code(), True)

        async def send():
            result = await self.post('send', {'contact': peer.id, 'text': 'example', 'days': 1})
            self.assertEqual('saved', result.json()['result'])
            return a.messages(peer.id, 1)[0].id

        async def check(states, pending):
            messages = (await self.get(f'chat/{peer.id}/10')).json()['messages']
            self.assertEqual(states, [m['state'] for m in messages])
            state = await self.state()
            self.assertEqual(messages[-1], state['chats'][0]['last'])
            self.assertEqual(pending, state['overview']['travelling'])

        await send()
        await check(['waiting'], 1)
        exchange(a, b)
        b.maintain()
        a.close()
        a = self.host.node = open_node('a')
        await check(['travelling'], 1)
        now += 2 * HOUR
        b.maintain()
        exchange(b, a)
        await check(['delivered'], 0)
        mid = await send()
        with mock.patch.object(a._store, 'learn', side_effect=OSError), self.assertLogs('dropnet.web'):
            self.assertEqual(500, (await self.post('cancel', {'message': mid})).status)
        await check(['delivered', 'waiting'], 1)
        self.assertTrue((await self.post('cancel', {'message': mid})).json()['ok'])
        await send()
        now = a.messages(peer.id, 1)[0].expires
        a.close()
        self.host.node = open_node('a')
        await check(['delivered', 'cancelled', 'expired'], 0)


class LargeFiles(Case):
    """Files of messages pass through a private file without a name, never through memory as a whole."""
    SIZE = 8 * 1024 * 1024

    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.host.folder = Path(folder.name)
        await self.login()

    async def send(self, name, pieces):
        reader, writer = await self.connect(self.head('POST', self.base + name, {
            'Host': self.own, 'Origin': f'http://{self.own}', 'Cookie': self.cookie,
            'Content-Length': str(sum(map(len, pieces))), **BYTES}))
        for piece in pieces:
            writer.write(piece)
            await writer.drain()
        return Reply(await asyncio.wait_for(reader.read(), 20))

    async def test_an_import_is_read_in_steps_that_leave_time_to_the_links(self):
        turns, seen = [0], []

        async def others():
            while True:
                turns[0] += 1
                await asyncio.sleep(0)

        def steps(source):
            for at in range(5):
                seen.append((turns[0], os.listdir(self.host.folder), source.read(8)))
                yield Imported(at, 0, 0, False)

        self.node.import_steps = steps
        self.node.import_ = mock.Mock(side_effect=AssertionError('in one go'))
        task = asyncio.create_task(others())
        self.addCleanup(task.cancel)
        with mock.patch.object(server.tempfile, 'TemporaryFile', wraps=tempfile.TemporaryFile) as made:
            reply = await self.send('import', [b'DropNet4' * 5])
        made.assert_called_once_with(dir=self.host.folder)
        self.assertEqual({'stored': 4, 'known': 0, 'refused': 0, 'damaged': False}, reply.json())
        self.assertEqual(5, len({turn for turn, _, _ in seen}))
        self.assertEqual([b'DropNet4'] * 5, [piece for _, _, piece in seen])
        if os.name == 'posix':
            self.assertEqual([[]] * 5, [names for _, names, _ in seen])
        self.assertEqual([], os.listdir(self.host.folder))

    async def test_a_large_import_takes_little_memory(self):
        piece = bytes(65536)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        reply = await self.send('import', [b'DropNet4'] + [piece] * (self.SIZE // len(piece)))
        peak = tracemalloc.get_traced_memory()[1]
        self.assertEqual(3, reply.json()['stored'])
        self.assertEqual([(b'DropNet4', self.SIZE + 8)], self.node.imported)
        self.assertLess(peak, self.SIZE // 4)

    async def test_a_large_export_takes_little_memory(self):
        self.node.export_bytes = self.SIZE
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        reader, _ = await self.connect(self.head('GET', self.base + 'export.dropnet',
                                                 {'Host': self.own, 'Cookie': self.cookie}))
        head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 5)
        self.assertIn(f'Content-Length: {self.SIZE + 8}\r\n'.encode(), head)
        self.assertEqual([], os.listdir(self.host.folder) if os.name == 'posix' else [])
        size = 0
        while piece := await asyncio.wait_for(reader.read(65536), 5):
            size += len(piece)
        self.assertEqual(self.SIZE + 8, size)
        self.assertLess(tracemalloc.get_traced_memory()[1], self.SIZE // 4)
        await asyncio.sleep(0.05)
        self.assertFalse(self.page._busy)

class Carrier(Case):
    identity = False

    async def test_a_carrier_does_not_run_personal_commands(self):
        self.assertEqual(400, (await self.post('receipts', {'on': False})).status)
        self.assertEqual(400, (await self.post('add', {'name': 'test', 'code': sample_identity(5).code()})).status)
        self.assertFalse(self.node.contacts())

    async def test_a_node_without_identity_has_no_contacts_to_show(self):
        state = await self.state()
        self.assertEqual((None, [], [], False),
                         (state['identity'], state['contacts'], state['chats'], state['qr']))
        self.assertEqual(404, (await self.get('code.svg')).status)


class Events(Case):
    async def stream(self):
        await self.login()
        return await super().stream()

    async def test_a_stream_ends_with_its_session(self):
        reader, _ = await self.stream()
        self.now += 12 * 3600 + 1
        with mock.patch.object(server, 'PING_SECONDS', 0.1):
            self.page.changed()
            await asyncio.sleep(0.5)
        self.assertNotIn(b'ping', await asyncio.wait_for(reader.read(), 2))
        self.assertEqual({}, self.page._streams)

    async def test_events_do_not_extend_an_idle_session(self):
        reader, _ = await self.stream()
        self.now += server.SESSION_SECONDS + 1
        self.page.changed()
        self.assertEqual(b'', await asyncio.wait_for(reader.readline(), 2))

    async def event(self, reader):
        return await asyncio.wait_for(reader.readuntil(b'\n\n'), 5)

    async def test_changes_of_the_node_reach_the_page_without_their_content(self):
        reader, _ = await self.stream()
        self.node.receive(self.contact('Bob').id, 'private words')
        self.assertEqual(b'event: change\ndata: arrived\n\n', await self.event(reader))
        self.page.changed()
        self.assertEqual(b'event: change\ndata: other\n\n', await self.event(reader))

    async def test_a_new_node_after_erase_is_watched(self):
        reader, _ = await self.stream()
        await self.post('erase', {'confirm': True})
        self.assertEqual(b'event: change\ndata: other\n\n', await self.event(reader))
        self.host.node.receive(1, 'x')
        self.assertEqual(b'event: change\ndata: arrived\n\n', await self.event(reader))

    async def test_close_ends_the_streams(self):
        reader, _ = await self.stream()
        await asyncio.wait_for(self.page.close(), 5)
        self.assertNotIn(b'event', await asyncio.wait_for(reader.read(), 5))

    async def test_the_listener_of_others_is_kept_and_restored(self):
        heard = []
        node = FakeNode()
        node.on_change = heard.append
        page = await serve(FakeHost(node))
        node.receive(node.contacts()[0].id, 'x')
        self.assertEqual(1, len(heard))
        await page.close()
        self.assertEqual(heard.append, node.on_change)


if __name__ == '__main__':
    unittest.main()
