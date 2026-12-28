# SPDX-License-Identifier: GPL-3.0-or-later
"""The page over an invented node, to look at it: `python3 -m dropnet_node.web.demo` in a source checkout."""
import argparse
import asyncio
import sys
import webbrowser
from pathlib import Path

from . import serve

sys.path.append(str(Path(__file__).resolve().parents[2] / 'tests'))


async def run(args):
    from fake_node import FakeHost, FakeNode
    host = FakeHost(FakeNode(identity=not args.carrier, sample=not args.empty, lang=args.lang))
    host.welcome, host.running = True, False
    page = await serve(host, args.port)
    print(f'Demo with invented data, this address works once: {page.ticket(600)}', flush=True)
    if args.open:
        webbrowser.open(page.ticket(60))
    try:
        await host.stop.wait()
    finally:
        await page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--lang', choices=('en', 'it'), default='en', help='language of the sample messages')
    parser.add_argument('--carrier', action='store_true', help='a node without identity')
    parser.add_argument('--empty', action='store_true', help='no contacts and no messages')
    parser.add_argument('--open', action='store_true', help='open the browser')
    try:
        asyncio.run(run(parser.parse_args()))
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
