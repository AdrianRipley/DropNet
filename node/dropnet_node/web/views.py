# SPDX-License-Identifier: GPL-3.0-or-later
"""What the page reads and what it may ask for, as JSON values."""
import dataclasses
import importlib.util
import io

from .. import CARRIER_FILE
from ..api import MAX_RECIPIENTS, MessageState, SendResult, same_name
from ..envelope import MAX_TEXT_BYTES, PublicIdentity

MAX_MESSAGES = 1000
MAX_IMPORT_BYTES = 32 * 1024 * 1024
OWN_NOTICES = [] if CARRIER_FILE else [('cryptography', 'Apache-2.0 OR BSD-3-Clause'), ('segno', 'BSD-3-Clause')]


class Invalid(ValueError):
    """A request the page would never make."""


def qr_svg(text):
    """None without the `segno` library."""
    try:
        import segno
    except ImportError:
        return None
    out = io.BytesIO()
    segno.make(text, error='m', micro=False).save(out, kind='svg', border=4, dark='#000', light='#fff',
                                                  xmldecl=False, omitsize=True)
    return out.getvalue()


def _key(key):
    return {'code': key.code(), 'number': key.safety_number()}


def _unread(m):
    return m.unread if m.unread is not None else m.state is MessageState.RECEIVED


def _message(m):
    mine = m.state is not MessageState.RECEIVED
    return {'id': m.id, 'text': m.text, 'mine': mine, 'state': m.state.value, 'takenBy': m.taken_by,
            'time': m.created if mine else min(m.created, m.received), 'expires': m.expires,
            'unsupported': m.unsupported, 'unread': _unread(m), 'priorCode': m.prior_code}


def state(host):
    node = host.node
    me = node.me
    contacts = node.contacts() if me else []
    return {
        'version': host.version,
        'running': host.running,
        'welcome': host.welcome,
        'clockWaiting': host.clock_waiting,
        'privacyWarning': getattr(host, 'privacy_warning', None),
        'links': [{'kind': s.kind.value, 'state': s.state} for s in host.links()],
        'identity': _key(me) if me else None,
        'qr': me is not None and importlib.util.find_spec('segno') is not None,
        'receipts': node.receipts,
        'maxText': MAX_TEXT_BYTES,
        'maxRecipients': MAX_RECIPIENTS,
        'maxMessages': MAX_MESSAGES,
        'maxImport': MAX_IMPORT_BYTES,
        'notices': OWN_NOTICES + list(host.notices),
        'overview': dataclasses.asdict(node.overview()),
        'contacts': [{'id': c.id, 'name': c.name, 'state': c.state.value, **_key(c.shown_key)} for c in contacts],
        'chats': [{'contact': c.contact.id, 'unread': c.unread, 'last': _message(c.last)}
                  for c in (node.chats() if me else [])],
    }


def messages(host, contact, limit):
    return {'messages': [_message(m) for m in host.node.messages(contact, min(limit, MAX_MESSAGES))]}


def _field(body, name, kind):
    value = body.get(name)
    if type(value) is not kind:
        raise Invalid(name)
    if kind is int and not 0 <= value < 2**63:
        raise Invalid(name)
    if kind is str:
        try:
            value.encode('utf-8')
        except UnicodeEncodeError:
            raise Invalid(name) from None
    return value


def _send(node, body, many=False):
    days = _field(body, 'days', int)
    if days not in (1, 3, 7):
        raise Invalid('days')
    text = _field(body, 'text', str)
    if many:
        people = _field(body, 'contacts', list)
        if not 1 <= len(people) <= MAX_RECIPIENTS or any(type(c) is not dict for c in people):
            raise Invalid('contacts')
        known = {c.id: c.key.code() for c in node.contacts()}
        ids = [_field(c, 'contact', int) for c in people]
        if any(known.get(cid) != _field(c, 'key', str) for cid, c in zip(ids, people)):
            return {'result': SendResult.NOT_VERIFIED.value}
        return {'result': node.send_many(ids, text, days).value}
    contact = _field(body, 'contact', int)
    if 'key' in body:
        key = _field(body, 'key', str)
        if not any(c.id == contact and c.key.code() == key for c in node.contacts()):
            return {'result': SendResult.NOT_VERIFIED.value}
    return {'result': node.send(contact, text, days).value}


def _add(node, body):
    """`same` is the contact that the user said is the same person: without it a name that exists
    never gets another code, it is asked about first."""
    name, code = _field(body, 'name', str), _field(body, 'code', str)
    same = _field(body, 'same', int) if 'same' in body else None
    try:
        key = PublicIdentity.parse(code)
    except ValueError:
        key = None
    old = next((c for c in node.contacts() if same_name(c.name, name)), None)
    if key and old and key not in (old.key, old.pending_key) and old.id != same:
        return {'result': 'same_name', 'contact': old.id, 'name': old.name}
    # A pasted code never proves that its owner is present, whatever the request says.
    result, contact = node.add_contact(name, code, False)
    return {'result': result.value, 'contact': contact.id if contact else None}


def _shown(body):
    try:
        shown = PublicIdentity.parse(_field(body, 'key', str))
    except ValueError:
        raise Invalid('key') from None
    return _field(body, 'contact', int), shown


def _cancel_all(node, body):
    count = node.cancel_pending(*_shown(body))
    return {'ok': count is not None, 'n': count}


def _read(node, body):
    """Only what was shown counts as read: `shown` newest messages, of which the last one is `last`.
    The answer is no if something arrived meanwhile, or if unread messages are further back than that.
    A late opening gets a new id even when it sorts before the last message.
    Without the fields the caller says that it showed every unread message."""
    contact = _field(body, 'contact', int)
    if 'shown' in body or 'last' in body or 'highest' in body:
        shown, last = _field(body, 'shown', int), _field(body, 'last', int)
        shown = min(shown, MAX_MESSAGES)
        messages = node.messages(contact, shown)
        unread = sum(chat.unread for chat in node.chats() if chat.contact.id == contact)
        if not messages or messages[-1].id != last or (sum(map(_unread, messages)) < unread and len(messages) >= shown):
            return {'ok': False}
        if 'highest' in body and max(m.id for m in messages) != _field(body, 'highest', int):
            return {'ok': False}
    node.mark_read(contact)
    return {'ok': True}


def _remove(node, body):
    node.remove_contact(_field(body, 'contact', int))
    return {'ok': True}


def _receipts(node, body):
    node.receipts = _field(body, 'on', bool)
    return {'ok': True}


COMMANDS = {
    'send': _send,
    'sendmany': lambda node, body: _send(node, body, many=True),
    'cancelall': _cancel_all,
    'read': _read,
    'cancel': lambda node, body: {'ok': node.cancel(_field(body, 'message', int))},
    'delete': lambda node, body: {'ok': node.delete(_field(body, 'message', int))},
    'add': _add,
    'verify': lambda node, body: {'ok': node.verify(*_shown(body))},
    'rename': lambda node, body: {'result': node.rename(_field(body, 'contact', int),
                                                        _field(body, 'name', str)).value},
    'remove': _remove,
    'receipts': _receipts,
}


async def command(host, name, body):
    """Runs one of COMMANDS or the commands of the program itself."""
    if name == 'running':
        await host.set_running(_field(body, 'on', bool))
    elif name == 'erase':
        if body.get('confirm') is not True:
            raise Invalid('confirm')
        await host.erase()
    else:
        if not host.node.me:
            raise Invalid('no identity')
        return COMMANDS[name](host.node, body)
    return {'ok': True}


NAMES = frozenset(COMMANDS) | {'running', 'erase', 'quit', 'import', 'ticket', 'lock'}
"""The last four are answered by the server itself."""
