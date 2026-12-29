# SPDX-License-Identifier: GPL-3.0-or-later
"""What the page needs from the program around the node. Everything runs on the node's asyncio loop."""
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..api import LinkKind, NodeApi


@dataclass(frozen=True)
class LinkStatus:
    """`state` is one of off, on, scan_only, incoming_only, no_roles, no_adapter, denied, unsupported, unavailable, failed."""
    kind: LinkKind
    state: str


class Host(Protocol):
    node: NodeApi
    """Read again on every request: `erase` may replace it."""
    folder: Path | None
    """The private folder of the data, where files in transit are kept; None only with an invented node."""
    version: str
    clock_waiting: bool
    welcome: bool
    running: bool
    """Whether the user wants this computer to take part, whatever the links can do right now."""
    notices: list[tuple[str, str]]
    """(component, licence) of what the program uses besides `cryptography` and `segno`."""

    def links(self) -> list[LinkStatus]:
        """Call `Page.changed()` when the answer or `running` changes."""
    async def set_running(self, on: bool) -> None: ...
    def report(self) -> str:
        """The test report of docs/ARCHITECTURE.md, section 8."""
    async def erase(self) -> None:
        """Deletes identity, contacts, messages and envelopes; `node` is the fresh node afterwards."""
    def quit(self) -> None:
        """Asks the program to stop; it then calls `Page.close()`."""
