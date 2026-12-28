# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for the interop runner. Run from the repository root."""
import contextlib
import io
import shlex
import sys
import unittest
from unittest.mock import patch

from protocol.interop import run


class RunnerTests(unittest.TestCase):
    def test_incorrect_safety_number(self):
        def faulty_identity(_):
            return {'code': 'dropnet:1:' + 'A' * 86, 'safety': 'incorrect'}
        with self.assertRaisesRegex(AssertionError, 'safety number'):
            run.contact_code(faulty_identity)

    def test_exit_after_valid_reply(self):
        command = shlex.join([sys.executable, '-c',
                              'import sys; input(); print("{}", flush=True); sys.stdin.read(); sys.exit(7)'])
        result = run.run(lambda node: node('settle'), {'stub': command}, ('stub',))
        self.assertIn('status 7', result[-1] or '')

    def check_arguments(self, *args):
        with patch.object(sys, 'argv', ['run.py', *args]), patch.object(run, 'run') as scenario, \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            scenario.return_value = (run.direct, ('stub', 'stub'), 0, None)
            with self.assertRaises(SystemExit) as error:
                run.main()
            self.assertEqual(error.exception.code, 2)
            scenario.assert_not_called()

    def test_distinct_implementations(self):
        self.check_arguments('stub=one', 'stub=two', '--only', 'direct')

    def test_all_requested_scenarios_exist(self):
        self.check_arguments('stub=one', '--only', 'direct,typo')

    def test_command_required(self):
        self.check_arguments('stub= ', '--only', 'direct')

    def test_positive_jobs(self):
        self.check_arguments('stub=one', '--jobs', '0')

    def test_bounded_error_tail(self):
        command = shlex.join([sys.executable, '-c',
                              'import sys; sys.stderr.buffer.write(b"ignore" + b"x"*8000 + b"\\xffend")'])
        result = run.run(lambda node: node('settle'), {'stub': command}, ('stub',))
        self.assertNotIn('ignore', result[-1])
        self.assertTrue(result[-1].endswith('end'))
        self.assertLess(len(result[-1]), 1600)
