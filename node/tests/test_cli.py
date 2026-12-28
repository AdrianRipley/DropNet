# SPDX-License-Identifier: GPL-3.0-or-later
"""The commands, first on a folder nobody uses and then through a running program."""
import asyncio
import contextlib
import io
import json
import logging
import os
import random
import re
import signal
import sqlite3
import string
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock
from urllib.request import url2pathname
from urllib.parse import urlsplit

from dropnet_node import app, cli
from dropnet_node.api import AddResult, ContactState, MessageState, SendResult
from dropnet_node.frames import FILE_MAGIC, write_file
from dropnet_node.policy import HOUR
from dropnet_node.web import server
from memory import fake_envelope

BARE = app.Options(bluetooth=False, network=False)


class Terminal(io.StringIO):
    def isatty(self):
        return True


def dropnet(*words, typed=None, piped='', tty=False):
    """(exit status, output, errors). `typed` are the lines written by the user at a terminal."""
    out, err = Terminal() if tty else io.StringIO(), io.StringIO()
    stdin = Terminal() if typed is not None else io.StringIO(piped)
    level = logging.lastResort, logging.getLogger('dropnet').handlers
    with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, 'stdin', stdin),
          mock.patch('builtins.input', mock.Mock(side_effect=[*(typed or []), EOFError]))):
        try:
            status = cli.main([str(word) for word in words])
        except SystemExit as end:  # --help and --version
            status = end.code or 0
        finally:
            logging.lastResort, logging.getLogger('dropnet').handlers = level
    return status, out.getvalue(), err.getvalue()


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.mine, self.friend = self.root / 'mine', self.root / 'friend'
        self.enterContext(mock.patch.dict(os.environ, {'LC_ALL': 'en_US.UTF-8'}))
        self.enterContext(mock.patch.object(cli.webbrowser, 'open', side_effect=AssertionError('no browser here')))
        for folder in (self.mine, self.friend):
            self.make(folder)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 60  # its warning would look like one of a command

    def make(self, folder, **options):
        cli.prepare(folder)
        app.Program(folder, app.Options(bluetooth=False, network=False, **options)).close()

    def ok(self, *words, folder=None, **options):
        name, *rest = words
        status, out, err = dropnet(name, '--folder', folder or self.mine, *rest, **options)
        self.assertEqual((status, err), (0, ''), out)
        return out

    def no(self, status, *words, folder=None, **options):
        name, *rest = words
        got, out, err = dropnet(name, '--folder', folder or self.mine, *rest, **options)
        self.assertEqual(got, status, out + err)
        return err or out

    def code(self, folder):
        return self.ok('code', folder=folder).splitlines()[0]

    @contextlib.asynccontextmanager
    async def on(self, folder=None, **options):
        ready = asyncio.Event()
        program = app.Program(folder or self.mine, app.Options(bluetooth=False, network=False, **options))
        task = asyncio.create_task(program.run(lambda program: ready.set()))
        async with asyncio.timeout(20):
            await ready.wait()
        try:
            yield program
        finally:
            program.quit()
            await task

    async def everything(self):
        """What a person does, the same with the program on and off."""
        def ok(*words, **options):
            return asyncio.to_thread(self.ok, *words, **options)

        def no(*words, **options):
            return asyncio.to_thread(self.no, *words, **options)

        theirs = await asyncio.to_thread(self.code, self.friend)
        out = await ok('add', 'Bob', theirs, typed=[''])
        self.assertIn('still to be verified', out)
        self.assertIn(f'Bob · {cli.text("contact.pending")}\n', await ok('status'))
        await no(1, 'send', 'Bob', 'hello')
        out = await ok('add', 'Bob', theirs, typed=['yes'])
        self.assertRegex(out, r'(\w{4} ){12}\w{4}')
        self.assertIn(f'Bob · {cli.text("contact.verified")}\n', await ok('status'))
        await ok('send', 'bob', 'hello', 'there', '--days', '1')
        self.assertIn('Your messages on their way: 1 (including those waiting)', await ok('status'))
        self.assertIn('hello there', await ok('messages', 'Bob'))
        self.assertIn('Bob', await ok('messages'))
        self.assertIn('no contact', await no(1, 'messages', 'Eve'))
        self.assertIn('no contact', await no(1, 'send', 'Eve', 'hello'))
        await no(1, 'add', 'Eve', 'dropnet:1:nothing')
        self.assertIn('test report', await ok('status', '--report'))

        file = self.root / 'stick.dropnet'
        self.assertIn('1 item written to', await ok('export', file))
        self.assertTrue(file.read_bytes().startswith(FILE_MAGIC))
        before = file.read_bytes()
        self.assertIn('exists', await no(1, 'export', file))
        self.assertEqual(file.read_bytes(), before)
        mine = await ok('code')
        await asyncio.to_thread(self.ok, 'add', 'Alice', mine.splitlines()[0], folder=self.friend, typed=['YES'])
        await asyncio.to_thread(self.ok, 'import', file, folder=self.friend)
        self.assertIn('Messages to read: 1', await asyncio.to_thread(self.ok, 'status', folder=self.friend))
        self.assertIn('Alice · 1 to read', await asyncio.to_thread(self.ok, 'messages', folder=self.friend))
        self.assertIn('  hello there', await asyncio.to_thread(self.ok, 'messages', 'Alice', folder=self.friend))
        self.assertIn('Messages to read: 0', await asyncio.to_thread(self.ok, 'status', folder=self.friend))

        damaged = self.root / 'damaged.dropnet'
        damaged.write_bytes(file.read_bytes()[:-5])
        await no(1, 'import', damaged)
        await no(1, 'import', self.root / 'missing.dropnet')

        self.assertIn('Nothing was done', await no(1, 'erase', typed=['yes']))
        await no(1, 'erase')
        self.assertIn('Bob', await ok('status'))
        await ok('erase', typed=['ERASE'])


class CommandsTest(Case):
    async def test_no_truncated_or_oversized_sends(self):
        self.ok('add', 'Peer', self.code(self.friend), typed=['yes'])

        def check():
            for value in ('x' * 9000, 'x' + ' ' * 65535 + 'y'):
                self.assertIn('too long', self.no(1, 'send', 'Peer', piped=value))
            self.assertFalse(self.database('SELECT id FROM message'))

        await self.off_and_on(check)

    @unittest.skipUnless(os.name == 'posix', 'Unix permissions')
    async def test_private_export_even_with_a_shared_default_mode(self):
        path = self.root / 'é 💬.dropnet'

        def check():
            mode = os.umask(0o022)
            try:
                self.ok('export', path)
                self.assertEqual(0o600, path.stat().st_mode & 0o777)
            finally:
                os.umask(mode)
                path.unlink(missing_ok=True)

        await self.off_and_on(check)

    async def test_invalid_export_is_not_reported_or_left_as_complete(self):
        for content in (b'', FILE_MAGIC + b'\0', FILE_MAGIC + b'\0\3ab'):
            path = self.root / f'part-{len(content)}.dropnet'
            with self.subTest(content=content), mock.patch.object(cli.Off, 'export', lambda _, out: out.write(content)):
                self.assertIn('cannot be read', self.no(1, 'export', path))
                self.assertFalse(path.exists())

    async def test_bad_reply_has_a_clear_error(self):
        async with self.on() as program:
            path = self.root / 'file.dropnet'
            path.write_bytes(FILE_MAGIC)

            async def junk(writer, *args):
                await program.page._answer(writer, 200, b'?', 'application/json')

            async def bad_import(session, headers, reader, writer):
                await reader.readexactly(int(headers['content-length']))
                await junk(writer)

            with mock.patch.object(program.page, '_import', bad_import):
                self.assertIn('did not answer', await asyncio.to_thread(self.no, 1, 'import', path))
            for length in (None, 'bad', '-1'):
                with self.subTest(length=length), mock.patch.object(cli.http.client.HTTPResponse, 'getheader',
                                                                   return_value=length):
                    self.assertIn('did not answer', await asyncio.to_thread(self.no, 1, 'status'))
            with mock.patch.object(program.page, '_json', junk):
                self.assertIn('did not answer', await asyncio.to_thread(self.no, 1, 'status'))

    async def off_and_on(self, check):
        """`check` with the program off and then with the program on, in a thread as another process would be."""
        with self.subTest('off'):
            await asyncio.to_thread(check)
        async with self.on():
            with self.subTest('on'):
                await asyncio.to_thread(check)

    def database(self, *words):
        with contextlib.closing(sqlite3.connect(self.mine / 'node.db')) as db, db:
            return db.execute(*words).fetchall()

    def new_code(self, name):
        self.make(self.root / name)
        return self.code(self.root / name)

    async def test_multiple_sends_and_stop_while_the_code_is_in_doubt(self):
        old = self.code(self.friend)
        new = self.new_code('replacement')
        self.ok('add', 'First', old, typed=['yes'])
        self.ok('add', 'Second', self.new_code('other'), typed=['yes'])

        def check():
            self.assertIn(cli.text('chat.separate', n=2), self.ok('send', '--also', 'Second', 'First', 'shared'))
            self.no(1, 'send', '--also', 'first', 'First', 'duplicate')
            self.ok('add', 'First', new, typed=['y', ''])
            self.no(1, 'send', '--also', 'First', 'Second', 'blocked')
            self.assertNotIn('blocked', self.ok('messages', 'Second'))
            self.ok('add', 'First', old, typed=['y', ''])
            self.no(1, 'send', 'First', 'blocked')
            self.assertIn(cli.text('detail.stopped', n=1), self.ok('cancel-pending', 'First'))
            self.assertIn(cli.text('state.cancelled'), self.ok('messages', 'First'))
            self.assertIn(cli.text('state.waiting'), self.ok('messages', 'Second'))
            self.ok('add', 'First', old, typed=['yes'])
            self.no(1, 'cancel-pending', 'First')
        await self.off_and_on(check)
        self.ok('add', 'First', new, typed=['y', 'yes'])
        self.assertIn(cli.text('msg.earlier'), self.ok('messages', 'First'))

    async def test_the_right_person(self):
        self.ok('add', 'Team', self.new_code('first'), typed=['yes'])
        self.ok('add', 'Other', self.new_code('second'), typed=['yes'])
        self.database("UPDATE contact SET name='team' WHERE name='Other'")  # the first versions allowed it

        def sent():
            return self.database('SELECT name, text FROM message JOIN contact ON contact.id=contact ORDER BY message.id')

        def check():
            self.database('DELETE FROM message')
            for name in ('Team', 'team', ' team '):
                self.ok('send', name, 'for ' + name.strip())
            expected = [('Team', 'for Team'), ('team', 'for team'), ('team', 'for team')]
            self.assertEqual(sent(), expected)
            self.assertIn('for Team', self.ok('messages', 'Team'))
            self.assertNotIn('for Team', self.ok('messages', 'team'))
            for words in (['send', 'TEAM', 'secret'], ['messages', 'TEAM'], ['add', 'TEAM', self.code(self.friend)]):
                message = self.no(1, *words)
                self.assertIn('Nothing was done', message)
                self.assertIn('\n  Team\n  team\n', message)
            self.assertEqual(sent(), expected)
        await self.off_and_on(check)

    async def test_a_name_that_is_already_there(self):
        self.ok('add', 'Bob', self.code(self.friend), typed=['yes'])
        codes = iter([self.new_code('phone'), self.new_code('computer')])

        def pending():
            return self.database('SELECT pending IS NOT NULL FROM contact')

        def check():
            self.database('UPDATE contact SET pending=NULL')
            code = next(codes)
            for answers in ({'typed': ['n']}, {'typed': ['']}, {}):
                self.assertIn('different name', self.no(1, 'add', 'bob', code, **answers))
                self.assertEqual(pending(), [(0,)])
            self.assertIn(text('add.key_changed'), self.ok('add', 'bob', code, typed=['y', '']))
            self.assertEqual(pending(), [(1,)])
            self.ok('add', 'bob', code, typed=[''])  # the question is asked once for a code
        text = cli.text
        await self.off_and_on(check)

    async def test_the_code_of_a_contact_with_the_name_of_another(self):
        codes = [self.new_code(name) for name in ('first', 'second')]
        for name, code in zip(('Bob', 'Eve'), codes):
            self.ok('add', name, code, typed=['yes'])

        def check():
            before = self.database('SELECT name, key FROM contact ORDER BY id')
            self.assertIn(cli.text('add.duplicate_key'), self.no(1, 'add', 'bob', codes[1], typed=['y', 'yes']))
            self.assertEqual(self.database('SELECT name, key FROM contact ORDER BY id'), before)
        await self.off_and_on(check)

    async def test_unread_messages(self):
        self.ok('add', 'Bob', self.code(self.friend), typed=['yes'])
        now = int(time.time() * 1000)

        def receive(numbers, unread):
            for n in numbers:
                self.database('INSERT INTO message(contact,text,created,received,expires,state,unread) '
                              "SELECT id,?,?,?,?,'received',? FROM contact", (f'<{n}>', now + n, now + n, now // HOUR + 9, unread))

        def shown(*words):
            return [int(n) for n in re.findall('<([0-9]+)>', self.ok('messages', 'Bob', *words))]

        def unread():
            return self.database('SELECT count(*) FROM message WHERE unread')[0][0]

        def check():
            self.database('DELETE FROM message')
            receive(range(10), 0)
            receive(range(10, 40), 1)
            self.assertEqual(shown('--count', '3'), list(range(10, 40)))
            self.assertEqual(unread(), 0)
            self.assertEqual(shown('--count', '3'), [37, 38, 39])
            receive([40], 1)
            self.assertEqual(shown('--count', '3'), [38, 39, 40])
            receive(range(41, 61), 1)
            with mock.patch.object(cli.views, 'MAX_MESSAGES', 15):
                out = self.ok('messages', 'Bob', '--count', '3')
            self.assertNotIn('<45>', out)
            self.assertIn('<46>', out)
            self.assertIn('5 older messages are still to read', out)
            self.assertEqual(unread(), 20)
            self.assertEqual(len(shown()), 20)
            self.assertEqual(unread(), 0)
            receive([8], 1)  # an older envelope opened after the others were read
            with mock.patch.object(cli.views, 'MAX_MESSAGES', 15):
                self.assertNotIn(8, shown('--count', '3'))
                self.assertEqual(unread(), 1)
            self.assertIn(8, shown('--count', '3'))
            self.assertEqual(unread(), 0)
        await self.off_and_on(check)

        receive([61], 1)
        node = cli.reach(self.mine)
        real = node.messages

        def meanwhile(*words):
            found = real(*words)
            receive([62], 1)
            return found
        node.messages = meanwhile
        with mock.patch.object(cli, 'reach', return_value=node):
            self.assertNotIn(62, shown())
        self.assertEqual(unread(), 2)  # the new one has not been shown
        self.assertEqual(shown()[-2:], [61, 62])

        receive([64], 1)
        node = cli.reach(self.mine)
        real = node.messages

        def late(*words):
            found = real(*words)
            receive([63], 1)
            return found

        node.messages = late
        with mock.patch.object(cli, 'reach', return_value=node):
            self.assertNotIn(63, shown())
        self.assertEqual(unread(), 2)  # a late opening kept the same last message

    async def test_a_file_in_several_times(self):
        file = self.root / 'large.dropnet'
        numbers = random.Random(5)
        limits = replace(app.PHONE, file_items=3)

        def check():
            now = int(time.time() * 1000) // HOUR
            file.write_bytes(write_file([fake_envelope(numbers, numbers.randbytes(16), now + 50) for _ in range(5)]))
            out = self.ok('import', file)
            self.assertIn('3 new items, 0 already here', out)
            self.assertIn('2 items were left out', out)
            self.assertIn('Import the same file again', out)
            out = self.ok('import', file)
            self.assertIn('2 new items, 3 already here', out)
            self.assertNotIn('left out', out)
            file.write_bytes(write_file([fake_envelope(numbers, numbers.randbytes(16), now - 50)]))
            out = self.ok('import', file)
            self.assertIn('1 item was left out because it has expired', out)
            self.assertNotIn('again to go on', out)
        with mock.patch.object(app, 'PHONE', limits):
            await self.off_and_on(check)

    async def test_an_export_that_breaks_off_leaves_no_file(self):
        async def half(page, writer):
            page._begin_answer(writer, 200, 'application/octet-stream', 1000)
            writer.write(FILE_MAGIC + bytes(100))
        file = self.root / 'half.dropnet'
        async with self.on() as program:
            with mock.patch.object(type(program.page), '_export', half):
                self.assertIn('did not answer', await asyncio.to_thread(self.no, 1, 'export', file))
        self.assertFalse(file.exists())

    async def test_import_goes_on_in_steps(self):
        file = self.root / 'large.dropnet'
        numbers = random.Random(6)
        file.write_bytes(write_file([fake_envelope(numbers, numbers.randbytes(16), int(time.time() * 1000) // HOUR + 50)
                                     for _ in range(600)]))
        with mock.patch.object(app.Node, 'import_', side_effect=AssertionError('all at once')):
            self.assertIn('600 new items', self.ok('import', file))

    async def test_program_off(self):
        await self.everything()
        self.assertFalse((self.mine / 'node.db').exists())
        self.assertIn('dropnet run', self.no(1, 'status'))

    async def test_program_on(self):
        opened = []
        real = app.Node.__init__

        def once(node, folder, **options):
            real(node, folder, **options)
            opened.append(folder)
        async with self.on() as program:
            before = program.node.me
            with mock.patch.object(app.Node, '__init__', once):
                await self.everything()
                self.assertNotEqual(program.node.me, before)
            self.assertEqual(opened.count(self.mine), 1)  # only the program itself, after erase
            self.assertIn("Other people's messages on board: 0", await asyncio.to_thread(self.ok, 'status'))

    async def test_open(self):
        self.assertIn('dropnet run', self.no(1, 'open'))
        async with self.on() as program:
            given, real = [], program.page.ticket

            def ticket(seconds):
                given.append((real(seconds), seconds))
                return given[-1][0]
            program.page.ticket = ticket
            with mock.patch.object(cli, 'has_screen', return_value=False):
                with mock.patch.dict(os.environ, {'SSH_CONNECTION': 'x'}):
                    out = await asyncio.to_thread(self.ok, 'open')
                (url, seconds), = given
                self.assertEqual(seconds, 600)
                self.assertIn(f'once and for 10 minutes; do not give it to anybody:\n  {url}\n', out)
                self.assertIn(f'ssh -L {program.page.port}:127.0.0.1:{program.page.port} ', out)
                self.assertNotIn(program.page.secret, out)
            loop = asyncio.get_running_loop()
            for works, visible in ((True, True), (False, False), (True, False)):
                given.clear()
                opened = []

                def browser(uri):
                    path = Path(url2pathname(urlsplit(uri).path))
                    opened.append((uri, path, path.read_text(), path.stat().st_mode & 0o777))
                    if visible:
                        loop.call_soon_threadsafe(program.page._redeem, given[0][0].partition('#')[2])
                    return works

                with (mock.patch.object(cli, 'has_screen', return_value=True),
                      mock.patch.object(cli, 'BROWSER_WAIT', .3),
                      mock.patch.object(cli.webbrowser, 'open', browser)):
                    out = await asyncio.to_thread(self.ok, 'open')
                self.assertEqual(given[0][1], 60)
                (uri, path, html, mode), = opened
                self.assertEqual(uri, path.as_uri())
                self.assertEqual(path.parent, self.mine)
                if os.name == 'posix':
                    self.assertEqual(mode, 0o600)
                self.assertIn('0;url=' + given[0][0], html)
                self.assertNotIn(program.page.secret, html + out)
                self.assertNotIn(given[0][0].partition('#')[2], uri + out)
                self.assertEqual(path.exists(), not visible)
                self.assertEqual([seconds for _, seconds in given[1:]], [] if visible else [600])
                if not visible:
                    self.assertIn(given[1][0], out)
        self.assertFalse(list(self.mine.glob('*.html')))

    async def test_unused_browser_file_expires(self):
        async with self.on() as program:
            with mock.patch.object(server, 'TICKET_SECONDS', .03):
                path = Path(program.page.browser_file())
            self.assertTrue(path.exists())
            await asyncio.sleep(.08)
            self.assertFalse(path.exists())

    def test_run_without_a_terminal_keeps_the_address_private(self):
        def stop(program):
            asyncio.get_running_loop().call_soon(program.quit)

        with (mock.patch.object(app, 'stop_on_signals', stop),
              mock.patch.object(cli, 'has_screen', return_value=True),
              mock.patch.object(server.Page, 'ticket', return_value='http://private') as ticket):
            out = self.ok('run', '--no-bluetooth', '--no-network')
        self.assertNotIn('http://', out)
        ticket.assert_not_called()
        cli.webbrowser.open.assert_not_called()

    def test_run_shows_and_opens_only_tickets(self):
        pages, opened = [], []
        loop = None

        async def serve(program):
            nonlocal loop
            loop = asyncio.get_running_loop()
            pages.append(await real(program))
            return pages[-1]

        def browser(url):
            try:
                path = Path(url2pathname(urlsplit(url).path))
                opened.append((path.read_text().split('0;url=')[1].split('"')[0], threading.current_thread().daemon))
            finally:
                loop.call_soon_threadsafe(signal.raise_signal, signal.SIGTERM)
        real = app.serve
        for name in {'SIGINT', 'SIGTERM', 'SIGHUP', 'SIGBREAK'} & {*dir(signal)}:
            self.addCleanup(signal.signal, getattr(signal, name), signal.getsignal(getattr(signal, name)))
        with (mock.patch.object(app, 'serve', serve), mock.patch.object(cli, 'has_screen', return_value=True),
              mock.patch.object(cli.webbrowser, 'open', browser)):
            out = self.ok('run', '--no-bluetooth', '--no-network', tty=True)
        (page,), ((url, daemon),), (shown,) = pages, opened, re.findall(r'http://\S+', out)
        self.assertTrue(daemon)
        self.assertNotIn(page.secret, out + url)
        self.assertNotEqual(shown, url)  # the one of the browser is used up
        self.assertIn('works once and for 10 minutes', out)
        for address in (shown, url):
            self.assertRegex(address, rf'^http://127\.0\.0\.1:{page.port}/#[\w-]{{40,}}$')

    async def test_program_without_page(self):
        async with self.on(page=False):
            for words in (['status'], ['open'], ['messages'], ['erase', '--yes']):
                self.assertIn('without', await asyncio.to_thread(self.no, 1, *words))

    async def test_an_old_page_file_is_not_trusted(self):
        async def stranger(reader, writer):
            asked.append(await reader.readline())
            writer.close()
        asked = []
        server = await asyncio.start_server(stranger, '127.0.0.1')
        async with server:
            port = server.sockets[0].getsockname()[1]
            app.write_private(self.mine, 'page.json', {'port': port, 'secret': 'secret'})
            self.assertIn('off', await asyncio.to_thread(self.ok, 'status'))
        self.assertEqual(asked, [])

    async def test_terminal_renews_a_lost_session_once(self):
        async with self.on() as program:
            node = await asyncio.to_thread(cli.reach_running, self.mine)
            for _ in range(server.MAX_SESSIONS):
                await asyncio.to_thread(cli.reach_running, self.mine)
            with mock.patch.object(node, '_login', wraps=node._login) as login:
                self.assertIn('#', await asyncio.to_thread(node.ticket, 60))
                login.assert_called_once()
                login.reset_mock()
                with mock.patch.object(program.page, '_authorised', side_effect=server.Refused(403)):
                    with self.assertRaises(cli.Stop):
                        await asyncio.to_thread(node.state)
                login.assert_called_once()

    async def test_brief_interruption_is_retried_but_a_change_is_never_repeated(self):
        async with self.on():
            real = cli.http.client.HTTPConnection.getresponse
            calls = []

            def interrupted(connection):
                calls.append(connection)
                if len(calls) == 1:
                    raise ConnectionResetError
                return real(connection)

            with mock.patch.object(cli.http.client.HTTPConnection, 'getresponse', interrupted):
                node = await asyncio.to_thread(cli.reach_running, self.mine)
                self.assertEqual(len(calls), 2)
                calls.clear()
                self.assertTrue(await asyncio.to_thread(node.state))
                self.assertEqual(len(calls), 2)
                calls.clear()
                with self.assertRaises(cli.Stop):
                    await asyncio.to_thread(node.ticket, 60)
                self.assertEqual(len(calls), 1)

    def test_disk_full_during_a_command(self):
        error = sqlite3.OperationalError()
        error.sqlite_errorcode = sqlite3.SQLITE_FULL
        with mock.patch.object(cli.Off, 'state', side_effect=error):
            message = self.no(75, 'messages')
        self.assertIn('free space', message)
        self.assertIn(str(self.mine), message)

    async def test_program_that_does_not_answer(self):
        async with self.on():
            app.write_private(self.mine, 'page.json', {'port': 1, 'secret': 'secret'})
            message = await asyncio.to_thread(self.no, 1, 'status')
            self.assertIn('did not answer', message)
            self.assertNotIn('secret', message)

    async def test_file_too_big_for_the_page(self):
        file = self.root / 'big'
        file.write_bytes(FILE_MAGIC + bytes(1000))
        async with self.on():
            with mock.patch.object(cli.views, 'MAX_IMPORT_BYTES', 1000):
                self.assertIn('too large', await asyncio.to_thread(self.no, 1, 'import', file))

    async def test_file_sent_in_chunks_even_to_the_running_program(self):
        class Guarded(io.BytesIO):
            def read(self, n=-1):
                if not 0 < n <= 65536:
                    raise AssertionError(n)
                return super().read(n)
        async with self.on():
            client = await asyncio.to_thread(cli.reach_running, self.mine)
            data = FILE_MAGIC + b'\x00\x01x' * 50_000
            result = await asyncio.to_thread(client.import_, Guarded(data))
            self.assertEqual(dict(stored=0, known=0, refused=0, damaged=False), result)
            pipe = Guarded(data)
            pipe.seekable = lambda: False
            self.assertEqual(result, await asyncio.to_thread(client.import_, pipe))

    async def test_file_inspection_cap_is_reported_with_program_on_or_off(self):
        file = self.root / 'many.dropnet'
        file.write_bytes(FILE_MAGIC + b'\x00\x01x' * 100_001)
        await self.off_and_on(lambda: self.assertIn('too large', self.no(1, 'import', file)))

    def test_broken_page_details_are_not_used_to_connect(self):
        for page in ({'port': 1}, {'port': -1, 'secret': 'x'}, {'port': '1', 'secret': 'x'}):
            app.write_private(self.mine, app.PAGE, page)
            with mock.patch.object(cli, 'On', side_effect=AssertionError), self.assertRaises(cli.Stop):
                cli.reach_running(self.mine)


class SmallThingsTest(Case):
    def test_bad_text_encoding_does_not_send_or_echo_a_message(self):
        self.ok('add', 'Peer', self.code(self.friend), typed=['yes'])
        for error in ('private\udcff', 'private\ud800'):
            reason = self.no(1, 'send', 'Peer', piped=error)
            self.assertIn('UTF-8', reason)
            self.assertNotIn('private', reason)

    def test_usage_does_not_repeat_user_input(self):
        for args in (['send', 'Peer', '--private', 'private words'], ['send', 'Peer', '--days', 'private words'],
                     ['add', '--private\n\x1b', 'private code'], ['private']):
            status, out, err = dropnet(*args)
            self.assertEqual((2, ''), (status, out))
            self.assertNotIn('private', err)
            self.assertNotIn('\x1b', err)
            self.assertEqual(1, err.count('\n'))
        self.assertIn('--days', dropnet('send', 'Peer', '--days', 'private')[2])
        self.assertIn('unknown argument', dropnet('status', '--private')[2])
        self.assertIn('1024', dropnet('run', '--port', '1')[2])

    def test_paths_do_not_control_the_terminal(self):
        err = self.no(1, 'import', self.root / 'line\n\x1b[2J\u202e')
        self.assertNotRegex(err.rstrip('\n'), r'[\x00-\x1f\u202e]')

    def test_run_returns_signal_handlers_to_the_caller(self):
        old = {getattr(signal, name): signal.getsignal(getattr(signal, name))
               for name in ('SIGINT', 'SIGTERM', 'SIGHUP', 'SIGBREAK') if hasattr(signal, name)}
        for number, handler in old.items():
            self.addCleanup(signal.signal, number, handler)
        with mock.patch.object(app.Program, '_run', return_value=True):
            self.ok('run', '--no-bluetooth', '--no-network')
        self.assertEqual(old, {number: signal.getsignal(number) for number in old})

    def test_library_warnings_do_not_reach_an_existing_log_handler(self):
        capture = io.StringIO()
        logger = logging.getLogger('bleak')
        previous = logger.propagate, logger.handlers

        def noisy(args):
            logging.getLogger('bleak.backends').warning('private device path')

        with mock.patch.object(logging.root, 'handlers', [logging.StreamHandler(capture)]), \
                mock.patch.object(cli, 'status', noisy):
            self.ok('status')
            self.assertEqual('', capture.getvalue())
        self.assertEqual(previous, (logger.propagate, logger.handlers))

    def test_start_requires_a_choice_or_an_explicit_carrier_or_service(self):
        cli.load_texts('en')

        def start(*words):
            return cli.options_of(cli.parser().parse_args(words), self.root / 'unused').start
        self.assertFalse(start('run'))
        self.assertFalse(start('run', '--always-on', '--no-page'))
        self.assertTrue(start('run', '--carrier'))
        self.assertTrue(start('service', 'install'))
        with mock.patch.dict(os.environ, {'SYSTEMD_EXEC_PID': str(os.getpid())}), mock.patch.object(sys, 'platform', 'linux'):
            self.assertFalse(start('run'))
            self.assertTrue(start('run', '--folder', 'unused'))

    def test_scan_every_four_seconds_only_on_carriers_including_service(self):
        cli.load_texts('en')
        args = cli.parser().parse_args(['run', '--scan-every-4s'])
        with self.assertRaises(cli.Stop) as refused:
            cli.options_of(args, self.mine)
        self.assertEqual(refused.exception.key, 'bad.scan')
        args = cli.parser().parse_args(['service', 'install', '--carrier', '--scan-every-4s'])
        self.assertIn('--scan-every-4s', cli.unit_text(args, self.root))
        options = cli.options_of(args, self.root / 'unused')
        self.assertTrue(options.scan_every_4s and options.start)
        program = app.Program(self.root / 'unused', options)
        self.addCleanup(program.close)
        self.assertTrue(program._links[app.LinkKind.BLUETOOTH].scan_every_4s)

    @unittest.skipUnless(sys.platform == 'linux', 'Linux carrier')
    def test_wrong_clock_in_status_report_and_file_commands(self):
        folder = self.root / 'carrier'
        path = self.root / 'messages.dropnet'
        with mock.patch('dropnet_node.node.time.time_ns', return_value=0):
            self.make(folder, carrier=True)
            self.assertIn('Waiting for the system clock', self.ok('status', folder=folder))
            self.assertIn('clock_waiting=1', self.ok('status', '--report', folder=folder))
            self.assertIn('Waiting for the system clock', self.no(1, 'export', path, folder=folder))
            self.assertFalse(path.exists())
            path.write_bytes(FILE_MAGIC)
            self.assertIn('Waiting for the system clock', self.no(1, 'import', path, folder=folder))

    def test_carrier(self):
        folder = self.root / 'carrier'
        self.make(folder, carrier=True)
        self.assertIn("Other people's messages", self.ok('status', folder=folder))
        for words in (['code'], ['send', 'Bob', 'x'], ['messages'], ['add', 'Bob', 'x']):
            self.assertIn('only carries', self.no(1, *words, folder=folder))
        cli.load_texts('en')
        args = cli.parser().parse_args(['run'])
        self.assertTrue(cli.options_of(args, folder).carrier)  # it stays a carrier without being told
        args.carrier = True
        with self.assertRaises(cli.Stop) as refused:
            cli.options_of(args, self.mine)
        self.assertEqual(refused.exception.key, 'bad.carrier')

    def test_what_others_write_cannot_drive_the_terminal(self):
        code = self.code(self.friend)
        self.ok('add', 'Bob', code, typed=['yes'])
        self.ok('send', 'Bob', 'one\x1b[2Jtwo\u202ethree\x07\nfour')
        out = self.ok('messages', 'Bob')
        self.assertFalse(re.search('[\x00-\x09\x0b-\x1f\x7f-\x9f\u202e]', out))
        self.assertIn('\n  four\n', out)

    def test_text_asked_or_piped(self):
        self.ok('add', 'Bob', self.code(self.friend), typed=['yes'])
        self.ok('send', 'Bob', typed=['typed here'])
        self.ok('send', 'Bob', piped='piped here')
        out = self.ok('messages', 'Bob')
        self.assertIn('typed here', out)
        self.assertIn('piped here', out)
        self.assertNotIn('typed here', self.ok('messages', 'Bob', '--count', '1'))

    def test_square_code_only_at_a_terminal(self):
        self.assertGreater(len(self.ok('code', tty=True).splitlines()), 15)
        self.assertEqual(len(self.ok('code').splitlines()), 3)

    def test_errors_say_only_their_kind(self):
        with mock.patch.object(cli, 'reach', side_effect=KeyError('private words')):
            message = self.no(1, 'status')
        self.assertIn('KeyError', message)
        self.assertNotIn('private', message)

    def test_usage(self):
        for words in ([], ['nothing'], ['add', 'Bob'], ['send', 'Bob', 'x', '--days', '2'], ['run', '--port', '80'],
                      ['run', '--peer', '8.8.8.8:4000'], ['run', '--peer', 'example.org:4000'], ['run', '--car']):
            with self.subTest(words):
                status, out, err = dropnet(*words)
                self.assertEqual((status, out, err.count('\n')), (2, '', 1))
                self.assertNotIn('Traceback', err)
        self.assertEqual(dropnet('--version')[:2], (0, f'DropNet {app.VERSION}\n'))
        for name in ('run', 'open', 'status', 'code', 'add', 'send', 'messages', 'export', 'import', 'service', 'erase'):
            self.assertIn(name, dropnet('--help')[1])
            self.assertEqual(dropnet(name, '--help')[0], 0)


class TextsTest(unittest.TestCase):
    def test_one_and_several(self):
        cli.load_texts('en')
        for key, one, several in (
                ('messages.missing', '1 older message is', '2 older messages are'),
                ('export.done', '1 item written', '2 items written'),
                ('import.done', '1 new item,', '2 new items,'),
                ('import.more', '1 item was', '2 items were'),
                ('import.stuck', '1 item was', '2 items were')):
            with self.subTest(key=key):
                for count, phrase in ((1, one), (2, several)):
                    self.assertIn(phrase, cli.text(key, n=count, stored=count, refused=count, known=0, file='f'))
        cli.load_texts('it')
        self.assertIn('1 elemento ', cli.text('export.done', n=1, file='f'))
        for count in (1, 2):
            self.assertNotIn('1 già presenti', cli.text('import.done', stored=count, known=1))

    def test_all_languages_say_the_same_things(self):
        texts = json.loads((cli.HERE / 'cli_strings.json').read_text('utf-8'))
        page = json.loads((cli.HERE / 'web/static/strings.json').read_text('utf-8'))

        def fields(value):
            return sorted(name for _, name, _, _ in string.Formatter().parse(value) if name)
        self.assertEqual(set(texts), {'en', 'it', 'fr', 'es', 'de', 'pt'})
        for lang, words in texts.items():
            with self.subTest(lang=lang):
                self.assertEqual({k: fields(v) for k, v in words.items()},
                                 {k: fields(v) for k, v in texts['en'].items()})
                self.assertTrue(all(v.strip() for v in words.values()))
                self.assertFalse(words.keys() & page[lang].keys())
                self.assertIn(words['erase.word'], words['erase.ask'])
                self.assertIn(words['add.yes'].upper(), words['add.ask'].upper())
                self.assertIn('[' + words['ask.yes'], words['service.ask'].lower())
        source = (cli.HERE / 'cli.py').read_text('utf-8')
        for key in re.findall(r"""(?<!\.)(?<!_)\b(?:text|say|ask|Stop)\('([\w.]+)'[,)]""", source):
            self.assertTrue(key in texts['it'] or key in page['it'], key)

    def test_every_outcome_has_its_words(self):
        for lang in ('en', 'it', 'fr', 'es', 'de', 'pt'):
            cli.load_texts(lang)
            for group, kind in (('add', AddResult), ('send', SendResult), ('contact', ContactState), ('state', MessageState)):
                words = [cli.text(f'{group}.{value.value}', n=2) for value in kind if value is not MessageState.RECEIVED]
                self.assertEqual(len(words), len({*words}))

    def test_language_of_the_system(self):
        for names, expected in (({'LANG': 'it_IT.UTF-8'}, 'it'), ({'LANG': 'de_DE.UTF-8'}, 'de'),
                                ({'LANG': 'fr_CA'}, 'fr'), ({'LANG': 'es-ES'}, 'es'),
                                ({'LANG': 'pt_PT.UTF-8'}, 'pt'), ({'LANG': 'nl_NL'}, 'en'),
                                ({'LC_ALL': 'en_GB', 'LANG': 'it_IT'}, 'en'), ({'LC_ALL': '', 'LANG': 'it'}, 'it'),
                                ({'LC_MESSAGES': 'it_CH', 'LANG': 'C'}, 'it')):
            with mock.patch.dict(os.environ, names, clear=True):
                self.assertEqual(cli.language(), expected, names)
        with mock.patch.dict(os.environ, {'LC_ALL': 'it_IT.UTF-8'}):
            self.assertIn('Prova: dropnet --help', dropnet('nothing')[2])


class FolderTest(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix', 'Unix permissions')
    def test_existing_folder_is_private_for_every_command(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'data'
            app.Program(folder, BARE).close()
            folder.chmod(0o755)
            for command in ('status', 'open', 'erase'):
                with self.subTest(command=command), mock.patch.object(cli.os, 'getuid', return_value=os.getuid() + 1):
                    status, _, _ = dropnet(command, '--folder', folder)
                    self.assertEqual(3, status)
            self.assertEqual(0, dropnet('status', '--folder', folder)[0])
            self.assertEqual(0o700, folder.stat().st_mode & 0o777)

    @unittest.skipUnless(os.name == 'posix', 'Unix symlinks')
    def test_never_chmod_a_folder_alias(self):
        with tempfile.TemporaryDirectory() as root:
            folder, alias = Path(root) / 'data', Path(root) / 'alias'
            folder.mkdir()
            folder.chmod(0o755)
            alias.symlink_to(folder)
            with self.assertRaises(cli.Stop):
                cli.prepare(alias)
            self.assertEqual(folder.stat().st_mode & 0o777, 0o755)

    def test_place_for_each_system(self):
        home = Path.home()
        data = str(Path(home.anchor) / 'data')  # absolute on the system that runs the test
        for system, names, expected in (
                ('linux', {}, home / '.local/share/dropnet'), ('linux', {'XDG_DATA_HOME': data}, Path(data) / 'dropnet'),
                ('linux', {'XDG_DATA_HOME': 'relative'}, home / '.local/share/dropnet'),
                ('darwin', {'XDG_DATA_HOME': data}, home / 'Library/Application Support/DropNet'),
                ('win32', {'LOCALAPPDATA': '/local'}, Path('/local/DropNet'))):
            with (mock.patch.object(cli.sys, 'platform', system), mock.patch.object(Path, 'home', lambda: home),
                  mock.patch.dict(os.environ, names, clear=True)):
                self.assertEqual(cli.usual_folder(), expected)

    @unittest.skipUnless(os.name == 'posix', 'permissions of Unix')
    def test_only_for_this_user(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'a/b'
            cli.prepare(folder)
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            folder.chmod(0o755)
            cli.prepare(folder)  # empty: it can become ours
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            with mock.patch.object(cli.os, 'getuid', return_value=os.getuid() + 1), self.assertRaises(cli.Stop) as refused:
                cli.prepare(folder)
            self.assertEqual(refused.exception.key, 'bad.folder_other')
            folder.chmod(0o755)
            (folder / 'photo.jpg').touch()
            with self.assertRaises(cli.Stop) as refused:
                cli.prepare(folder)
            self.assertEqual((refused.exception.key, refused.exception.status), ('bad.folder', 3))
            self.assertEqual(folder.stat().st_mode & 0o777, 0o755)
            with self.assertRaises(cli.Stop):
                cli.prepare(folder / 'photo.jpg')

    def test_damaged_data(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'data'
            cli.prepare(folder)
            app.Program(folder, BARE).close()
            (folder / 'keys.bin').write_bytes(b'damaged')
            status, _, err = dropnet('status', '--folder', folder)
            self.assertEqual(status, 3)
            self.assertIn('erase', err)
            self.assertEqual((folder / 'keys.bin').read_bytes(), b'damaged')
            self.assertEqual(dropnet('erase', '--yes', '--folder', folder)[0], 0)
            self.assertFalse((folder / 'keys.bin').exists())

    def test_errors_that_can_pass(self):
        full, broken = sqlite3.OperationalError('full'), sqlite3.DatabaseError('not a database')
        full.sqlite_errorcode, broken.sqlite_errorcode = sqlite3.SQLITE_FULL, sqlite3.SQLITE_NOTADB
        unit = (cli.HERE / 'dropnet.service').read_text()
        self.assertIn(f'\nRestartPreventExitStatus={cli.EXIT_FOLDER}\n', unit)
        self.assertIn('\nRestart=on-failure\nRestartSec=30\n', unit)
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {'LC_ALL': 'en_US.UTF-8'}):
            folder = Path(root) / 'data'
            for error, status, words in ((OSError(28, 'full'), 75, 'Do not delete'), (OSError(5, 'broken'), 75, 'free space'),
                                         (full, 75, 'free space'), (broken, 3, 'erase'), (ValueError(), 3, 'erase'),
                                         (PermissionError(), 3, 'cannot be used')):
                with self.subTest(repr(error)), mock.patch.object(app, 'Node', side_effect=error):
                    got, _, err = dropnet('run', '--folder', folder)
                    self.assertEqual(got, status)
                    self.assertIn(words, err)
                    self.assertNotIn('damaged' if status == 75 else 'free space', err)
            with mock.patch.object(Path, 'mkdir', side_effect=OSError(28, 'full')):
                status, _, err = dropnet('run', '--folder', folder)
            self.assertEqual(status, 75)
            self.assertIn('free space', err)

    def test_reading_commands_create_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'data'
            for words in (['status'], ['open'], ['code'], ['messages'], ['send', 'Bob', 'x'], ['export', 'x'], ['erase', '--yes']):
                self.assertEqual(dropnet(words[0], '--folder', folder, *words[1:])[0], 1)
            self.assertFalse(folder.exists())


@unittest.skipUnless(os.name == 'posix', 'the service exists only on Linux')
class ServiceTest(Case):
    def setUp(self):
        super().setUp()
        self.config, self.running = self.root / 'config', self.root / 'running'
        self.unit = self.config / 'systemd/user/dropnet.service'
        self.enterContext(mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.config),
                                                       'XDG_RUNTIME_DIR': str(self.running)}))
        self.enterContext(mock.patch.object(cli.sys, 'platform', 'linux'))
        self.enterContext(mock.patch.object(cli.shutil, 'which', return_value='/usr/bin/systemctl'))
        # Nothing here ever reaches the systemd of this computer.
        self.enterContext(mock.patch.object(cli.subprocess, 'run', self.systemd))
        self.commands, self.trials = [], []
        self.fails = lambda command: False

    def systemd(self, words, **options):
        command = re.sub('dropnet-trial-[0-9a-f]{8}', 'TRIAL', ' '.join(words))
        self.commands.append(command)
        if command == 'systemctl --user start TRIAL.service':
            self.assertFalse(self.unit.exists())
            app.Program(self.mine, BARE).close()  # nobody holds the folder during the trial
            self.trials.append((self.running / 'systemd/user' / words[-1]).read_text())
        return mock.Mock(returncode=int(self.fails(command)))

    TRIAL = ['systemctl --user daemon-reload', 'systemctl --user start TRIAL.service',
             'systemctl --user reset-failed TRIAL.service', 'systemctl --user daemon-reload']
    INSTALL = ['systemctl --user daemon-reload', 'systemctl --user enable --now dropnet.service', 'loginctl enable-linger']

    def test_install_and_remove(self):
        out = self.ok('service', 'install', '--always-on', '--no-page', '--port', '4000', '--peer', '[fe80::1]:4001',
                      typed=['y'])
        text = self.unit.read_text()
        for line in filter(None, text.splitlines()):
            self.assertIn(line, out)  # the user has seen all of it
        for command in self.INSTALL:
            self.assertIn(command, out)
        self.assertEqual(self.commands, self.TRIAL + self.INSTALL)
        start = next(line for line in text.splitlines() if line.startswith('ExecStart='))
        self.assertTrue(start.endswith(f'-m dropnet_node run --folder {self.mine} --always-on --no-page --port 4000 '
                                       '--peer "[fe80::1]:4001"'), start)
        self.commands.clear()
        self.ok('service', 'remove', '--yes')
        self.assertFalse(self.unit.exists())
        self.assertEqual(self.commands, ['systemctl --user disable --now dropnet.service', 'systemctl --user daemon-reload'])
        self.assertIn('not installed', self.no(1, 'service', 'remove', '--yes'))

    def test_nothing_is_touched_before_the_yes(self):
        def contents():
            return {path: path.read_bytes() for path in self.root.rglob('*') if path.is_file()}
        before = contents()
        with mock.patch.object(cli.app, 'Program', side_effect=AssertionError('data opened')):
            for folder in (self.root / 'new/one', self.mine):
                for answers in ({'typed': ['n']}, {'typed': ['']}, {}):
                    self.assertIn('Nothing was done', self.no(1, 'service', 'install', '--carrier' if folder != self.mine
                                                              else '--always-on', folder=folder, **answers))
        self.assertFalse((self.root / 'new').exists())
        self.assertEqual((contents(), self.commands), (before, []))

    def test_a_folder_that_cannot_be_used_leaves_no_service(self):
        other = self.root / 'photos'
        other.mkdir()
        (other / 'photo.jpg').touch()
        self.assertIn('something else', self.no(3, 'service', 'install', '--yes', folder=other))
        (self.mine / 'keys.bin').write_bytes(b'damaged')
        self.assertIn('damaged', self.no(3, 'service', 'install', '--yes'))
        self.assertFalse(self.unit.exists())
        self.assertEqual(self.commands, [])

    def test_the_trial_has_the_same_restrictions_and_leaves_nothing(self):
        self.ok('service', 'install', '--yes')
        (trial,), unit = self.trials, self.unit.read_text()

        def restrictions(text):
            return [line for line in text.splitlines() if re.match('(No|Restrict|Lock|Memory|System|Tasks|Limit|Private|'
                                                                   'Protect|Bind|Proc|Capab|UMask)', line)]
        self.assertEqual(restrictions(trial), restrictions(unit))
        self.assertGreater(len(restrictions(unit)), 25)
        self.assertRegex(trial, f'(?m)^ExecStart=.* -m dropnet_node status --folder {self.mine}$')
        for line in ('Type=oneshot', 'StandardOutput=null', 'StandardError=null'):
            self.assertIn(line + '\n', trial)
        self.assertNotIn('Restart=', trial)
        self.assertEqual([*(self.running / 'systemd/user').iterdir()], [])

    def test_a_system_without_namespaces(self):
        self.fails = lambda command: 'start TRIAL' in command and 'ProtectHome' in self.trials[-1]
        out = self.ok('service', 'install', '--yes')
        self.assertIn('was left out of the file; the other restrictions stay', out)
        self.assertEqual(self.commands, self.TRIAL * 2 + self.INSTALL)
        text = self.unit.read_text()
        for name in ('Private', 'Protect', 'Bind', 'ProcSubset', 'CapabilityBoundingSet'):
            self.assertNotIn(name, text)
        for name in ('NoNewPrivileges', 'SystemCallFilter', 'RestrictNamespaces', 'LockPersonality',
                     'MemoryDenyWriteExecute', 'RestrictRealtime', 'RestrictSUIDSGID', 'SystemCallArchitectures',
                     'RestrictAddressFamilies', 'TasksMax', 'LimitNOFILE'):
            self.assertIn(f'\n{name}=', text)
        self.assertTrue(text.endswith('[Install]\nWantedBy=default.target\n'))

    def test_a_program_that_does_not_start_is_not_installed(self):
        self.fails = lambda command: 'start TRIAL' in command
        self.assertIn('does not start as a service', self.no(1, 'service', 'install', '--yes'))
        self.assertEqual(self.commands, self.TRIAL * 2)
        self.commands.clear()
        self.fails = lambda command: 'daemon-reload' in command
        self.assertIn('does not answer', self.no(1, 'service', 'install', '--yes'))
        self.assertNotIn('systemctl --user start TRIAL.service', self.commands)
        self.assertFalse(self.unit.exists())
        self.assertEqual([*(self.running / 'systemd/user').iterdir()], [])

    def test_failure_of_systemd(self):
        self.fails = lambda command: 'enable --now' in command
        self.assertIn('systemctl --user enable --now', self.no(1, 'service', 'install', '--yes'))
        self.assertEqual(self.commands, self.TRIAL + self.INSTALL[:2])

    async def test_not_while_the_program_is_on(self):
        async with self.on():
            self.assertIn('already', await asyncio.to_thread(self.no, 1, 'service', 'install', '--yes'))
        self.assertEqual(self.commands, [])

    def test_other_systems(self):
        for change in (mock.patch.object(cli.sys, 'platform', 'darwin'),
                       mock.patch.object(cli.shutil, 'which', return_value=None)):
            with change:
                self.assertIn('only', self.no(1, 'service', 'install', '--yes'))
        self.assertFalse(self.unit.exists())

    def test_strange_folder_names(self):
        self.assertEqual(cli._quoted('/a b/50%/$HOME/"x"\\'), '"/a b/50%%/$$HOME/\\"x\\"\\\\"')
        self.assertEqual(cli._quoted('/a/50%'), '/a/50%%')
        self.assertEqual(cli._bound([Path('/a: b\\/50%'), Path('/c')]), '"/a\\: b\\\\/50%%" "/c"')
        for name in ('two\nExecStart=other', 'a\rb', 'a\tb', 'a\x7fb', 'a\x85b', 'a"b', 'a\udcffb'):
            with self.subTest(ascii(name)):
                self.assertIn('character', self.no(1, 'service', 'install', '--yes', folder=self.root / name))
        self.assertEqual(self.commands, [])
        self.assertEqual({path.name for path in self.root.iterdir()}, {'mine', 'friend'})


@unittest.skipUnless(cli.shutil.which('systemd-analyze'), 'needs systemd-analyze')
class UnitTest(unittest.TestCase):
    def test_systemd_accepts_it(self):
        cli.load_texts('en')
        folder = Path("/srv/50% of $HOME's: \\data/dropnet")
        args = cli.parser().parse_args(['service', 'install', '--always-on'])
        for text in (cli.unit_text(args, folder), cli.unit_text(args, folder, False), cli.trial_text(folder)):
            with tempfile.TemporaryDirectory() as root:
                unit = Path(root) / 'dropnet.service'
                unit.write_text(text)
                done = subprocess.run(['systemd-analyze', 'verify', '--user', '--man=no', unit], capture_output=True, text=True)
                self.assertEqual((done.returncode, done.stderr), (0, ''))

    @unittest.skipUnless(os.environ.get('DROPNET_TEST_SYSTEMD'), 'only when asked: it starts temporary units')
    def test_the_real_systemd_starts_the_trial(self):
        """The program must be installed where this Python finds it without PYTHONPATH."""
        with tempfile.TemporaryDirectory(dir=Path.home() / '.cache') as root:
            for name in ('plain', "50% of $HOME's: \\data"):
                folder = Path(root) / name
                self.assertFalse(cli.works_as_service(folder, True))  # nothing there yet
                cli.prepare(folder)
                app.Program(folder, BARE).close()
                for isolated in (True, False):
                    self.assertTrue(cli.works_as_service(folder, isolated), (name, isolated))


if __name__ == '__main__':
    unittest.main()
