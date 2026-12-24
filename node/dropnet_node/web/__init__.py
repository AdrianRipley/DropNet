# SPDX-License-Identifier: GPL-3.0-or-later
"""The page of a computer node, served to a browser on the same computer only."""
from .host import Host, LinkStatus
from .server import Page, serve

__all__ = ['Host', 'LinkStatus', 'Page', 'serve']
