#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runner for property-based tests with seed control and CI integration."""

import argparse
import os
import sys
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(
        description='Run DropNet property-based tests with seed control'
    )
    parser.add_argument(
        '--seed', type=int, default=None,
        help='Random seed for hypothesis (default: random)'
    )
    parser.add_argument(
        '--max-examples', type=int, default=None,
        help='Maximum examples per test (default: hypothesis default, use lower for CI)'
    )
    parser.add_argument(
        '--test-pattern', default='test_property_based.py',
        help='Test file pattern (default: test_property_based.py)'
    )
    parser.add_argument(
        '--verbose', '-v', action='store_true',
        help='Verbose output'
    )
    parser.add_argument(
        '--ci', action='store_true',
        help='CI mode: reduced examples, fail fast, machine-readable output'
    )
    parser.add_argument(
        '--tests', nargs='+', default=None,
        help='Specific test classes or methods to run'
    )

    args = parser.parse_args()

    # Set environment variables for hypothesis
    if args.seed is not None:
        os.environ['HYPOTHESIS_SEED'] = str(args.seed)
        print(f"Using seed: {args.seed}")

    if args.max_examples is not None:
        os.environ['HYPOTHESIS_MAX_EXAMPLES'] = str(args.max_examples)
        print(f"Max examples per test: {args.max_examples}")

    if args.ci:
        # CI-friendly settings
        os.environ['HYPOTHESIS_VERBOSITY'] = 'quiet'
        os.environ['HYPOTHESIS_DATABASE'] = ':memory:'
        if args.max_examples is None:
            os.environ['HYPOTHESIS_MAX_EXAMPLES'] = '100'
        print("CI mode enabled")

    # Build pytest command
    test_dir = Path(__file__).parent.parent / 'tests'
    test_file = test_dir / args.test_pattern

    if not test_file.exists():
        print(f"Test file not found: {test_file}")
        return 1

    cmd = [sys.executable, '-m', 'pytest', str(test_file)]

    if args.verbose or not args.ci:
        cmd.append('-v')

    if args.ci:
        cmd.extend(['-x', '--tb=short'])  # Fail fast, short tracebacks

    if args.tests:
        for test in args.tests:
            cmd.extend(['-k', test])

    # Add hypothesis settings
    cmd.extend(['-o', 'addopts='])

    print(f"Running: {' '.join(cmd)}")
    print("-" * 60)

    # Run tests
    result = subprocess.run(cmd, cwd=test_dir.parent)
    return result.returncode


if __name__ == '__main__':
    sys.exit(main())