# SPDX-License-Identifier: GPL-3.0-or-later
"""The node as its interfaces and links see it; NodeApi.kt and NodeAPI.swift have the same shape.

One thread: the asyncio loop. Calls are short and synchronous. Times are Unix milliseconds. Lists are
snapshots, never live views.
"""
import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import BinaryIO, Callable, Iterator, Protocol

from .envelope import PublicIdentity


class ContactState(Enum):
    PENDING, VERIFIED, KEY_CHANGED = 'pending', 'verified', 'key_changed'


@dataclass(frozen=True)
class Contact:
    """`pending_key` is the new, not yet verified key of a KEY_CHANGED contact."""
    id: int
    name: str
    key: PublicIdentity
    state: ContactState
    pending_key: PublicIdentity | None = None

    @property
    def shown_key(self) -> PublicIdentity:
        """The key whose safety number the user has to compare."""
        return self.pending_key or self.key


# Characters that nobody sees or that turn the direction of the text. Joiners stay: some scripts need them.
UNSEEN = re.compile('[\u00ad\u061c\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff]')


def clean_name(name: str) -> str | None:
    """The name as it is kept, or None if it cannot be one."""
    name = UNSEEN.sub('', name).strip()
    if not 1 <= len(name) <= 40 or any(unicodedata.category(c) in ('Cc', 'Cs', 'Zl', 'Zp') for c in name):
        return None
    return name if not same_name(name, '') else None


def same_name(a: str, b: str) -> bool:
    """Whether people would take two names for the same one: case, compatibility forms and unseen characters do not count."""
    def folded(name):
        seen = ''.join(c for c in name if unicodedata.category(c) != 'Cf').strip()
        return unicodedata.normalize('NFKC', unicodedata.normalize('NFKC', seen).casefold())
    return folded(a) == folded(b)


class AddResult(Enum):
    """NAME_TAKEN: only for a new name given to a contact, when another contact has it."""
    ADDED, UNCHANGED, REPLACED, KEY_CHANGED = 'added', 'unchanged', 'replaced', 'key_changed'
    DUPLICATE_KEY, SELF, INVALID_CODE, INVALID_NAME = 'duplicate_key', 'self', 'invalid_code', 'invalid_name'
    NAME_TAKEN = 'name_taken'


MAX_RECIPIENTS = 10


class SendResult(Enum):
    INVALID_CONTACTS = 'invalid_contacts'
    SAVED, NOT_VERIFIED, NO_IDENTITY = 'saved', 'not_verified', 'no_identity'
    EMPTY, TOO_LONG, FULL = 'empty', 'too_long', 'full'


class MessageState(Enum):
    RECEIVED, WAITING, TRAVELLING = 'received', 'waiting', 'travelling'
    DELIVERED, EXPIRED, CANCELLED = 'delivered', 'expired', 'cancelled'


@dataclass(frozen=True)
class ChatMessage:
    id: int
    contact: int
    text: str
    created: int
    """When it was written, by the clock of who wrote it."""
    received: int
    """When it arrived here; for own messages the same as `created`."""
    expires: int
    state: MessageState
    taken_by: int = 0
    """Storage reports for an own message. One neighbour can report several times."""
    unsupported: bool = False
    """A kind of message this version cannot show; `text` is empty."""
    unread: bool | None = None
    """None when only the total for the conversation is available."""
    prior_code: bool | None = False
    """Own message for an earlier contact code. None for history without this information."""


@dataclass(frozen=True)
class Chat:
    contact: Contact
    last: ChatMessage
    unread: int


@dataclass(frozen=True)
class Overview:
    carried: int
    """Envelopes of others on board."""
    travelling: int
    """Total own messages waiting or travelling."""
    capacity: int
    bytes: int
    encounters: int
    """Encounters completed in the last hour."""
    last_encounter: int | None
    unread: int
    held_back: int
    """Envelopes on board that opened here but whose sender is not a verified contact."""
    clock_suspect: bool
    """Several neighbours have a clock that differs from this one by more than an hour."""


@dataclass(frozen=True)
class Imported:
    """`refused` counts inspected items left out because of a limit or expiry.
    Items after the inspection limit are unknown. `damaged` signals an unreadable item."""
    stored: int
    known: int
    refused: int
    damaged: bool


class LinkKind(Enum):
    BLUETOOTH, NETWORK = 'bluetooth', 'network'


class Change(Enum):
    """ARRIVED: a new message for the user. OFFER: something new to give to neighbours. OTHER: numbers or states."""
    ARRIVED, OFFER, OTHER = 'arrived', 'offer', 'other'


class Outcome(Enum):
    MOVED, IDLE, FAILED = 'moved', 'idle', 'failed'


class Session(Protocol):
    """One encounter with one neighbour. Frames are complete frames of protocol 4; the link splits and joins them."""

    closed: str | None
    """Not None when the link must be closed, after sending what `poll` still gives."""

    def start(self) -> None: ...
    def received(self, frame: bytes) -> None: ...
    def tick(self) -> None:
        """Call about once a second while the link is up."""
    def poll(self) -> bytes | None:
        """Next frame to send, or None. Ask only when the previous frame has left: this is how the session sees
        that the link is alive. Ask again after start, received and tick."""
    def end(self) -> Outcome:
        """The link is gone. Tells how useful the encounter was, to choose how long to wait before the next one."""


class NodeApi(Protocol):
    me: PublicIdentity | None
    """None on a node that only carries envelopes of others."""
    receipts: bool
    """Whether this node releases delivery receipts for what it receives."""
    on_change: Callable[[Change], None] | None

    def overview(self) -> Overview: ...
    def chats(self) -> list[Chat]:
        """Contacts with at least one message, the most recent first."""
    def messages(self, contact: int, limit: int) -> list[ChatMessage]:
        """The newest `limit` messages of a conversation, oldest first."""
    def mark_read(self, contact: int) -> None: ...
    def send(self, contact: int, text: str, days: int) -> SendResult:
        """`days` is 1, 3 or 7. The message is durable and on its way when this returns SAVED."""
    def send_many(self, contacts: list[int], text: str, days: int) -> SendResult:
        """One independently sealed message per verified contact, all or none."""
    def cancel_pending(self, contact: int, shown: PublicIdentity) -> int | None:
        """Stop all outstanding sends while a code change is pending. None if the contact changed."""
    def cancel(self, message: int) -> bool:
        """Stops an own message and asks carriers to drop it. False if it is no longer on its way."""
    def delete(self, message: int) -> bool:
        """Removes a message from this device only. An own message on its way must be cancelled first."""

    def contacts(self) -> list[Contact]: ...
    def add_contact(self, name: str, code: str, in_person: bool) -> tuple[AddResult, Contact | None]:
        """A contact with the same name (`same_name`) gets the new code: ask first if it is the same person."""
    def verify(self, contact: int, shown: PublicIdentity) -> bool:
        """`shown` is the key whose safety number the user compared; False if the contact changed meanwhile."""
    def rename(self, contact: int, name: str) -> AddResult: ...
    def remove_contact(self, contact: int) -> None:
        """Also deletes the conversation."""

    def counters(self) -> dict[str, int]:
        """For the test report: only names chosen in the code and numbers."""
    def export(self, out: BinaryIO) -> int:
        """Writes every envelope and receipt carried here as a .dropnet file; returns the number of items."""
    def import_steps(self, source: BinaryIO) -> Iterator[Imported]:
        """Takes over a file in short steps, so that links are served between them: each one handles at most 16 items
        and gives the totals so far; the last ones are the outcome."""
    def import_(self, source: BinaryIO) -> Imported:
        """The same in one go."""

    def open(self, initiator: bool, neighbour: str, link: LinkKind) -> Session | None:
        """None when this node does not want another encounter now. `neighbour` is a random label, never an address."""
    def maintain(self) -> int:
        """Does what is due (expiry, receipts to release, keys) and returns when to call again."""
