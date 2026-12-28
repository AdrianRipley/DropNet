# SPDX-License-Identifier: GPL-3.0-or-later
from importlib.metadata import version
from pathlib import Path
import platform
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

packaging_dir = Path(SPECPATH)
sys.path.insert(0, str(packaging_dir))
from bundle_licenses import license_files

targets = {
    ('win32', 'amd64'): 'windows-x64',
    ('linux', 'x86_64'): 'linux-x86_64',
    ('linux', 'aarch64'): 'linux-arm64',
}
target = targets[(sys.platform, platform.machine().lower())]
name = f'dropnet-{version("dropnet")}-{target}'
hidden = collect_submodules('zeroconf', on_error='raise')
if sys.platform == 'win32':
    hidden += collect_submodules('winrt', on_error='raise')

analysis = Analysis(
    [str(packaging_dir / 'entry.py')],
    datas=collect_data_files('dropnet_node'),
    hiddenimports=hidden,
    excludes=['tkinter'],
)
analysis.datas += license_files(analysis, packaging_dir)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, analysis.binaries, analysis.datas,
    name=name, console=True, upx=False,
    icon=str(packaging_dir / 'dropnet.ico') if sys.platform == 'win32' else None,
)
