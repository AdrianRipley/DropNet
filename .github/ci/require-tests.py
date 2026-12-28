# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a required unittest suite from its usual working directory."""
import os
import sys
import unittest

sys.path.insert(0, os.getcwd())
suite = unittest.defaultTestLoader.discover(*sys.argv[1:])
result = unittest.TextTestRunner(verbosity=2).run(suite)
if not result.testsRun or result.skipped or not result.wasSuccessful():
    sys.exit("Required suite failed, skipped tests or found no tests")
