# SPDX-License-Identifier: GPL-3.0-or-later
"""The program around the real node. The Bluetooth of this computer is never used."""
import asyncio
import json
import logging
import os
import sys
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from unittest import mock

from dropnet_node import app
from dropnet_node.api import Change, LinkKind, SendResult
from dropnet_node.web import views

NOT_THERE = {name: None for name in ('zeroconf', 'zeroconf.asyncio', 'bleak', 'dbus_fast', 'dbus_fast.aio')}


class Link:
    """A link without radio or network."""

    def __init__(self, node, on_event=None, **options):
        self.node, self.say, self.options = node, on_event, options
        self.state, self.offers = 'off', 0

    async def start(self):
        await asyncio.sleep(0)
        self.state = 'on'

    async def stop(self):
        await asyncio.sleep(0)
        if self.state == 'on':
            self.node.counters()  # the node must still be open
        self.state = 'off'

    def offer_changed(self):
        self.offers += 1


async def until(condition, seconds=10):
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(.01)


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name in ('BluetoothLink', 'NetworkLink'):
            patch = mock.patch.object(app, name, Link)
            patch.start()
            self.addCleanup(patch.stop)

    async def running(self, program):
        """Runs it until the end of the test, or until quit()."""
        ready = asyncio.Event()
        task = asyncio.create_task(program.run(lambda program: ready.set()))

        async def stop():
            program.quit()
            with suppress(Exception):
                await asyncio.wait_for(task, 10)
        self.addAsyncCleanup(stop)
        waiting = asyncio.create_task(ready.wait())
        await asyncio.wait([waiting, task], return_when=asyncio.FIRST_COMPLETED, timeout=20)
        waiting.cancel()
        if task.done():
            task.result()
        return task

    def program(self, **options):
        return app.Program(self.folder, app.Options(**options))

    def kept(self, name):
        return app.read_private(self.folder, name)


class LifeTest(Case):
    async def test_no_links_before_choice_and_both_choices_survive(self):
        for raw in ('', '{', '{"running":true}', '{"running":1,"chosen":true}',
                    '{"running":true,"chosen":"yes"}', '{"running":"true"}',
                    '{"running":false,"running":true,"chosen":true}'):
            (self.folder / app.SETTINGS).write_text(raw)
            program = self.program()
            self.assertTrue(views.state(program)['welcome'])
            with mock.patch.object(Link, 'start') as start:
                task = await self.running(program)
                await asyncio.sleep(.02)
                self.assertFalse(program.running)
                start.assert_not_called()
            program.quit()
            await task
        program = self.program()
        self.assertTrue(program.welcome)
        await program.set_running(True)
        program.close()
        again = self.program()
        self.assertTrue(again.running)
        self.assertFalse(again.welcome)
        await again.set_running(False)
        again.close()
        paused = self.program(start=True)
        self.assertFalse(paused.running or paused.welcome)
        paused.close()

    async def test_close_failure_releases_the_folder(self):
        program = self.program()
        page = mock.Mock(port=1, secret='secret', close=mock.AsyncMock(side_effect=OSError))
        with mock.patch.object(app, 'serve', return_value=page), self.assertRaises(OSError):
            await program.run(lambda p: p.quit())
        self.addCleanup(program.close)
        self.assertFalse((self.folder / app.PAGE).exists())
        self.program().close()

    async def test_setup_failure_releases_the_folder(self):
        with mock.patch.object(app, 'NetworkLink', side_effect=ValueError), self.assertRaises(ValueError):
            self.program()
        self.program().close()

    async def test_run_restores_the_event_loop_handler(self):
        loop = asyncio.get_running_loop()
        previous = loop.get_exception_handler()
        program = self.program()
        self.assertTrue(await program.run(lambda p: p.quit()))
        self.assertIs(previous, loop.get_exception_handler())

    async def test_order_and_files(self):
        program = self.program(start=True)
        task = await self.running(program)
        await until(lambda: all(link.state == 'on' for link in program.links()))
        self.assertEqual(self.kept('page.json'), {'port': program.page.port, 'secret': program.page.secret})
        if os.name == 'posix':
            for name in ('page.json', 'program.json'):
                self.assertEqual((self.folder / name).stat().st_mode & 0o777, 0o600)
        with self.assertRaises(app.FolderInUse):
            self.program()
        program.quit()
        self.assertTrue(await task)
        self.assertEqual({link.state for link in program.links()}, {'off'})
        self.assertFalse((self.folder / 'page.json').exists())
        self.program().close()  # the folder is free

    async def test_the_choice_of_the_user_survives(self):
        program = self.program(start=True)
        task = await self.running(program)
        await program.set_running(False)
        self.assertEqual({link['state'] for link in views.state(program)['links']}, {'off'})
        self.assertFalse(views.state(program)['running'])
        program.quit()
        await task
        again = self.program()
        await self.running(again)
        await asyncio.sleep(.05)
        self.assertFalse(again.running)
        self.assertEqual({link.state for link in again.links()}, {'off'})
        await again.set_running(True)
        self.assertEqual({link['state'] for link in views.state(again)['links']}, {'on'})

    async def test_quit_while_a_link_is_starting(self):
        async def forever(link):
            await asyncio.Event().wait()
        with mock.patch.object(Link, 'start', forever):
            program = self.program(start=True)
            task = await self.running(program)
            program.quit()
            async with asyncio.timeout(5):
                self.assertTrue(await task)

    async def test_a_link_that_fails_does_not_stop_the_rest(self):
        failing = mock.AsyncMock(side_effect=OSError('10.1.2.3'))
        program = self.program(start=True)
        program._links[LinkKind.BLUETOOTH].start = program._links[LinkKind.BLUETOOTH].stop = failing
        task = await self.running(program)
        await until(lambda: 'bluetooth start failed: OSError' in program.report())
        self.assertEqual(program._links[LinkKind.NETWORK].state, 'on')
        self.assertNotIn('10.1.2.3', program.report())
        program.quit()
        self.assertTrue(await task)
        self.program().close()

    async def test_full_disk(self):
        def full(*_):
            raise OSError(28, 'full')
        program = self.program(start=True)
        with mock.patch.object(app, 'write_private', full):
            await self.running(program)
            await until(lambda: all(link.state == 'on' for link in program.links()))
            with self.assertRaises(OSError):  # the page says that something did not work
                await program.set_running(False)
            self.assertEqual({link.state for link in program.links()}, {'off'})

    async def test_files_are_written_later_each_by_itself(self):
        failing, tried = {'page.json', 'program.json'}, []

        def write(folder, name, value):
            tried.append(name)
            if name in failing:
                raise OSError(28, 'full')
            real(folder, name, value)
        real = app.write_private
        with mock.patch.object(app, 'write_private', write), mock.patch.object(app, 'RETRY_SECONDS', .02):
            program = self.program(carrier=True)
            task = await self.running(program)
            await until(lambda: min(tried.count(name) for name in failing) > 3)
            self.assertEqual((self.kept('page.json'), self.kept('program.json')), ({}, {}))
            failing.discard('page.json')
            await until(lambda: self.kept('page.json'))
            self.assertEqual(self.kept('program.json'), {})
            failing.add('page.json')
            failing.discard('program.json')
            await until(lambda: self.kept('program.json'))
            self.assertIs(self.kept('program.json')['carrier'], True)
            await asyncio.sleep(.05)
            tried.clear()
            await asyncio.sleep(.1)
            self.assertEqual(tried, [])  # nothing left to write
            self.assertRegex(program.report(), r'app page.json not written: OSError')
            failing.add('program.json')
            with self.assertRaises(OSError):
                await program.set_running(False)
            failing.clear()
            await until(lambda: self.kept('program.json')['running'] is False)
            program.quit()
            self.assertTrue(await task)
        self.assertFalse((self.folder / 'page.json').exists())

    async def test_the_last_choice_is_written_at_the_end(self):
        program = self.program(start=True)
        task = await self.running(program)
        with mock.patch.object(app, 'write_private', side_effect=OSError(28, 'full')), self.assertRaises(OSError):
            await program.set_running(False)
        program.quit()
        await task
        self.assertIs(self.kept('program.json')['running'], False)

    def test_what_kind_of_node_it_is_from_the_first_moment(self):
        self.program(carrier=True, always_on=True, start=True).close()  # it never ran
        self.assertEqual(self.kept('program.json'), {'running': True, 'chosen': True, 'carrier': True, 'always_on': True})

    def test_the_address_left_by_a_killed_program(self):
        self.program().close()
        app.write_private(self.folder, 'page.json', {'port': 1, 'secret': 'old'})
        self.program().close()
        self.assertFalse((self.folder / 'page.json').exists())

    async def test_nothing_starts_after_quit(self):
        program = self.program(start=True)
        task = await self.running(program)
        await until(lambda: all(link.state == 'on' for link in program.links()))
        program.quit()
        await program.set_running(True)
        self.assertEqual({link.state for link in program.links()}, {'off'})
        await task

    async def test_address_privacy_warning_on_start_and_resume(self):
        program = self.program(start=True)
        warnings = []
        program.on_warning = warnings.append
        await self.running(program)
        await until(lambda: all(link.state == 'on' for link in program.links()))
        privacy = program._links[LinkKind.BLUETOOTH].options['on_privacy']
        privacy(False)
        privacy(False)
        self.assertEqual(warnings, ['banner.privacyOff'])
        self.assertEqual(views.state(program)['privacyWarning'], warnings[0])
        privacy(True)
        self.assertIsNone(program.privacy_warning)
        privacy(None)
        self.assertEqual(warnings[-1], 'banner.privacyUnknown')
        await program.set_running(False)
        self.assertIsNone(program.privacy_warning)

    async def test_only_the_computer_that_is_always_on_switches_the_radio_on(self):
        for always_on in (False, True):
            program = self.program(always_on=always_on, port=4000, peers=(('10.0.0.1', 5000),), loopback=True)
            self.assertIs(program._links[LinkKind.BLUETOOTH].options['power_on'], always_on)
            self.assertEqual(program._links[LinkKind.NETWORK].options,
                             {'port': 4000, 'peers': (('10.0.0.1', 5000),), 'loopback': True})
            capacity = program.node.overview().capacity
            program.close()
        self.assertGreaterEqual(capacity, 8192)

    async def test_parts_left_out(self):
        program = self.program(page=False, bluetooth=False, network=False, carrier=True)
        await self.running(program)
        self.assertEqual((program.links(), program.page), ([], None))
        self.assertEqual(self.kept('page.json'), {'port': None})
        self.assertIsNone(program.node.me)


class UpkeepTest(Case):
    @unittest.skipUnless(sys.platform == 'linux', 'Linux carrier')
    async def test_carrier_waits_for_the_clock_and_recovers_without_forgetting_pause(self):
        good = app.CLOCK_FLOOR + 3 * 86_400_000
        wall = [0]
        with mock.patch('dropnet_node.node.time.time_ns', lambda: wall[0] * 1_000_000), \
                mock.patch.object(app, 'CLOCK_RECHECK', .02):
            program = self.program(carrier=True, start=True)
            task = await self.running(program)
            self.assertTrue(views.state(program)['clockWaiting'])
            self.assertIn('clock_waiting=1', program.report())
            self.assertEqual({'off'}, {link.state for link in program.links()})
            wall[0] = good
            await until(lambda: all(link.state == 'on' for link in program.links()))
            self.assertFalse(views.state(program)['clockWaiting'])
            wall[0] -= 2 * 86_400_000
            await until(lambda: all(link.state == 'off' for link in program.links()))
            self.assertTrue(views.state(program)['clockWaiting'])
            program.quit()
            await task
            again = self.program(carrier=True, start=True)
            await self.running(again)
            self.assertTrue(again.clock_waiting)
            await again.set_running(False)
            wall[0] = good
            await until(lambda: not again.clock_waiting)
            self.assertFalse(again.running)
            self.assertEqual({'off'}, {link.state for link in again.links()})

    async def test_when_it_is_due_and_when_something_changes(self):
        program = self.program()
        calls = []
        real = program.node.maintain

        def maintain():
            calls.append(asyncio.get_running_loop().time())
            due = real()
            return due if len(calls) > 1 else due - 3_600_000 * 2
        program.node.maintain = maintain
        real_sleep = asyncio.sleep
        with mock.patch.object(app.asyncio, 'sleep', lambda seconds: real_sleep(min(seconds, .05))):
            await self.running(program)
            await until(lambda: len(calls) == 2)
            await real_sleep(.2)
            self.assertEqual(len(calls), 2)
            program.node.on_change(Change.OFFER)
            await until(lambda: len(calls) == 3)
        self.assertEqual({link.offers for link in program._links.values()}, {1})

    async def test_a_clock_that_goes_back(self):
        program = self.program()
        calls, now = [], [2_000_000_000]
        program.node.maintain = lambda: calls.append(1) or now[0] * 1000 + 3_600_000
        real = asyncio.timeout
        with (mock.patch.object(app, 'time', mock.Mock(wraps=app.time, time=lambda: now[0])),
              mock.patch.object(app.asyncio, 'timeout', lambda seconds: real(min(seconds, .05)))):
            await self.running(program)
            await asyncio.sleep(.3)
            self.assertEqual(len(calls), 1)
            now[0] -= 86_400
            await asyncio.sleep(.3)
            self.assertEqual(len(calls), 2)

    async def test_a_failure_is_not_the_end_and_says_only_its_kind(self):
        program = self.program()
        program.node.maintain = mock.Mock(side_effect=OSError('/secret/place'))
        await self.running(program)
        await until(lambda: 'upkeep failed: OSError' in program.report())
        self.assertNotIn('secret', program.report())
        await asyncio.sleep(.1)
        self.assertEqual(program.node.maintain.call_count, 1)


class EraseTest(Case):
    async def test_running_erase_keeps_the_folder_until_reopen(self):
        program = self.program()
        self.addCleanup(program.close)
        reopen = program._open

        def watch():
            with self.assertRaises(app.FolderInUse):
                app.Node.erase(self.folder)
            return reopen()

        with mock.patch.object(program, '_open', watch):
            await program.erase()

    async def test_offline_erase_holds_the_lock_through_settings_removal(self):
        self.program().close()
        for name in (app.PAGE, app.PAGE + '.tmp', app.SETTINGS + '.tmp'):
            (self.folder / name).touch()
        real = Path.unlink
        checked = []

        def watch(path, *args, **kwargs):
            if path.name in (app.PAGE, app.SETTINGS):
                with self.assertRaises(app.FolderInUse):
                    app.Node.erase(self.folder)
                checked.append(path.name)
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, 'unlink', watch):
            app.erase(self.folder)
        self.assertCountEqual([app.PAGE, app.SETTINGS], checked)
        self.assertEqual({'node.lock'}, {path.name for path in self.folder.iterdir()})

    async def test_from_the_page(self):
        program = self.program(start=True)
        await self.running(program)
        await until(lambda: all(link.state == 'on' for link in program.links()))
        before, links = program.node.me, program._links
        await program.erase()
        self.assertNotEqual(program.node.me, before)
        self.assertEqual({link.state for link in links.values()}, {'off'})
        self.assertEqual({link['state'] for link in views.state(program)['links']}, {'on'})
        for link in program._links.values():
            self.assertIs(link.node, program.node)
        with self.assertRaises(app.FolderInUse):
            app.erase(self.folder)

    async def test_without_a_new_node_the_program_ends(self):
        program = self.program()
        task = await self.running(program)
        with mock.patch.object(program, '_open', side_effect=OSError):
            with self.assertRaises(OSError):
                await program.erase()
            self.assertFalse(await asyncio.wait_for(task, 5))

    async def test_of_a_folder_nobody_uses(self):
        self.program().close()
        app.write_private(self.folder, 'program.json', {'running': False})
        app.erase(self.folder)
        self.assertLessEqual({path.name for path in self.folder.iterdir()}, {'node.lock'})


class ReportTest(Case):
    def test_only_system_major_and_relative_outage_while_participating(self):
        program = self.program(start=True)
        self.addCleanup(program.close)
        began = program._since
        program._measure_outage(began)
        with mock.patch.object(app.platform, 'system', return_value='Linux'), \
                mock.patch.object(app.platform, 'release', return_value='6.99.private'), \
                mock.patch.object(app.platform, 'machine', return_value='private'), \
                mock.patch.object(app.time, 'monotonic', return_value=began + 5):
            report = program.report()
        self.assertIn('system: Linux 6\n', report)
        self.assertNotIn('private', report)
        self.assertNotIn('python', report)
        self.assertIn('elapsed=5.0 s outage=5.0 s', report)
        self.assertIn('encounters_last_hour=0 carried=0 waiting_or_travelling=0 capacity=', report)
        self.assertIn(' bytes=0', report)
        program._links[LinkKind.BLUETOOTH].state = 'incoming_only'
        self.assertAlmostEqual(6, program._measure_outage(began + 6))
        program.running = False
        program._links[LinkKind.BLUETOOTH].state = 'off'
        self.assertAlmostEqual(6, program._measure_outage(began + 20))
        with mock.patch.object(app.platform, 'system', return_value='Darwin'), \
                mock.patch.object(app.platform, 'mac_ver', return_value=('14.2.1', (), 'private')):
            self.assertEqual('macOS 14', app._system())
        with mock.patch.object(app.platform, 'system', return_value='unknown-private'):
            self.assertEqual('unknown', app._system())

    async def test_nothing_personal(self):
        with tempfile.TemporaryDirectory() as other:
            friend = app.Program(Path(other), app.Options())
            code = friend.node.me.code()
            friend.close()
        program = self.program(start=True)
        result, contact = program.node.add_contact('Zebedee', code, True)
        self.assertIs(program.node.send(contact.id, 'xylophone at noon', 3), SendResult.SAVED)
        await self.running(program)
        report = program.report()
        self.assertNotIn('\ndevice:', report)
        for secret in ('Zebedee', 'xylophone', code, program.node.me.code(), str(self.folder), Path.home().name,
                       program.page.secret, app.platform.node() or 'no name'):
            self.assertNotIn(secret, report)
        for line in ('DropNet ' + app.VERSION, 'node: user on', 'links: bluetooth=', 'counters: ', 'events:'):
            self.assertIn(line, report)

    async def test_events_have_a_limit(self):
        program = self.program()
        self.addCleanup(program.close)
        for n in range(1000):
            program._event(f'line {n}.')
        self.assertIn('line 999.', program.report())
        self.assertNotIn('line 700.', program.report())

    async def test_equal_events_share_a_line(self):
        program = self.program()
        self.addCleanup(program.close)
        program._event('+0.5 s net a1 connected')
        for n in range(1000):
            program._event(f'+{n + 1}.0 s net a1 refused after {n % 7}.2 s')
        program._event('+2000.0 s net a1 connected')
        program._event('+2001.0 s net a1 sent=5')
        program._event('+2002.0 s net a1 sent=6')
        self.assertEqual(program.report().partition('events:\n')[2].splitlines(), [
            '+0.5 s net a1 connected', '+1.0 s net a1 refused after 0.2 s [x1000, last +1000.0 s]',
            '+2000.0 s net a1 connected', '+2001.0 s net a1 sent=5', '+2002.0 s net a1 sent=6'])

    async def test_failed_meetings_with_different_counts_share_a_line(self):
        program = self.program()
        self.addCleanup(program.close)
        program._event('earlier')
        for n in range(500):
            program._event(f'+{n}.0 s net responder sent={n} received={n} bytes={n * 100} 0.1 s failed')
        self.assertIn('earlier', program.report())
        self.assertIn('[x500, last +499.0 s]', program.report())

    async def test_unexpected_errors_say_only_their_kind(self):
        await self.running(self.program())
        with self.assertLogs('dropnet', logging.ERROR) as logs:
            asyncio.get_running_loop().call_soon(mock.Mock(side_effect=ValueError('192.168.7.7'), __name__='x'))
            await asyncio.sleep(.05)
        self.assertEqual(logs.output, ['ERROR:dropnet:unexpected: ValueError'])


class WithoutLibrariesTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_rest_works_and_the_state_says_it(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(sys.modules, NOT_THERE):
            # Discovery may have loaded the Bluetooth backend before its libraries were hidden.
            sys.modules.pop('dropnet_node.links.bluez', None)
            program = app.Program(Path(folder), app.Options(loopback=True, start=True))
            task = asyncio.create_task(program.run())
            try:
                await until(lambda: program.page and all(link.state != 'off' for link in program.links()))
                self.assertEqual({s['kind']: s['state'] for s in views.state(program)['links']},
                                 {'bluetooth': 'unsupported', 'network': 'unsupported'})
            finally:
                program.quit()
                await task

    def test_licences_of_what_is_installed(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(app.importlib.util, 'find_spec', lambda name: name == 'zeroconf' or None):
                program = app.Program(Path(folder))
            program.close()
            self.assertEqual(program.notices, [('zeroconf', 'LGPL-2.1-or-later')])


class PrivateFileTest(unittest.TestCase):
    def test_failed_replace_leaves_no_temporary_secret(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            app.write_private(folder, 'x', {'value': 1})
            with mock.patch.object(app.os, 'replace', side_effect=OSError), self.assertRaises(OSError):
                app.write_private(folder, 'x', {'secret': 'private'})
            self.assertFalse((folder / 'x.tmp').exists())
            self.assertEqual({'value': 1}, app.read_private(folder, 'x'))

    def test_leftover_temporary_file_is_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'x.tmp').touch()
            app.write_private(folder, 'x', {'value': 1})
            self.assertEqual(app.read_private(folder, 'x'), {'value': 1})
            self.assertFalse((folder / 'x.tmp').exists())

    def test_damaged_or_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertEqual(app.read_private(folder, 'x'), {})
            for bad in (b'', b'[1]', b'{"a":', b'\xff\xfe', b'[' * 5000, b' ' * 65536 + b'{"x":1}'):
                (folder / 'x').write_bytes(bad)
                self.assertEqual(app.read_private(folder, 'x'), {})
            app.write_private(folder, 'x', {'a': 1})
            self.assertEqual(json.loads((folder / 'x').read_text()), {'a': 1})


if __name__ == '__main__':
    unittest.main()
