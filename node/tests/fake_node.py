# SPDX-License-Identifier: GPL-3.0-or-later
"""A NodeApi and a Host kept in memory, with sample contacts, for the tests and the demo of the page."""
import asyncio
import dataclasses
import time

from dropnet_node.api import (AddResult, Change, Chat, ChatMessage, Contact, ContactState, Imported, LinkKind,
                              MessageState, Overview, SendResult, same_name)
from dropnet_node.envelope import MAX_TEXT_BYTES, LocalIdentity, PublicIdentity
from dropnet_node.web import LinkStatus

HOUR_MS, DAY_MS = 3_600_000, 86_400_000
MAGIC = b'DropNet4'
_ON_WAY = (MessageState.WAITING, MessageState.TRAVELLING)

SAMPLES = {
    'en': ('Are you at the shelter tonight?', 'Yes, from seven. Bring the spare torch if you can.',
           'I will. The path by the bridge is closed, take the upper one.', 'The upper path it is.',
           'Water is back on in the lower houses.', 'Meeting moved to Saturday morning.'),
    'it': ('Stasera sei al rifugio?', 'Sì, dalle sette. Se puoi porta la torcia di scorta.',
           'La porto. Il sentiero del ponte è chiuso, passa da quello alto.', 'Allora passo da quello alto.',
           'Nelle case in basso è tornata l’acqua.', 'La riunione è spostata a sabato mattina.'),
}


def sample_identity(seed):
    return LocalIdentity(bytes([seed]) * 32, bytes([seed + 100]) * 32).public


class FakeNode:
    def __init__(self, identity=True, sample=True, lang='en'):
        self.me = sample_identity(1) if identity else None
        self.receipts = True
        self.on_change = None
        self.clock_suspect = False
        self.carried = 37 if sample else 0
        self.held_back = 2 if sample and identity else 0
        self.sent, self.read, self.imported = [], [], []
        self.export_bytes = self.left_out = 0
        self._contacts, self._messages, self._unread = {}, {}, {}
        self._next = 1
        if sample and identity:
            self._fill(SAMPLES[lang])

    def _fill(self, words):
        now = int(time.time() * 1000)
        alice = self._contact('Alice', sample_identity(2), ContactState.VERIFIED)
        bob = self._contact('Bob', sample_identity(3), ContactState.VERIFIED)
        self._contact('Carol', sample_identity(4), ContactState.PENDING)
        changed = self._contact('Rifugio Nord', sample_identity(5), ContactState.VERIFIED)
        self._contacts[changed.id] = dataclasses.replace(changed, state=ContactState.KEY_CHANGED,
                                                         pending_key=sample_identity(6))
        r, d = MessageState.RECEIVED, MessageState.DELIVERED
        for who, index, state, ago, taken in (
                (changed, 5, d, 50 * HOUR_MS, 3), (bob, 4, r, 26 * HOUR_MS, 0), (alice, 0, r, 5 * HOUR_MS, 0),
                (alice, 1, d, 4 * HOUR_MS, 2), (alice, 2, MessageState.TRAVELLING, 40 * 60_000, 2),
                (alice, 3, MessageState.WAITING, 2 * 60_000, 0)):
            self._message(who.id, words[index], state, now - ago, taken)
        self._unread[bob.id] = 1

    def _contact(self, name, key, state):
        contact = Contact(self._id(), name, key, state)
        self._contacts[contact.id] = contact
        return contact

    def _id(self):
        self._next += 1
        return self._next - 1

    def _message(self, contact, text, state, when, taken=0, days=3):
        message = ChatMessage(self._id(), contact, text, when, when, when + days * DAY_MS, state, taken)
        self._messages[message.id] = message
        return message

    def _changed(self, change=Change.OTHER):
        if self.on_change:
            self.on_change(change)

    # NodeApi

    def overview(self):
        travelling = sum(m.state in _ON_WAY for m in self._messages.values())
        return Overview(carried=self.carried, travelling=travelling, capacity=20_000, bytes=self.carried * 610,
                        encounters=4, last_encounter=int(time.time() * 1000) - 7 * 60_000,
                        unread=sum(self._unread.values()), held_back=self.held_back,
                        clock_suspect=self.clock_suspect)

    def chats(self):
        chats = []
        for contact in self._contacts.values():
            messages = self.messages(contact.id, 1)
            if messages:
                chats.append(Chat(contact, messages[-1], self._unread.get(contact.id, 0)))
        return sorted(chats, key=lambda c: c.last.created, reverse=True)

    def messages(self, contact, limit):
        mine = sorted((m for m in self._messages.values() if m.contact == contact), key=lambda m: (m.created, m.id))
        return mine[-limit:] if limit else []

    def mark_read(self, contact):
        self.read.append(contact)
        self._unread.pop(contact, None)
        self._changed()

    def receive(self, contact, text):
        """What the network would do."""
        self._message(contact, text, MessageState.RECEIVED, int(time.time() * 1000))
        self._unread[contact] = self._unread.get(contact, 0) + 1
        self._changed(Change.ARRIVED)

    def send(self, contact, text, days):
        if not self.me:
            return SendResult.NO_IDENTITY
        if contact not in self._contacts or self._contacts[contact].state is not ContactState.VERIFIED:
            return SendResult.NOT_VERIFIED
        if not text:
            return SendResult.EMPTY
        if len(text.encode()) > MAX_TEXT_BYTES:
            return SendResult.TOO_LONG
        self.sent.append((contact, text, days))
        self._message(contact, text, MessageState.WAITING, int(time.time() * 1000), days=days)
        self._changed(Change.OFFER)
        return SendResult.SAVED

    def send_many(self, contacts, text, days):
        if len(set(contacts)) != len(contacts):
            return SendResult.INVALID_CONTACTS
        if any(c not in self._contacts or self._contacts[c].state is not ContactState.VERIFIED for c in contacts):
            return SendResult.NOT_VERIFIED
        for cid in contacts:
            result = self.send(cid, text, days)
            if result is not SendResult.SAVED:
                return result
        return SendResult.SAVED

    def cancel_pending(self, contact, shown):
        found = self._contacts.get(contact)
        if not found or found.pending_key != shown:
            return None
        return sum(self.cancel(m.id) for m in self._messages.values() if m.contact == contact)

    def cancel(self, message):
        found = self._messages.get(message)
        if not found or found.state not in _ON_WAY:
            return False
        self._messages[message] = dataclasses.replace(found, state=MessageState.CANCELLED)
        self._changed(Change.OFFER)
        return True

    def delete(self, message):
        found = self._messages.get(message)
        if not found or found.state in _ON_WAY:
            return False
        del self._messages[message]
        self._changed()
        return True

    def contacts(self):
        return sorted(self._contacts.values(), key=lambda c: c.name.lower())

    def add_contact(self, name, code, in_person):
        name = name.strip()
        if not 1 <= len(name) <= 40:
            return AddResult.INVALID_NAME, None
        try:
            key = PublicIdentity.parse(code)
        except ValueError:
            return AddResult.INVALID_CODE, None
        if key == self.me:
            return AddResult.SELF, None
        if any(not same_name(c.name, name) and key in (c.key, c.pending_key) for c in self._contacts.values()):
            return AddResult.DUPLICATE_KEY, None
        state = ContactState.VERIFIED if in_person else ContactState.PENDING
        old = next((c for c in self._contacts.values() if same_name(c.name, name)), None)
        if old is None:
            result, contact = AddResult.ADDED, self._contact(name, key, state)
        elif old.state is ContactState.PENDING:
            result = AddResult.UNCHANGED if old.key == key else AddResult.REPLACED
            contact = dataclasses.replace(old, key=key, state=state)
        elif key == old.shown_key:
            result, contact = AddResult.UNCHANGED, old
        else:
            result = AddResult.KEY_CHANGED
            contact = dataclasses.replace(old, state=ContactState.KEY_CHANGED, pending_key=key)
        self._contacts[contact.id] = contact
        self._changed()
        return result, contact

    def verify(self, contact, shown):
        found = self._contacts.get(contact)
        if not found or found.shown_key != shown:
            return False
        if shown != found.key:
            for m in self._messages.values():
                if m.contact == contact and m.state != MessageState.RECEIVED:
                    self._messages[m.id] = dataclasses.replace(m, prior_code=True)
        self._contacts[contact] = Contact(contact, found.name, shown, ContactState.VERIFIED)
        self._changed()
        return True

    def rename(self, contact, name):
        name = name.strip()
        if not 1 <= len(name) <= 40:
            return AddResult.INVALID_NAME
        if any(same_name(c.name, name) and c.id != contact for c in self._contacts.values()):
            return AddResult.NAME_TAKEN
        if contact not in self._contacts:
            return AddResult.UNCHANGED
        self._contacts[contact] = dataclasses.replace(self._contacts[contact], name=name)
        self._changed()
        return AddResult.REPLACED

    def remove_contact(self, contact):
        self._contacts.pop(contact, None)
        self._unread.pop(contact, None)
        self._messages = {i: m for i, m in self._messages.items() if m.contact != contact}
        self._changed()

    def counters(self):
        return {'carried': self.carried}

    def export(self, out):
        out.write(MAGIC)
        for _ in range(self.export_bytes // 4096):
            out.write(bytes(4096))
        return 0

    def import_steps(self, source):
        """Remembers the first bytes and the size of the file, which it reads a piece at a time."""
        head, size = source.read(8), 0
        while piece := source.read(65536):
            size += len(piece)
        self.imported.append((head, len(head) + size))
        if head != MAGIC:
            yield Imported(0, 0, 0, True)
            return
        yield Imported(0, 1, 0, False)
        self.carried += 3
        self._changed(Change.OFFER)
        yield Imported(stored=3, known=1, refused=self.left_out, damaged=False)

    def import_(self, source):
        for result in self.import_steps(source):
            pass
        return result

    def open(self, initiator, neighbour, link):
        return None

    def maintain(self):
        return int(time.time() * 1000) + HOUR_MS


class FakeHost:
    folder = None
    version = '0.0-demo'
    notices = [('bleak', 'MIT'), ('dbus-fast', 'MIT')]

    def __init__(self, node=None):
        self.node = node or FakeNode()
        self.running = True
        self.clock_waiting = self.welcome = False
        self.erased = 0
        self.stop = asyncio.Event()

    def links(self):
        return [LinkStatus(LinkKind.BLUETOOTH, 'scan_only' if self.running else 'off'),
                LinkStatus(LinkKind.NETWORK, 'on' if self.running else 'off')]

    async def set_running(self, on):
        self.running, self.welcome = on, False

    def report(self):
        counters = ' '.join(f'{name}={value}' for name, value in self.node.counters().items())
        return f'DropNet {self.version} test report\n{counters}\n+12.4 s ble central mtu=517 sent=2 received=1 done\n'

    async def erase(self):
        self.erased += 1
        self.node = FakeNode(identity=self.node.me is not None, sample=False)

    def quit(self):
        self.stop.set()
