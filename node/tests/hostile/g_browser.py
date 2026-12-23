# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the secret of the page ends up when the program opens a browser. No window is opened.

usage: g_browser.py [firefox]
"""
import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from dropnet_node import cli

WORK = Path(os.environ['DN_WORK'])
HERE = Path(__file__).parent
folder = WORK / 'browser' / 'data'
shutil.rmtree(WORK / 'browser', ignore_errors=True)
(WORK / 'standin.pid').unlink(missing_ok=True)
env = dict(os.environ, BROWSER=f'{HERE / "standin.sh"}{os.pathsep}true', DISPLAY=os.environ.get('DISPLAY') or ':none',
           LANG='en_US.UTF-8')
pid, master = pty.fork()
if pid == 0:
    os.execvpe(sys.executable, [sys.executable, '-m', 'dropnet_node', 'run', '--folder', str(folder), '--loopback',
                                '--no-bluetooth', '--no-network', '--carrier'], env)
shown = b''
deadline = time.time() + 15
while time.time() < deadline and not (WORK / 'standin.pid').exists():
    if select.select([master], [], [], .2)[0]:
        shown += os.read(master, 4096)
url = json.loads((folder / 'page.json').read_text())['url']
secret = url.split('#')[1]
print('terminal shows the address with the secret:', secret.encode() in shown)
browser = int((WORK / 'standin.pid').read_text())
line = Path(f'/proc/{browser}/cmdline').read_bytes().replace(b'\0', b' ').decode()
print('mode of /proc/PID/cmdline of the browser:', oct(os.stat(f'/proc/{browser}/cmdline').st_mode & 0o777),
      '| hidepid:', 'hidepid' in Path('/proc/mounts').read_text())
seen = re.search(r'http://127\.0\.0\.1:\d+/#\S+', line)
print('command line of the browser holds the secret:', bool(seen and seen[0] == url))
listed = subprocess.run(['ps', '-eo', 'args'], capture_output=True, text=True).stdout
print('`ps -eo args` shows it:', secret in listed)
state = cli.On(seen[0]).state()
print('with what `ps` shows, a second program reads the state of the node:', sorted(state)[:4], '...')
time.sleep(14)  # the stand-in has ended, as a browser that hands the address to a running one
print('same secret still accepted after the browser process ended:', bool(cli.On(seen[0]).state()))

if 'firefox' in sys.argv:
    profile = WORK / 'browser' / 'profile'
    profile.mkdir()
    quiet = {'app.update.enabled': False, 'datareporting.healthreport.uploadEnabled': False,
             'datareporting.policy.dataSubmissionEnabled': False, 'toolkit.telemetry.enabled': False,
             'toolkit.telemetry.unified': False, 'network.captive-portal-service.enabled': False,
             'network.connectivity-service.enabled': False, 'browser.safebrowsing.malware.enabled': False,
             'browser.safebrowsing.phishing.enabled': False, 'extensions.update.enabled': False,
             'browser.shell.checkDefaultBrowser': False, 'browser.aboutwelcome.enabled': False,
             'services.settings.server': 'http://127.0.0.1:9/', 'network.dns.disablePrefetch': True,
             'network.prefetch-next': False, 'browser.startup.homepage_override.mstone': 'ignore',
             'datareporting.policy.dataSubmissionPolicyBypassNotification': True, 'app.normandy.enabled': False,
             'extensions.getAddons.cache.enabled': False, 'browser.newtabpage.activity-stream.feeds.telemetry': False}
    (profile / 'user.js').write_text(''.join(f'user_pref({json.dumps(n)}, {json.dumps(v)});\n' for n, v in quiet.items()))
    clean = {k: v for k, v in os.environ.items() if k != 'BROWSER'}
    clean['MOZ_HEADLESS'] = '1'
    shot = WORK / 'browser' / 'page.png'
    fox = subprocess.Popen(['firefox', '--headless', '--no-remote', '--profile', str(profile), '--window-size', '1000,700',
                            '--screenshot', str(shot), url], env=clean, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        fox.wait(40)
    except subprocess.TimeoutExpired:
        fox.terminate()
        fox.wait(10)
    print('firefox without a window: exit', fox.returncode, 'screenshot', shot.exists() and shot.stat().st_size)
    fox = subprocess.Popen(['firefox', '--headless', '--no-remote', '--profile', str(profile), url], env=clean,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(15)
    fox.terminate()
    try:
        fox.wait(15)
    except subprocess.TimeoutExpired:
        fox.kill()
    where = [str(p.relative_to(profile)) for p in profile.rglob('*') if p.is_file() and secret.encode() in p.read_bytes()]
    base = [str(p.relative_to(profile)) for p in profile.rglob('*') if p.is_file() and b'/s/' in p.read_bytes()
            and re.search(rb'127\.0\.0\.1:\d+/s/[\w-]{20}', p.read_bytes())]
    print('files of the browser profile that hold the secret after closing it:', where or 'none')
    print('files that hold the session path:', base or 'none')

os.kill(pid, signal.SIGTERM)
os.waitpid(pid, 0)
print('page.json removed at exit:', not (folder / 'page.json').exists())
