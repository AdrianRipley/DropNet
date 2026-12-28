// SPDX-License-Identifier: GPL-3.0-or-later
// Everything that comes from others (names, texts, codes) is only ever set as text, never as markup.
'use strict';

const app = document.getElementById('app');
const live = document.getElementById('live');
const PAGE = 100;
const languages = { it: 'Italiano', en: 'English', fr: 'Français', es: 'Español', de: 'Deutsch', pt: 'Português (Portugal)' };

let strings = null;
let lang = 'en';
let base = null;
let data = null;      // the last state read from the program
let screen = '';      // gate, stopped, intro or main
let view = null;      // {key, node, update}
let events = null;
let loading = false;
let again = false;
let offline = false;
let retry = null;
let announcement = null;
let flash = null;     // message for the next view
const drafts = new Map();

// Elements

function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.className = value;
    else if (['value', 'checked', 'disabled', 'hidden', 'open', 'selected'].includes(key)) node[key] = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat().filter(child => child !== null && child !== undefined && child !== false));
  return node;
}

function icon(path) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const shape = document.createElementNS(ns, 'path');
  shape.setAttribute('d', path);
  shape.setAttribute('fill', 'none');
  shape.setAttribute('stroke', 'currentColor');
  shape.setAttribute('stroke-width', '1.8');
  shape.setAttribute('stroke-linecap', 'round');
  shape.setAttribute('stroke-linejoin', 'round');
  svg.append(shape);
  return svg;
}

const ICONS = {
  chats: 'M4 5h16v11H10l-5 4v-4H4z',
  contacts: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c1-4 4-6 8-6s7 2 8 6',
  network: 'M6 18a2 2 0 1 0 0 .1zM18 18a2 2 0 1 0 0 .1zM12 6a2 2 0 1 0 0 .1zM11 8l-4 8M13 8l4 8M8 18h8',
};

// Replaces the children of `box` to match `items`, keeping unchanged rows and the keyboard focus.
function sync(box, items, keyOf, signatureOf, build) {
  const old = new Map([...box.children].map(node => [node.dataset.key, node]));
  const nodes = items.map(item => {
    const key = String(keyOf(item));
    const signature = JSON.stringify([lang, signatureOf(item)]);
    let node = old.get(key);
    if (!node || node.dataset.signature !== signature) {
      node = build(item);
      node.dataset.key = key;
      node.dataset.signature = signature;
    }
    return node;
  });
  const focused = box.contains(document.activeElement) ? document.activeElement : null;
  const focusKey = focused && focused.closest('[data-key]')?.dataset.key;
  const focusName = focused && focused.dataset.focus;
  const keep = new Set(nodes);
  [...box.children].forEach(node => keep.has(node) || node.remove());
  nodes.forEach((node, at) => { if (box.children[at] !== node) box.insertBefore(node, box.children[at] || null); });
  if (focused && document.activeElement !== focused) {
    const row = nodes.find(node => node.dataset.key === focusKey);
    if (focused.isConnected) focused.focus();
    else if (row && focusName) {
      (row.querySelector(`[data-focus="${focusName}"]`) || row.querySelector('[data-focus="more"]'))?.focus();
    }
  }
}

function text(node, value) {
  if (node.textContent !== value) node.textContent = value;
}

// Words

function t(key, values) {
  if (values?.n === 1 && strings[lang][key + '.one']) key += '.one';
  let out = strings?.[lang]?.[key] ?? strings?.en?.[key] ?? key;
  for (const [name, value] of Object.entries(values || {})) out = out.split(`{${name}}`).join(String(value));
  return out;
}

function cookie(name) {
  const found = document.cookie.split('; ').find(part => part.startsWith(`${name}=`));
  return found ? found.slice(name.length + 1) : '';
}

// Cookies, not localStorage: they survive the change of port between two starts of the program.
function remember(name, value) {
  document.cookie = `${name}=${value}; Max-Age=31536000; Path=/; SameSite=Strict`;
}

function chooseLanguage() {
  const chosen = cookie('dropnet_lang');
  if (Object.hasOwn(languages, chosen)) lang = chosen;
  else {
    const wanted = (navigator.languages || [navigator.language]).map(l => String(l).split('-')[0].toLowerCase());
    lang = wanted.find(l => Object.hasOwn(languages, l)) || 'en';
  }
  document.documentElement.lang = lang === 'pt' ? 'pt-PT' : lang;
}

function time(ms) {
  const date = new Date(ms);
  const now = new Date();
  const today = now.toDateString() === date.toDateString();
  const format = today ? { hour: '2-digit', minute: '2-digit' }
    : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' };
  if (date.getFullYear() !== now.getFullYear()) format.year = 'numeric';
  return new Intl.DateTimeFormat(document.documentElement.lang, format).format(date);
}

function size(bytes) {
  const units = ['B', 'kB', 'MB', 'GB'];
  let at = 0;
  while (bytes >= 1000 && at < units.length - 1) { bytes /= 1000; at++; }
  return `${new Intl.NumberFormat(document.documentElement.lang, { maximumFractionDigits: 1 }).format(bytes)} ${units[at]}`;
}

function stateText(message) {
  return t(`state.${message.state}`, { n: message.takenBy });
}

function say(message, show = true) {
  clearTimeout(announcement);
  live.textContent = '';
  announcement = setTimeout(() => { live.textContent = message; }, 30);
  if (!show) return;
  document.querySelector('.toast')?.remove();
  const toast = h('p', { class: 'toast', 'aria-hidden': 'true' }, message);
  (document.querySelector('dialog[open]') || document.body).append(toast);
  setTimeout(() => toast.remove(), 5000);
}

// Talking to the program

class Gone extends Error {}

// A File goes as it is, in pieces that the browser reads from the disk; everything else as JSON.
async function request(name, body) {
  const options = body === undefined ? {}
    : body instanceof Blob ? { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body }
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const response = await fetch(base + name, options);
  if (response.status === 403) { gate(); throw new Gone(); }
  if (!response.ok) throw new Error(String(response.status));
  return response;
}

async function api(name, body) {
  return (await request(name, body)).json();
}

// A command of the user: says when it failed, then reads the new state.
async function act(name, body) {
  try {
    const answer = await api(name, body);
    await refresh();
    return answer;
  } catch (error) {
    if (!(error instanceof Gone)) {
      say(t('app.failed'));
      await refresh();
    }
    return null;
  }
}

function retryLater() {
  clearTimeout(retry);
  retry = setTimeout(refresh, 3000);
}

async function refresh() {
  if (screen === 'gate' || screen === 'stopped') return;
  if (loading) { again = true; return; }
  loading = true;
  try {
    do {
      again = false;
      const next = await api('state');
      if (screen === 'gate' || screen === 'stopped') return;
      for (const id of drafts.keys()) {
        if (!data || contact(id)?.code !== contact(id, next)?.code) drafts.delete(id);
      }
      const initial = !data;
      announce(data, next);
      data = next;
      offline = false;
      render();
      if (initial) listen();
    } while (again);
  } catch (error) {
    if (!(error instanceof Gone) && screen !== 'stopped' && screen !== 'gate') {
      offline = true;
      if (data) render();
      else app.replaceChildren(h('p', { class: 'center', role: 'alert' }, t('app.offline')));
      retryLater();
    }
  } finally {
    loading = false;
  }
}

function announce(before, after) {
  if (!before) return;
  const unread = new Map(before.chats.map(chat => [chat.contact, chat.unread]));
  for (const chat of after.chats) {
    if (chat.unread > (unread.get(chat.contact) || 0)) say(t('app.newFrom', { name: contact(chat.contact, after)?.name || '' }), false);
  }
}

function listen() {
  if (!data || events) return;
  events = new EventSource(`${base}events`);
  events.addEventListener('change', refresh);
  events.addEventListener('open', refresh);
  events.addEventListener('error', () => {
    refresh();
    // A refused stream is not retried by the browser.
    if (events?.readyState === EventSource.CLOSED) {
      events = null;
      setTimeout(listen, 5000);
    }
  });
}

async function login(ticket) {
  try {
    const response = await fetch('/api/login',
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ticket }) });
    if (!response.ok) throw new Error();
    base = (await response.json()).base;
    try { localStorage.setItem('base', base); } catch { /* This tab can still use the page. */ }
    return true;
  } catch {
    return false;
  }
}

async function start() {
  let refused = false;
  const hash = location.hash.slice(1);
  const ticket = hash && !hash.startsWith('/');
  if (ticket) history.replaceState(null, '', '#/chats');
  if (!strings) {
    strings = await (await fetch('/strings.json')).json();
    chooseLanguage();
    try { base = localStorage.getItem('base'); } catch { /* A fresh ticket is needed. */ }
  }
  if (ticket) refused = !await login(hash);
  if (!base) { gate(refused); return; }
  data = null;
  screen = '';
  await refresh();
  if (data) {
    if (refused) say(t('gate.stillOpen'));
  } else if (refused && screen === 'gate') gate(true);
}

// Whole screens

function show(name, node) {
  screen = name;
  view = null;
  app.replaceChildren(node);
}

function notice(name, title, ...lines) {
  events?.close();
  events = data = null;
  clearTimeout(retry);
  clearTimeout(announcement);
  document.querySelectorAll('dialog, .toast').forEach(node => node.remove());
  live.textContent = '';
  document.title = 'DropNet';
  show(name, h('main', { class: 'center' }, h('div', { class: 'card' },
    heading(t(title)), lines.map(line => h('p', null, t(line))))));
  app.querySelector('h1').focus();
}

// `used`: the address did not work, so somebody else may have used it first.
function gate(used) {
  drafts.clear();
  flash = null;
  if (used) notice('gate', 'gate.title', 'gate.used', 'gate.usedWho');
  else notice('gate', 'gate.title', 'gate.text', 'gate.how');
}

function intro() {
  show('intro', h('main', { class: 'center' }, h('div', { class: 'card' },
    h('h1', null, t('intro.title')),
    h('p', null, t('intro.what')),
    h('p', null, t('intro.not')),
    h('p', null, t(data.identity ? 'intro.part' : 'intro.partCarrier')),
    h('button', { class: 'primary', onclick: () => {
      remember('dropnet_intro', '1');
      render();
      app.querySelector('#main h1')?.focus();
    } }, t('intro.ok')))));
}

function frame() {
  const link = name => h('a', { href: `#/${name}`, 'data-section': name }, icon(ICONS[name]),
    h('span', null, t(`nav.${name}`)), name === 'chats' && h('span', { class: 'badge', hidden: true }));
  const skip = h('a', { class: 'skip button', href: '#main', onclick: event => { event.preventDefault(); document.getElementById('main').focus(); } }, t('app.skip'));
  show('main', h('div', { class: 'shell' },
    skip,
    h('nav', { 'aria-label': t('app.sections') }, (data.identity ? ['chats', 'contacts', 'network'] : ['network']).map(link)),
    h('div', { class: 'body' }, h('div', { id: 'banners', role: 'status' }), h('main', { id: 'main', tabindex: '-1' }))));
  app.firstChild.dataset.identity = data.identity ? '1' : '';
}

function banners() {
  const list = [];
  if (offline) list.push(['offline', 'app.offline', false]);
  if (!data.running) list.push(['off', 'banner.off', true]);
  else if (!data.links.some(link => link.state === 'on' || link.state === 'scan_only')) list.push(['noLink', 'banner.noLink', true]);
  if (data.overview.clock_suspect) list.push(['clock', 'banner.clock', false]);
  const here = location.hash === '#/network';
  sync(document.getElementById('banners'), list, item => item[0], () => here, ([, key, toNetwork]) =>
    h('p', { class: 'banner' }, h('span', null, t(key)), toNetwork && !here && h('a', { href: '#/network' }, t('banner.network'))));
}

// Routes

const contact = (id, state = data) => state.contacts.find(c => c.id === id);
const chatOf = id => data.chats.find(chat => chat.contact === id);

function route() {
  const [name, id] = location.hash.replace(/^#\/?/, '').split('/');
  if (!data.identity) return { name: 'network' };
  if ((name === 'chat' || name === 'contact') && /^\d+$/.test(id || '')) return { name, id: Number(id) };
  return { name: ['contacts', 'add', 'network'].includes(name) ? name : 'chats' };
}

function render() {
  if (!data || screen === 'stopped') return;
  if (!cookie('dropnet_intro')) { if (screen !== 'intro') intro(); return; }
  if (screen !== 'main' || app.firstChild.dataset.identity !== (data.identity ? '1' : '')) frame();

  const unread = data.overview.unread;
  document.title = unread ? `(${unread}) DropNet` : 'DropNet';
  const where = route();
  const section = { chat: 'chats', contact: 'contacts', add: 'contacts' }[where.name] || where.name;
  for (const link of app.querySelectorAll('nav a')) {
    if (link.dataset.section === section) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
    const badge = link.querySelector('.badge');
    if (badge) {
      badge.hidden = !unread;
      text(badge, String(unread));
      badge.setAttribute('aria-label', t('nav.unread', { n: unread }));
    }
  }
  banners();

  const key = section === 'chats' ? `${lang} chats` : `${lang} ${where.name} ${where.id ?? ''}`;
  const main = document.getElementById('main');
  if (view?.key !== key) {
    const moved = view !== null;
    const make = { chats: chatsView, chat: chatsView, contacts: contactsView, contact: contactView, add: addView, network: networkView };
    view = { key, ...make[where.name](where) };
    main.replaceChildren(view.node);
    view.update(where);
    flash = null;
    // After a change of page, keyboard and screen reader start from its title.
    if (moved) main.querySelector('h1')?.focus();
  } else {
    view.update(where);
  }
}

const heading = (label, props) => h('h1', { tabindex: '-1', ...props }, label);
const flashBox = () => flash && h('p', { class: 'card flash' }, flash);
const tag = c => h('span', { class: `tag ${c.state}` }, t(`contact.${c.state}`));
const avatar = c => h('span', { class: 'avatar', 'aria-hidden': 'true' }, [...(c.name || '?')][0].toUpperCase());

// Chats: the list, and beside or instead of it the open conversation

function chatsView() {
  const rows = h('ul', { class: 'rows' });
  const empty = h('div', { class: 'empty' });
  const list = h('section', { class: 'list' },
    h('header', null, heading(t('chats.title')), h('a', { class: 'button', href: '#/add' }, t('chats.add'))),
    rows, empty);
  const panel = h('section', { class: 'conversation' });
  const node = h('div', { class: 'chats' }, list, panel);
  let open = null;

  function row(chat) {
    const c = contact(chat.contact);
    const body = chat.last.unsupported ? t('msg.unsupported') : chat.last.text;
    return h('li', null, h('a', {
      class: 'row', href: `#/chat/${chat.contact}`, 'data-focus': 'open',
      'aria-current': open?.id === chat.contact ? 'true' : null,
    },
    avatar(c), h('span', { class: 'name', dir: 'auto' }, c.name),
    c.state === 'key_changed' ? h('strong', { class: 'preview warning' }, t('contact.key_changed'))
      : h('span', { class: 'preview', dir: 'auto' }, chat.last.mine ? t('chats.you', { text: body }) : body),
    h('span', { class: 'when' }, time(chat.last.time)),
    chat.unread > 0 && h('span', { class: 'badge' }, h('span', { 'aria-hidden': 'true' }, String(chat.unread)),
      h('span', { class: 'sr' }, t('nav.unread', { n: chat.unread })))));
  }

  function update(where) {
    const id = where.name === 'chat' ? where.id : null;
    const closed = id === null ? open?.id : undefined;
    node.classList.toggle('open', id !== null);
    if ((open?.id ?? null) !== id || !panel.firstChild) {
      open = id === null ? null : conversation(id);
      panel.replaceChildren(...(open ? open.nodes : [h('p', { class: 'center muted' }, t('chats.pick'))]));
      if (open) requestAnimationFrame(open.focus);
    }
    const chats = data.chats.filter(chat => contact(chat.contact));
    const today = new Date().toDateString();
    sync(rows, chats, chat => chat.contact, chat => [chat, contact(chat.contact), id === chat.contact, today], row);
    empty.hidden = chats.length > 0;
    const verified = data.contacts.filter(c => c.state === 'verified');
    sync(empty, chats.length ? [] : [verified.length], () => 'empty', () => verified.map(c => [c.id, c.name]), () =>
      h('div', null, h('h2', null, t('chats.emptyTitle')),
        h('p', { class: 'muted' }, t(verified.length ? 'chats.emptyContact' : 'chats.emptyNoContact')),
        h('p', { class: 'actions' }, verified.length
          ? verified.slice(0, 5).map(c => h('a', { class: 'button', href: `#/chat/${c.id}` }, c.name))
          : h('a', { class: 'button primary', href: '#/contacts' }, t('contacts.mine')))));
    open?.update();
    // Back from a conversation: the keyboard returns to its row.
    if (closed !== undefined) rows.querySelector(`[data-key="${closed}"] a`)?.focus();
  }

  return { node, update };
}

function conversation(id) {
  let limit = PAGE;
  let shown = [];
  let actionsFor = null;
  let reading = false;
  let stale = false;
  let first = true;
  let refused = '';     // what the program did not take as read: not asked again as it is
  const name = heading('', { dir: 'auto' });
  const status = h('span', { class: 'tag' });
  const head = h('header', { class: 'chathead' },
    h('a', { class: 'button quiet back', href: '#/chats', 'aria-label': t('app.back') }, '←'),
    h('div', { class: 'who' }, name, status),
    h('a', { class: 'button quiet', href: `#/contact/${id}` }, t('chat.details')));
  const older = h('button', { class: 'quiet', hidden: true, onclick: () => {
    limit = Math.min(limit + PAGE, data.maxMessages);
    load();
  } }, t('chat.older'));
  const none = h('p', { class: 'muted', hidden: true }, t('chat.none'));
  const unreadOlder = h('p', { class: 'note', hidden: true }, t('chat.unreadOlder'));
  const list = h('ol', { class: 'messages', 'aria-label': t('chat.messages') });
  const failed = h('p', { role: 'alert', hidden: true }, t('app.failed'));
  const scroll = h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': t('chat.messages') },
    failed, unreadOlder, older, none, list,
    h('details', { class: 'legend' }, h('summary', null, t('chat.legendTitle')), h('p', null, t('chat.legend'))));
  const composer = h('div', { class: 'composer' });

  const input = h('textarea', {
    id: 'text', rows: '2', dir: 'auto', value: drafts.get(id) || '', placeholder: t('chat.placeholder'),
    oninput: () => { drafts.set(id, input.value); count(); },
    onkeydown: event => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); form.requestSubmit(); }
    },
  });
  const days = h('select', { id: 'days' }, [1, 3, 7].map(n => h('option', { value: String(n), selected: n === 3 }, t(`chat.days.${n}`))));
  const left = h('p', { class: 'small muted note', id: 'space', role: 'status', hidden: true });
  const sendButton = h('button', { class: 'primary', type: 'submit' }, t('chat.send'));
  const inputLabel = h('label', { for: 'text', class: 'sr' });
  const form = h('form', {
    onsubmit: async event => {
      event.preventDefault();
      const sent = input.value;
      if (sendButton.disabled) return;
      sendButton.disabled = true;
      const answer = await act('send', { contact: id, key: shownCode, text: trimmed(), days: Number(days.value) });
      sendButton.disabled = false;
      if (answer) {
        say(t(`send.${answer.result}`), answer.result !== 'saved');
        if (answer.result === 'saved') {
          if (input.value === sent) { input.value = ''; drafts.delete(id); count(); }
          scroll.scrollTop = scroll.scrollHeight;
        }
      }
      input.focus();
    },
  }, inputLabel, input, left,
  h('div', { class: 'actions' }, h('label', { for: 'days' }, t('chat.days'), days), sendButton),
  h('p', { class: 'small muted sr', id: 'hint' }, t('chat.hint')));
  input.setAttribute('aria-describedby', 'hint space');

  // Match str.strip() in the node, including line separators and excluding the byte order mark.
  function trimmed() {
    const value = input.value;
    const space = /[\p{White_Space}\u001c-\u001f]/u;
    let start = 0, end = value.length;
    while (start < end && space.test(value[start])) start++;
    while (start < end && space.test(value[end - 1])) end--;
    return value.slice(start, end);
  }

  function count() {
    const over = new TextEncoder().encode(trimmed()).length - data.maxText;
    left.hidden = over < -100;
    text(left, left.hidden ? '' : over > 0 ? t('chat.over', { n: over }) : t('chat.left', { n: -over }));
  }

  function item(message) {
    const onWay = message.state === 'waiting' || message.state === 'travelling';
    const open = actionsFor === message.id;
    const button = (focus, key, run, danger) =>
      h('button', { class: danger ? 'danger' : '', 'data-focus': focus, onclick: run }, t(key));
    return h('li', { class: message.mine ? 'mine' : '' },
      h('p', { class: message.unsupported ? 'bubble unsupported' : 'bubble', dir: 'auto' }, message.unsupported ? t('msg.unsupported') : message.text),
      h('div', { class: 'meta' },
        h('span', null, message.mine ? `${time(message.time)} · ${stateText(message)}` : time(message.time)),
        h('button', {
          class: 'quiet', 'data-focus': 'more', 'aria-expanded': String(open), 'aria-label': t('chat.actions'),
          onclick: () => { actionsFor = open ? null : message.id; draw(); },
        }, '⋯')),
      open && h('div', { class: 'actions' },
        onWay && button('cancel', 'chat.cancel', () => confirm('chat.cancelTitle', 'chat.cancelText', 'chat.cancel', async () => {
          const answer = await act('cancel', { message: message.id });
          if (answer && !answer.ok) say(t('chat.cancelLate'));
          load();
        })),
        !message.unsupported && button('copy', 'app.copy', () => copy(message.text)),
        !onWay && button('delete', 'chat.delete', () => confirm('chat.deleteTitle', 'chat.deleteText', 'chat.delete', async () => {
          await act('delete', { message: message.id });
          load();
          input.focus();
        }), true)));
  }

  function draw() {
    const atEnd = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 40;
    const today = new Date().toDateString();
    sync(list, shown, message => message.id, message => [message, actionsFor === message.id, today], item);
    older.hidden = shown.length < limit || limit >= data.maxMessages;
    none.hidden = shown.length > 0;
    if (first || atEnd) scroll.scrollTop = scroll.scrollHeight;
  }

  async function load() {
    if (!list.isConnected) return;
    if (reading) { stale = true; return; }
    reading = true;
    try {
      do {
        stale = false;
        const answer = await api(`chat/${id}/${limit}`);
        if (!data || !contact(id) || !list.isConnected) return;
        shown = answer.messages;
        failed.hidden = true;
        draw();
        first = false;
      } while (stale);
    } catch {
      if (!list.isConnected) return;
      shown = [];
      list.replaceChildren();
      older.hidden = unreadOlder.hidden = none.hidden = true;
      failed.hidden = false;
      retryLater();
      return;
    } finally {
      reading = false;
    }
    markRead();
  }

  // An older message can open later. The program checks the unread flags again.
  async function markRead() {
    if (!data || !contact(id) || !list.isConnected) return;
    const unread = chatOf(id)?.unread || 0;
    const further = unread > shown.filter(message => message.unread).length && shown.length >= limit;
    unreadOlder.hidden = !further;
    if (!unread || further || !shown.length || document.visibilityState !== 'visible' || location.hash !== `#/chat/${id}`) return;
    const asked = { contact: id, shown: limit, last: shown[shown.length - 1].id };
    asked.highest = Math.max(...shown.map(message => message.id));
    if (JSON.stringify(asked) === refused) return;
    refused = JSON.stringify(asked);
    const answer = await act('read', asked);
    if (answer?.ok) refused = '';
  }

  let mode = null;
  let shownCode = null;
  function update() {
    const c = contact(id);
    if (shownCode && shownCode !== c?.code) {
      drafts.delete(id);
      input.value = '';
    }
    shownCode = c?.code;
    if (!c) {
      text(name, t('chat.gone'));
      status.hidden = true;
      shown = [];
      list.replaceChildren();
      older.hidden = unreadOlder.hidden = true;
      composer.replaceChildren();
      return;
    }
    text(name, c.name);
    status.hidden = false;
    status.className = `tag ${c.state}`;
    text(status, t(`contact.${c.state}`));
    text(inputLabel, t('chat.input', { name: c.name }));
    if (mode !== c.state) {
      mode = c.state;
      composer.replaceChildren(...(c.state === 'verified' ? [form] : [
        h('p', { class: 'note' }, t(c.state === 'pending' ? 'chat.pending' : 'chat.keyChanged')),
        h('a', { class: 'button primary', href: `#/contact/${id}` }, t('chat.verify'))]));
    }
    count();
    load();
  }

  return { id, update, nodes: [head, scroll, composer], focus: () => name.focus() };
}

async function copy(value) {
  try {
    await navigator.clipboard.writeText(value);
    say(t('app.copied'));
  } catch {
    say(t('app.copyFailed'));
  }
}

// `no`: other words for leaving it, when the question is not about something that cannot be undone.
function confirm(title, body, yes, run, values, no) {
  const close = () => dialog.close();
  const dialog = h('dialog', { 'aria-labelledby': 'ask', 'aria-describedby': 'ask-text', onclose: () => dialog.remove() },
    h('h2', { id: 'ask' }, t(title, values)),
    h('p', { id: 'ask-text' }, t(body, values)),
    h('div', { class: 'actions' },
      h('button', { autofocus: true, onclick: close }, t(no || 'app.cancel')),
      h('button', { class: no ? 'primary' : 'danger', 'data-confirm': true, onclick: () => { close(); run(); } }, t(yes))));
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

// Contacts

function safetyNumber(number) {
  return h('ol', { class: 'number' }, number.split(' ').map(group =>
    h('li', null, h('span', { 'aria-hidden': 'true' }, group), h('span', { class: 'sr' }, [...group].join(' ')))));
}

function contactsView() {
  const rows = h('ul', { class: 'rows card' });
  const none = h('p', { class: 'muted' }, t('contacts.none'));
  const me = data.identity;
  const node = h('div', { class: 'page' },
    heading(t('contacts.title')),
    h('section', { class: 'card', 'aria-labelledby': 'mine' },
      h('h2', { id: 'mine' }, t('contacts.mine')),
      h('p', { class: 'muted' }, t('contacts.mineText')),
      data.qr ? h('img', { class: 'qr', src: `${base}code.svg`, alt: t('contacts.qr') }) : h('p', null, t('contacts.noQr')),
      h('p', { class: 'small muted' }, t('contacts.codeLabel')),
      h('p', { class: 'code' }, me.code),
      h('p', null, h('button', { onclick: () => copy(me.code) }, t('contacts.copyCode'))),
      h('h2', null, t('contacts.myNumber')),
      h('p', { class: 'muted' }, t('contacts.myNumberText')),
      safetyNumber(me.number)),
    h('section', null,
      h('h2', null, t('contacts.list')),
      h('p', null, h('a', { class: 'button primary', href: '#/add' }, t('add.title'))),
      none, rows));
  return {
    node,
    update() {
      none.hidden = data.contacts.length > 0;
      rows.hidden = data.contacts.length === 0;
      sync(rows, data.contacts, c => c.id, c => [c.name, c.state], c => h('li', null,
        h('a', { class: 'row', href: `#/contact/${c.id}`, 'data-focus': 'open' },
          avatar(c), h('span', { class: 'name' }, c.name), h('span', { class: 'preview' }, tag(c)))));
    },
  };
}

function addView() {
  const name = h('input', { id: 'name', type: 'text', maxlength: '40', autocomplete: 'off', required: true });
  const code = h('textarea', { id: 'code', rows: '3', autocomplete: 'off', spellcheck: 'false', required: true });
  const result = h('p', { class: 'card flash', role: 'alert', hidden: true });
  const node = h('div', { class: 'page' },
    heading(t('add.title')),
    h('p', null, h('a', { href: '#/contacts' }, `← ${t('contacts.title')}`)),
    h('form', {
      class: 'card', novalidate: true,
      onsubmit: event => { event.preventDefault(); add(); },
    },
    h('p', { class: 'muted' }, t('add.text')),
    h('div', { class: 'field' }, h('label', { for: 'name' }, t('add.name')), name),
    h('div', { class: 'field' }, h('label', { for: 'code' }, t('add.code')), code),
    result,
    h('button', { class: 'primary', type: 'submit' }, t('add.submit'))));

  // `same`: the contact with this name that the user said is the same person. The node takes away
  // what may surround a code, and nothing else.
  async function add(same) {
    result.hidden = true;
    const answer = await act('add', same === undefined ? { name: name.value, code: code.value }
      : { name: name.value, code: code.value, same });
    if (!answer) return;
    if (answer.result === 'same_name') {
      let yes = false;
      confirm('same.title', 'same.text', 'same.yes', () => { yes = true; add(answer.contact); }, { name: answer.name }, 'same.no')
        .addEventListener('close', () => { if (!yes) name.focus(); });
      return;
    }
    const message = t(`add.${answer.result}`);
    if (answer.contact !== null) {
      flash = message;
      location.hash = `#/contact/${answer.contact}`;
    } else {
      result.textContent = message;
      result.hidden = false;
      (answer.result === 'invalid_name' ? name : code).focus();
    }
  }

  return { node, update() {} };
}

function contactView({ id }) {
  const box = h('div');
  const title = heading('');
  const note = flashBox();
  const node = h('div', { class: 'page' }, title,
    h('p', null, h('a', { href: '#/contacts' }, `← ${t('contacts.title')}`)), note, box);
  let built = null;    // the key and state that the panel shows
  let moved = false;

  const rename = h('input', { id: 'rename', type: 'text', maxlength: '40', autocomplete: 'off' });

  // Bound to the code shown when the panel was drawn: a later key cannot slip under the confirmation.
  function verification(c) {
    const shownCode = c.code;
    const check = h('input', { type: 'checkbox', onchange: () => { button.disabled = !check.checked; } });
    const button = h('button', {
      class: 'primary', disabled: true,
      onclick: async () => {
        const answer = await act('verify', { contact: id, key: shownCode });
        if (answer) say(t(answer.ok ? 'detail.verified' : 'detail.verifyFailed'));
        title.focus();
      },
    }, t('detail.verify'));
    return [h('label', { class: 'check' }, check, h('span', null, t('detail.check'))), h('p', null, button)];
  }

  function panel(c) {
    const changed = c.state === 'key_changed';
    const verified = c.state === 'verified';
    rename.value = c.name;
    return [
      h('p', null, tag(c)),
      verified && h('p', null, h('a', { class: 'button primary', href: `#/chat/${id}` }, t('detail.write'))),
      h('section', { class: changed ? 'card changed' : 'card' },
        changed && [h('h2', null, t('detail.changedTitle')), h('p', null, t('detail.changedText', { name: c.name }))],
        h('h2', null, t('detail.number', { name: c.name })),
        moved && h('p', { role: 'alert' }, h('strong', null, t('detail.moved'))),
        h('p', { class: 'muted' }, verified ? t('detail.verifiedText') : t('detail.compare', { name: c.name })),
        safetyNumber(c.number),
        !verified && h('p', { class: 'muted' }, t('detail.compareMine', { name: c.name })),
        !verified && verification(c)),
      h('form', {
        class: 'card',
        onsubmit: async event => {
          event.preventDefault();
          const answer = await act('rename', { contact: id, name: rename.value });
          if (answer) say(t(['added', 'unchanged', 'replaced'].includes(answer.result) ? 'detail.renamed' : `add.${answer.result}`));
        },
      },
      h('div', { class: 'field' }, h('label', { for: 'rename' }, t('detail.rename')), rename),
      h('div', { class: 'actions' },
        h('button', { type: 'submit' }, t('detail.save')),
        h('button', {
          class: 'danger', type: 'button',
          onclick: () => confirm('detail.removeTitle', 'detail.removeText', 'detail.remove', async () => {
            if (await act('remove', { contact: id })) location.hash = '#/contacts';
          }, { name: c.name }),
        }, t('detail.remove')))),
    ].flat().filter(Boolean);
  }

  return {
    node,
    update() {
      const c = contact(id);
      if (!c) {
        text(title, t('chat.gone'));
        box.replaceChildren();
        built = null;
        return;
      }
      text(title, c.name);
      const signature = JSON.stringify([c.code, c.state, c.name]);
      if (signature === built?.signature) return;
      moved = built !== null && built.code !== c.code;
      built = { signature, code: c.code };
      box.replaceChildren(...panel(c));
    },
  };
}

// Network

function networkView() {
  const me = data.identity;
  const running = h('input', { type: 'checkbox', onchange: () => act('running', { on: running.checked }) });
  const receipts = h('input', { type: 'checkbox', onchange: () => act('receipts', { on: receipts.checked }) });
  const links = h('ul', { class: 'links' });
  const numbers = h('dl', { class: 'numbers' });
  const notices = h('ul');
  const about = h('p');

  const result = h('p', { role: 'status' });
  const file = h('input', {
    id: 'import', type: 'file', accept: '.dropnet',
    onchange: async () => {
      const chosen = file.files[0];
      if (!chosen) return;
      if (chosen.size > data.maxImport) { text(result, t('net.tooBig')); file.value = ''; return; }
      text(result, t('net.importing'));
      const answer = await act('import', chosen);
      file.value = '';
      text(result, answer ? [t('net.imported', answer),
        answer.limited ? t('net.tooBig') : answer.refused ? t('net.partial', answer) : '',
        answer.damaged ? t('net.damaged') : ''].filter(Boolean).join(' ') : '');
    },
  });

  const report = h('pre', { hidden: true, tabindex: '0' });
  const reportActions = h('div', { class: 'actions', hidden: true },
    h('button', { onclick: () => copy(report.textContent) }, t('app.copy')),
    h('button', {
      onclick: () => {
        const url = URL.createObjectURL(new Blob([report.textContent], { type: 'text/plain' }));
        h('a', { href: url, download: 'dropnet-report.txt' }).click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      },
    }, t('net.reportSave')));
  const makeReport = async () => {
    try {
      report.textContent = await (await request('report')).text();
      report.hidden = false;
      reportActions.hidden = false;
      report.focus();
    } catch (error) {
      if (!(error instanceof Gone)) say(t('app.failed'));
    }
  };

  const language = h('select', {
    id: 'language',
    onchange: () => {
      remember('dropnet_lang', language.value);
      chooseLanguage();
      screen = '';
      render();
      document.getElementById('language')?.focus();
    },
  }, [['auto', t('net.auto')], ...Object.entries(languages)].map(([value, label]) =>
    h('option', { value, selected: (cookie('dropnet_lang') || 'auto') === value }, label)));

  const erase = () => confirm('net.eraseTitle', me ? 'net.eraseText' : 'net.eraseCarrier', 'net.erase', async () => {
    drafts.clear();
    if (await act('erase', { confirm: true })) {
      location.hash = '#/network';
      say(t('net.erased'));
    }
  });
  const lock = async () => { if (await act('lock', {})) say(t('net.locked')); };
  const quit = () => confirm('net.quitTitle', 'net.quitText', 'net.quit', async () => {
    try {
      await api('quit', {});
      notice('stopped', 'stopped.title', 'stopped.text');
    } catch (error) {
      if (!(error instanceof Gone)) say(t('app.failed'));
    }
  });

  const card = (title, ...content) => h('section', { class: 'card' }, h('h2', null, t(title)), content);
  const node = h('div', { class: 'page' },
    heading(t('net.title')),
    !me && h('p', { class: 'card' }, t('intro.partCarrier')),
    card('net.part', h('label', { class: 'check' }, running, h('span', null, t('net.running')))),
    card('net.links', links),
    card('net.numbers', numbers),
    me && card('net.receiptsTitle',
      h('label', { class: 'check' }, receipts, h('span', null, t('net.receipts'))),
      h('p', { class: 'muted small' }, t('net.receiptsText'))),
    card('net.files', h('p', { class: 'muted' }, t('net.filesText')),
      h('p', null, h('a', { class: 'button', href: `${base}export.dropnet`, download: 'messages.dropnet' }, t('net.export'))),
      h('label', { for: 'import' }, t('net.import')), file, result),
    card('net.report', h('p', { class: 'muted' }, t('net.reportText')),
      h('p', null, h('button', { onclick: makeReport }, t('net.reportMake'))), report, reportActions),
    card('net.program',
      h('div', { class: 'field' }, h('label', { for: 'language' }, t('net.language')), language),
      h('p', { class: 'muted small' }, t('net.lockText')),
      h('div', { class: 'actions' },
        h('button', { onclick: lock }, t('net.lock')),
        h('button', { onclick: quit }, t('net.quit')),
        h('button', { class: 'danger', onclick: erase }, t('net.erase')))),
    h('details', { class: 'card' }, h('summary', null, t('net.licences')), about, notices));

  function update() {
    const o = data.overview;
    running.checked = data.running;
    receipts.checked = data.receipts;
    sync(links, data.links.length ? data.links : [null], l => l?.kind || 'none', l => l?.state, l => h('li', null,
      l ? [h('strong', null, `${t(`link.${l.kind}`)}: `), t(`link.${l.state}`)] : t('net.noLinks')));
    const rows = [
      ['net.encounters', o.encounters],
      ['net.last', o.last_encounter === null ? t('net.never') : time(o.last_encounter)],
      ['net.carried', o.carried],
      me && ['net.travelling', o.travelling],
      me && ['net.held', o.held_back],
      ['net.memory', size(o.bytes)],
      ['net.capacity', o.capacity],
    ].filter(Boolean);
    sync(numbers, rows, r => r[0], r => r[1], ([key, value]) =>
      h('div', null, h('dt', null, t(key)), h('dd', null, typeof value === 'number' ? new Intl.NumberFormat(document.documentElement.lang).format(value) : value)));
    text(about, t('net.about', { version: data.version }));
    sync(notices, data.notices, n => n[0], n => n[1], ([component, licence]) => h('li', null, `${component}: ${licence}`));
  }

  return { node, update };
}

window.addEventListener('hashchange', () => {
  const hash = location.hash.slice(1);
  if (hash && !hash.startsWith('/')) { start(); return; }
  render();
});
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && screen === 'main') refresh(); });

start();
