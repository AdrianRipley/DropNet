# SPDX-License-Identifier: GPL-3.0-or-later
"""Licence files from the exact wheels and system libraries used at build time."""
from importlib.metadata import distributions
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig


def wheel_licenses():
    # Build tools can contribute runtime hooks, so include their notices too.
    for dist in sorted(distributions(), key=lambda item: item.name.lower()):
        if dist.name.lower() == 'pip':
            continue
        found = []
        for path in dist.files or ():
            if (any(part.endswith('.dist-info') for part in path.parts)
                    and path.name.upper().startswith(('LICENSE', 'COPYING', 'NOTICE'))):
                found.append((f'{dist.name}-{dist.version}/{path}', dist.locate_file(path)))
        if not found:
            raise RuntimeError(f'Missing licence text for {dist.name}')
        yield from found


def query(*arguments):
    return subprocess.run(arguments, text=True, capture_output=True).stdout.splitlines()


def rpm_licenses(path, packaging_dir):
    source = str(path.resolve())
    texts = query('rpm', '-q', '--licensefiles', '-f', source)
    if not texts:
        package, = query('rpm', '-q', '--qf', '%{NAME}\\n', '-f', source)
        if package == 'ncurses-libs':
            texts = query('rpm', '-q', '--licensefiles', 'ncurses-base')
        elif package == 'zlib-ng-compat':
            yield 'linux/zlib-ng/LICENSE.md', packaging_dir / 'zlib-ng-LICENSE.md'
            return
        else:
            raise RuntimeError(f'Missing licence text for {package}')
    for filename in texts:
        text = Path(filename)
        if text.is_file():
            yield f'linux/{text.parent.name}/{text.name}', text


def linux_licenses(binaries, packaging_dir):
    stdlib = Path(sysconfig.get_path('stdlib'))
    debian = Path('/var/lib/dpkg/status').is_file()
    rpm = shutil.which('rpm')
    packages = set()
    for _, source, _ in binaries:
        path = Path(source)
        if 'site-packages' in path.parts or path.name.startswith('libpython'):
            continue
        if path.is_relative_to(stdlib / 'lib-dynload'):
            continue
        if not path.is_absolute():  # PyInstaller includes symbolic links as relative targets.
            continue
        if debian:
            # Ubuntu's package database can use /lib while the filesystem uses /usr/lib.
            paths = {str(path), str(path.resolve())}
            paths |= {name.removeprefix('/usr') for name in paths if name.startswith('/usr/lib')}
            for name in sorted(paths):
                for match in query('dpkg-query', '-S', name):
                    packages.update(match.partition(': ')[0].split(', '))
        elif rpm:
            yield from rpm_licenses(path, packaging_dir)
        else:
            raise RuntimeError(f'Cannot find the licence for {path.name} without dpkg or RPM')
    for package in sorted(packages):
        name = package.partition(':')[0]
        if re.fullmatch(r'[a-z0-9+.-]+', name):
            copyright_file = Path('/usr/share/doc') / name / 'copyright'
            if not copyright_file.is_file():
                raise RuntimeError(f'Missing licence text for {package}')
            yield f'linux/{name}/copyright', copyright_file


def license_files(analysis, packaging_dir):
    base = Path(sys.base_prefix)
    python_license = next(
        (path for path in (base / 'LICENSE.txt', Path(sysconfig.get_path('stdlib')) / 'LICENSE.txt')
         if path.is_file()), None,
    )
    if python_license is None:
        raise RuntimeError('The Python installation must include its LICENSE.txt')

    files = dict(wheel_licenses())
    for name in ('OFL-RethinkSans.txt', 'OFL-SplineSansMono.txt'):
        files[name] = packaging_dir.parent / 'dropnet_node' / 'web' / 'static' / name
    files['Python/LICENSE.txt'] = python_license
    files['OpenSSL/LICENSE.txt'] = packaging_dir / 'OpenSSL-LICENSE.txt'
    files['libffi/LICENSE.txt'] = packaging_dir / 'libffi-LICENSE.txt'
    files['cryptography/Rust-NOTICES.txt'] = packaging_dir / 'cryptography-rust-NOTICES.txt'
    files['DropNet/THIRD_PARTY_NOTICES.md'] = packaging_dir.parents[1] / 'THIRD_PARTY_NOTICES.md'
    if sys.platform == 'linux':
        files.update(linux_licenses(analysis.binaries, packaging_dir))
    return [(f'licenses/{name}', str(path), 'DATA') for name, path in sorted(files.items())]
