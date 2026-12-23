# SPDX-License-Identifier: GPL-3.0-or-later
"""`python -m dropnet_node` is the same as `dropnet`."""
from .cli import main

if __name__ == '__main__':
    raise SystemExit(main())
