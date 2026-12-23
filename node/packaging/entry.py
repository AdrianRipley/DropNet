# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point for the self-contained console program."""
import os
from pathlib import Path
import sys


def licenses():
    sys.stdout.reconfigure(errors='replace')
    folder = Path(__file__).resolve().with_name('licenses')
    for path in sorted(folder.rglob('*')):
        if path.is_file():
            print(f'\n--- {path.relative_to(folder).as_posix()} ---\n')
            print(path.read_text(encoding='utf-8', errors='replace'))


def check_bluetooth():
    from bleak import BleakScanner
    from bleak.backends import BleakBackend
    if sys.platform == 'linux':
        from dropnet_node.links.bluez import BlueZ  # noqa: F401
        expected = BleakBackend.BLUEZ_DBUS
    else:
        expected = BleakBackend.WIN_RT
    if BleakScanner().backend_id != expected:
        raise RuntimeError('Unexpected Bluetooth backend')
    print('Bluetooth backend loaded')


def run(words):
    from dropnet_node import cli

    original_service = cli.service

    def service(args):
        if args.action == 'install':
            print('To install DropNet as a service, install it with pipx. / '
                  'Per installare DropNet come servizio, installalo con pipx.')
            return 1
        return original_service(args)

    cli.service = service
    if words in (['--help'], ['-h']):
        try:
            return cli.main(words)
        except SystemExit as result:
            if result.code == 0:
                help_text = ('mostra le licenze incluse' if cli.language() == 'it'
                             else 'show the bundled licence texts')
                print(f'  licenses    {help_text}')
            return result.code
    if words or sys.stdout.isatty() or not cli.has_screen():
        return cli.main(words or ['run'])

    # A Linux file manager can launch without a terminal. Ask the normal run
    # command to open its browser ticket, and discard the printed terminal ticket.
    original_stdout = sys.stdout
    try:
        with open(os.devnull, 'w', encoding='utf-8') as quiet:
            quiet.isatty = lambda: True
            sys.stdout = quiet
            return cli.main(['run'])
    finally:
        sys.stdout = original_stdout


def main():
    if sys.platform == 'linux' and getattr(sys, 'frozen', False):
        # The browser must use the host libraries, not PyInstaller's copies.
        original = os.environ.get('LD_LIBRARY_PATH_ORIG')
        if original is None:
            os.environ.pop('LD_LIBRARY_PATH', None)
        else:
            os.environ['LD_LIBRARY_PATH'] = original
    words = sys.argv[1:]
    status = 1
    try:
        if words == ['licenses']:
            licenses()
            status = 0
        elif words == ['--check-bluetooth']:
            check_bluetooth()
            status = 0
        else:
            status = run(words)
        return status
    finally:
        if (sys.platform == 'win32' and not words and status not in (0, 130)
                and sys.stdin is not None and sys.stdin.isatty()):
            # Print an unexpected exception before asking the user to close.
            error = sys.exc_info()[1]
            if error is not None:
                print(f'DropNet: {type(error).__name__}', file=sys.stderr)
            try:
                input('Press Enter to close / Premi Invio per chiudere.')
            except (EOFError, KeyboardInterrupt):
                pass


if __name__ == '__main__':
    raise SystemExit(main())
