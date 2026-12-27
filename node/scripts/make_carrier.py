# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a reproducible Linux carrier from verified PyPI source releases."""
import argparse
import hashlib
import io
import re
import tarfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

NODE = Path(__file__).resolve().parents[1]
MAIN = """# SPDX-License-Identifier: GPL-3.0-or-later
import sys
if sys.version_info < (3, 11):
    import os
    import re
    locale_name = next((os.environ[k] for k in ('LC_ALL', 'LC_MESSAGES', 'LANG') if os.environ.get(k)), '')
    language = re.split(r'[-_.@]', locale_name.lower(), 1)[0]
    messages = {'fr': 'DropNet nécessite Python 3.11 ou plus récent.',
                'es': 'DropNet necesita Python 3.11 o posterior.',
                'de': 'DropNet benötigt Python 3.11 oder neuer.',
                'pt': 'O DropNet precisa do Python 3.11 ou posterior.'}
    sys.exit(messages.get(language, "DropNet needs Python 3.11 or newer. Serve Python 3.11 o successivo."))
import dropnet_node
dropnet_node.CARRIER_FILE = __loader__.archive
from dropnet_node.cli import main
sys.exit(main(sys.argv[1:] or ['run', '--carrier']))
""".encode('utf-8')


def libraries(sources, download):
    groups = tomllib.loads((NODE / 'pyproject.toml').read_text('utf-8'))['project']['optional-dependencies']
    pins = {item.split(';')[0].replace('-', '_') for group in groups.values() for item in group}
    for line in Path(__file__).with_name('carrier.sha256').read_text('ascii').splitlines():
        digest, filename = line.split()
        root = filename.removesuffix('.tar.gz')
        name, version = root.split('-')
        if f'{name}=={version}' not in pins:
            raise ValueError(f'Check {filename} against pyproject.toml')
        if sources:
            data = (sources / filename).read_bytes()
        else:
            url = f'https://files.pythonhosted.org/packages/source/{name[0]}/{name}/{filename}'
            with urllib.request.urlopen(url, timeout=30) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'Wrong SHA-256 for {filename}')
        if download:
            download.mkdir(parents=True, exist_ok=True)
            (download / filename).write_bytes(data)
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            for entry in archive:
                if not entry.isfile():
                    continue
                path = entry.name.removeprefix(root + '/').removeprefix('src/')
                if path in ('LICENSE', 'LICENSE.txt', 'COPYING'):
                    yield f'licenses/{root}/{path}', archive.extractfile(entry).read()
                elif path == 'typing_extensions.py':
                    yield path, archive.extractfile(entry).read()
                elif path.startswith(name + '/') and path.endswith('.py') and not path.endswith('/test_ifaddr.py'):
                    # The common API imports all argument types, but only one platform backend is needed.
                    if (path.startswith('bleak/backends/') and path.count('/') > 2
                            and not path.startswith('bleak/backends/bluezdbus/')):
                        continue
                    yield path, archive.extractfile(entry).read()


def build(output, sources=None, download=None):
    files = dict(libraries(sources, download))
    files['__main__.py'] = MAIN
    files['LICENSE'] = (NODE / 'LICENSE').read_bytes()
    package = NODE / 'dropnet_node'
    for pattern in ('*.py', 'links/*.py', 'web/*.py', 'web/static/*', 'cli_strings.json', 'dropnet.service'):
        for path in package.glob(pattern):
            if path.is_file() and path.name != 'demo.py':
                files[path.relative_to(NODE).as_posix()] = path.read_bytes()
    version = re.search(rb"^VERSION = '([^']+)'", files['dropnet_node/app.py'], re.M)[1].decode('ascii')
    output.mkdir(parents=True, exist_ok=True)
    target = output / f'dropnet-carrier-{version}.pyz'
    with target.open('wb') as stream:
        stream.write(b'#!/usr/bin/env python3\n')
        with zipfile.ZipFile(stream, 'w') as archive:
            for name in sorted(files):
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, files[name])
    target.chmod(0o755)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--sources', type=Path, help='read source archives from this folder instead of PyPI')
    source.add_argument('--download', type=Path, help='save verified source archives for offline builds')
    parser.add_argument('--output', type=Path, default=NODE / 'dist')
    args = parser.parse_args()
    print(build(args.output, args.sources, args.download))
