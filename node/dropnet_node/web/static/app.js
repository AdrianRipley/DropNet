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

const ICONS = {
  chats: 'M1 4Q1 2 4 2H14Q17 2 17 5V10Q17 13 14 13H8L3 17V13Q1 13 1 11Z',
  contacts: 'M5.5 2a3 3 0 1 1 0 6a3 3 0 1 1 0-6 M1 16V14Q1 11 5.5 11Q10 11 10 14V16 M12 3a2.5 2.5 0 0 1 0 5 M13 11Q17 11 17 15V16',
  network: 'M4 5a2 2 0 1 1 0 4a2 2 0 1 1 0-4 M14 2a2 2 0 1 1 0 4a2 2 0 1 1 0-4 M11 12a2 2 0 1 1 0 4a2 2 0 1 1 0-4 M6 6L12 4.5 M5 9L9.5 13 M12 12L14 6',
  back: 'M12 2 L5 9 12 16',
  next: 'M6 3l6 6-6 6',
  plus: 'M2 9h14 M9 2v14',
  info: 'M9 1a8 8 0 1 1 0 16a8 8 0 1 1 0-16 M9 8v5 M9 5h.01',
  more: 'M3 9h.1 M9 9h.1 M15 9h.1',
  waiting: 'M9 1a8 8 0 1 1 0 16a8 8 0 1 1 0-16 M9 4.5V9l3.6 2.2',
  travelling: 'M5 12H3Q1 12 1 10V3Q1 1 3 1H10Q12 1 12 3V5 M6 8Q6 6 8 6H15Q17 6 17 8V15Q17 17 15 17H8Q6 17 6 15Z',
  received: 'M1 4Q1 3 2 3H16Q17 3 17 4V14Q17 15 16 15H2Q1 15 1 14Z M2 4l7 6 7-6',
  expired: 'M3 1.5h12 M3 16.5h12 M4 2Q4 7 9 9Q14 11 14 16 M14 2Q14 7 9 9Q4 11 4 16 M7 14h4',
  cancelled: 'M9 1a8 8 0 1 1 0 16a8 8 0 1 1 0-16 M6 6l6 6 M6 12l6-6',
  delivered: 'M9,0a9,9 0,1 1,0 18a9,9 0,1 1,0 -18Z M3.636,8.364L7,11.727L14.364,4.364A0.9,0.9 0,0 1,15.636 5.636L7.636,13.636A0.9,0.9 0,0 1,6.364 13.636L2.364,9.636A0.9,0.9 0,0 1,3.636 8.364Z',
  verified: 'M9 1L12 2.5L15 3L15.5 6L17 9L15.5 12L15 15L12 15.5L9 17L6 15.5L3 15L2.5 12L1 9L2.5 6L3 3L6 2.5Z M5.5 9L8 11.5L12.5 6.5',
  key_changed: 'M8 2Q9 .3 10 2L17 14Q18 16 16 16H2Q0 16 1 14Z M9 6v4 M9 13h.05',
  pending: 'M9 1a8 8 0 1 1 0 16a8 8 0 1 1 0-16 M6 6A3 2.7 0 1 1 10 8.6Q9 9 9 10.5 M9 13.5h.05',
  edit: 'M3 11L13 1L17 5L7 15L2 16Z M11 3L15 7',
  bin: 'M2 4H16 M7 1H11 M4 5L5 17H13L14 5 M9 8V13',
  stop: 'M9 1a8 8 0 1 1 0 16a8 8 0 1 1 0-16 M6 6H12V12H6Z',
  copy: 'M6 3H3V17H15V3H12 M6 1H12V5H6Z M6 9H12 M6 13H10',
  compose: 'M8 3H3Q1 3 1 5V15Q1 17 3 17H13Q15 17 15 15V10 M6 9L14 1L17 4L9 12L5 13Z',
  invalid: 'M9 1a8 8 0 1 1 0 16a8 8 0 1 1 0-16 M9 5V10 M9 13H9.05',
  qr: 'M1 1h6v6H1Z M11 1h6v6h-6Z M1 11h6v6H1Z M11 11h2v2h4v4 M11 16v1',
  encounter: 'M2 1H8V14H2Z M11 4H17V17H11Z M5 11H5.1 M14 14H14.1',
  carried: 'M2 6H16L17 16H1Z M6 6V4A3 3 0 0 1 12 4V6 M2 7L9 12L16 7',
  storage: 'M2 7L4 2H14L16 7V16H2Z M2 9H16 M5 12.5H5.1 M9 12.5H13',
  file: 'M3 1H11L15 5V17H3Z M10 1v5H15 M6 10H12 M6 13H10',
  report: 'M2 2V16H17 M6 12V9 M10.5 12V3 M15 12V6',
  about: 'M258 256A98 98 0 1 1 62 256A98 98 0 1 1 258 256ZM224 256A64 64 0 1 0 96 256A64 64 0 1 0 224 256Z M388 256A58 58 0 1 1 272 256A58 58 0 1 1 388 256ZM354 256A24 24 0 1 0 306 256A24 24 0 1 0 354 256Z M462 256A30 30 0 1 1 402 256A30 30 0 1 1 462 256Z',
};

function vector(tag, attributes) {
  const part = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [name, value] of Object.entries(attributes)) part.setAttribute(name, value);
  return part;
}

function drawing(viewBox, kind) {
  return vector('svg', { viewBox, class: kind, 'aria-hidden': 'true', focusable: 'false' });
}

function icon(name) {
  const svg = drawing(name === 'about' ? '56 56 400 400' : '0 0 18 18', 'sign');
  const paint = name === 'delivered' || name === 'about'
    ? { fill: 'currentColor', 'fill-rule': 'evenodd' }
    : { fill: 'none', stroke: 'currentColor', 'stroke-width': name === 'more' ? 2.7 : 1.8,
      'stroke-linecap': 'round', 'stroke-linejoin': 'round' };
  svg.append(vector('path', { d: ICONS[name], ...paint }));
  return svg;
}

// Still drops on a triangular grid that fades into the page. Group dots by diameter to keep the SVG small.
function rain(scene) {
  const [height, drops] = {
    intro: [444, [[1022, 510, 338, 37, .74], [258, 204, 127, 53, 1], [631, 98, 36, 35, 1, true]]],
    start: [324, [[-70, 405, 314, 45, .8], [720, 184, 121, 55, 1, true], [330, 79, 6, 40, 1, true]]],
    chats: [492, [[957, -100, 345, 46, .7], [330, 300, 155, 60, 1], [730, 435, 30, 51, 1, true]]],
    thread: [576, [[1024, 546, 320, 50, .78], [568, 207, 146, 52, 1, true], [149, 290, 8, 42, 1, true]]],
  }[scene];
  const margin = 70, tall = height + 2 * margin;
  const svg = drawing(`0 ${-margin} 1080 ${tall}`, 'rain');
  const pitch = 9.35, step = pitch * Math.sqrt(3) / 2;
  const cols = Math.round(1080 / pitch), rows = Math.round(tall / step);
  const fade = share => { const t = Math.min(1, Math.max(0, share)); return t * t * (3 - 2 * t); };
  const paths = new Map();
  for (let j = 0; j < rows; j++) {
    const y = (height - (rows - 1) * step) / 2 + j * step;
    const edge = fade((y + margin) / 130) * fade((height + margin - y) / 130);
    for (let i = 0; i < cols; i++) {
      const x = (1080 - (cols - .5) * pitch) / 2 + (i + .5 * (j % 2)) * pitch;
      let power = 0, warm = false, near = Infinity;
      for (const [cx, cy, radius, span, gain, apricot] of drops) {
        const distance = Math.abs(Math.hypot(x - cx, y - cy) - radius);
        near = Math.min(near, distance);
        if (distance >= span) continue;
        const weight = gain * Math.cos(distance / span * Math.PI / 2) ** 2;
        if (weight > power) {
          power = weight;
          warm = apricot && weight > .052;
        }
      }
      const halo = Math.max(0, 1 - near / 170) ** 2;
      const width = Math.round(4 * pitch * (.19 * halo + .755 * power) * edge * fade(Math.min(x, 1080 - x) / 200)) / 4;
      if (width) {
        const key = warm ? -width : width;
        paths.set(key, (paths.get(key) || '') + `M${Math.round(x)} ${Math.round(y)}h0`);
      }
    }
  }
  for (const [width, d] of paths) {
    svg.append(vector('path', { d, class: width < 0 ? 'warm' : '', stroke: 'currentColor',
      'stroke-linecap': 'round', 'stroke-width': Math.abs(width) }));
  }
  return svg;
}

const signature = () => document.getElementById('signature').content.cloneNode(true);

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

function day(ms) {
  const date = new Date(ms);
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  const locale = document.documentElement.lang;
  const offset = date.toDateString() === today.toDateString() ? 0
    : date.toDateString() === yesterday.toDateString() ? -1 : null;
  if (offset === null) return date.toLocaleDateString(locale, { dateStyle: 'medium' });
  const label = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(offset, 'day');
  return label[0].toLocaleUpperCase(locale) + label.slice(1);
}

function size(bytes) {
  const units = ['B', 'kB', 'MB', 'GB'];
  let at = 0;
  while (bytes >= 1000 && at < units.length - 1) { bytes /= 1000; at++; }
  return `${new Intl.NumberFormat(document.documentElement.lang, { maximumFractionDigits: 1 }).format(bytes)} ${units[at]}`;
}

function messageState(message) {
  const [word, count] = t(`state.${message.state}`, { n: message.takenBy }).split(' · ');
  return h('span', { class: 'state' },
    h('span', { class: 'tag' }, icon(message.state), word + (count ? ' ·' : '')),
    count && h('span', { class: 'count' }, ' ', count),
    message.mine && message.priorCode !== false &&
      h('span', null, t(message.priorCode ? 'msg.earlier' : 'msg.unknown')));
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
    signature(), heading(t(title)), lines.map(line => h('p', null, t(line))))));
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
  const choose = on => act('running', { on });
  show('intro', h('main', { class: 'center' }, h('div', { class: 'card' },
    signature(), rain('intro'), h('h1', null, t('intro.title')),
    h('p', null, t('intro.what')),
    h('p', null, t('intro.not')),
    h('p', null, t(data.identity ? 'intro.part' : 'intro.partCarrier')),
    h('p', null, t('intro.stop')),
    h('div', { class: 'actions' },
      h('button', { class: 'primary', onclick: () => choose(true) }, t('intro.start')),
      h('button', { onclick: () => choose(false) }, t('intro.later'))))));
}

function frame() {
  const link = name => h('a', { href: `#/${name}`, 'data-section': name }, icon(name),
    h('span', null, t(`nav.${name}`)), name === 'chats' && h('span', { class: 'badge', hidden: true }));
  const skip = h('a', { class: 'skip button', href: '#main', onclick: event => { event.preventDefault(); document.getElementById('main').focus(); } }, t('app.skip'));
  show('main', h('div', { class: 'shell' },
    skip,
    h('nav', { 'aria-label': t('app.sections') }, signature(), (data.identity ? ['chats', 'contacts', 'network'] : ['network']).map(link)),
    h('div', { class: 'body' }, h('div', { id: 'banners', role: 'status' }), h('main', { id: 'main', tabindex: '-1' }))));
  app.firstChild.dataset.identity = data.identity ? '1' : '';
}

function banners() {
  const list = [];
  if (offline) list.push(['app.offline']);
  if (!data.running) list.push(['banner.off', 'network']);
  if (data.clockWaiting) list.push(['banner.clockWaiting']);
  else if (data.running) {
    const bt = data.links.find(link => link.kind === 'bluetooth');
    const working = data.links.some(link => ['on', 'incoming_only', 'scan_only'].includes(link.state));
    if (bt?.state === 'off') list.push(['banner.bluetoothOff', 'network']);
    else if (bt?.state === 'denied') list.push(['banner.bluetoothDenied', 'network']);
    else if (bt?.state === 'no_adapter') list.push(['banner.noAdapter', 'network']);
    else if (!working) list.push(['banner.noLink', 'network']);
    else if (data.overview.encounters === 0 && data.overview.travelling) list.push(['banner.noMeeting', 'network']);
    if (data.privacyWarning && bt && ['on', 'incoming_only', 'scan_only'].includes(bt.state))
      list.push([data.privacyWarning]);
  }
  if (data.identity && data.overview.held_back) list.push(['banner.held', 'contacts', data.overview.held_back]);
  if (data.overview.clock_suspect) list.push(['banner.clock']);
  const here = route().name;
  sync(document.getElementById('banners'), list, item => item[0], item => [here, item], ([key, target, n]) =>
    h('p', { class: 'banner' }, icon('invalid'), h('span', null, t(key, { n })),
      target && target !== here && h('a', { href: `#/${target}` }, t(target === 'network' ? 'banner.network' : 'nav.contacts'))));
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
  if (data.welcome) { if (screen !== 'intro') intro(); return; }
  const leavingIntro = screen === 'intro';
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
    if (moved || leavingIntro) main.querySelector('h1')?.focus();
  } else {
    view.update(where);
  }
}

const heading = (label, props) => h('h1', { tabindex: '-1', ...props }, label);
const flashBox = () => flash && h('p', { class: 'card flash' }, flash);
const tag = c => h('span', { class: `tag ${c.state}` }, icon(c.state), t(`contact.${c.state}`));
const initial = c => [...(c.name || '?')][0].toUpperCase();
const avatar = c => h('span', { class: 'avatar', 'aria-hidden': 'true' }, initial(c));

// Chats: the list, and beside or instead of it the open conversation

function chatsView() {
  const rows = h('ul', { class: 'rows' });
  const empty = h('div', { class: 'empty' });
  const list = h('section', { class: 'list' },
    h('header', null, heading(t('chats.title')), h('a', { class: 'button', href: '#/add' }, icon('plus'), t('chats.add'))),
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
    c.state === 'key_changed' ? tag(c)
      : h('span', { class: 'preview', dir: 'auto' }, chat.last.mine ? t('chats.you', { text: body }) : body),
    chat.last.mine && c.state !== 'key_changed' && messageState(chat.last),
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
      panel.replaceChildren(...(open ? open.nodes : [
        h('div', { class: 'pick' }, rain('chats'), h('p', null, t('chats.pick')))]));
      if (open) requestAnimationFrame(open.focus);
    }
    const chats = data.chats.filter(chat => contact(chat.contact));
    const today = new Date().toDateString();
    sync(rows, chats, chat => chat.contact, chat => [chat, contact(chat.contact), id === chat.contact, today], row);
    empty.hidden = chats.length > 0;
    const verified = data.contacts.filter(c => c.state === 'verified');
    sync(empty, chats.length ? [] : [verified.length], () => 'empty', () => verified.map(c => [c.id, c.name]), () =>
      h('div', null, rain(verified.length ? 'chats' : 'start'), h('h2', null, t('chats.emptyTitle')),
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
  const disc = avatar({ name: '' });
  const head = h('header', { class: 'chathead' },
    h('a', { class: 'button quiet back', href: '#/chats', 'aria-label': t('app.back') }, icon('back')), disc,
    h('div', { class: 'who' }, name, status),
    h('a', { class: 'button quiet details', href: `#/contact/${id}`, 'aria-label': t('chat.details') },
      icon('info'), h('span', null, t('chat.details'))));
  const older = h('button', { class: 'quiet', hidden: true, onclick: () => {
    limit = Math.min(limit + PAGE, data.maxMessages);
    load();
  } }, t('chat.older'));
  const none = h('div', { class: 'empty', hidden: true }, t('chat.none'));
  const unreadOlder = h('p', { class: 'note', hidden: true }, t('chat.unreadOlder'));
  const list = h('ol', { class: 'messages', 'aria-label': t('chat.messages') });
  const failed = h('p', { role: 'alert', hidden: true }, t('app.failed'));
  const scroll = h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': t('chat.messages') },
    failed, unreadOlder, older, none, list,
    h('details', { class: 'legend' }, h('summary', null, icon('next'), t('chat.legendTitle')), h('p', null, t('chat.legend'))));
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
  const several = h('button', { type: 'button', onclick: chooseRecipients }, t('chat.several'));
  const form = h('form', {
    onsubmit: event => { event.preventDefault(); send(); },
  }, inputLabel, input, left,
  h('div', { class: 'actions' }, h('label', { for: 'days' }, t('chat.days'), days), sendButton),
  several, h('p', { class: 'small muted sr', id: 'hint' }, t('chat.hint')));
  input.setAttribute('aria-describedby', 'hint space');

  function chooseRecipients() {
    const people = [contact(id), ...data.contacts.filter(c => c.id !== id && c.state === 'verified')];
    const boxes = people.map((c, i) => h('input', { type: 'checkbox', checked: !i, disabled: !i, onchange: countSelected }));
    const accept = h('button', { class: 'primary', onclick: () => {
      dialog.close();
      send(people.filter((c, i) => boxes[i].checked).map(c => ({ contact: c.id, key: c.code })));
    } });
    function countSelected() {
      const n = boxes.filter(box => box.checked).length;
      boxes.forEach((box, i) => { box.disabled = !i || (!box.checked && n >= data.maxRecipients); });
      accept.disabled = n < 2;
      text(accept, t('chat.separate', { n }));
    }
    const dialog = h('dialog', { 'aria-labelledby': 'people', onclose: () => dialog.remove() },
      h('h2', { id: 'people' }, t('chat.several')),
      h('p', null, t('chat.private')),
      people.map((c, i) => h('label', { class: 'check' }, boxes[i], h('bdi', null, c.name))),
      h('div', { class: 'actions' }, h('button', { onclick: () => dialog.close() }, t('app.cancel')), accept));
    countSelected();
    document.body.append(dialog);
    dialog.showModal();
  }

  async function send(contacts) {
    const sent = input.value;
    if (sendButton.disabled) return;
    sendButton.disabled = true;
    const answer = contacts
      ? await act('sendmany', { contacts, text: trimmed(), days: Number(days.value) })
      : await act('send', { contact: id, key: shownCode, text: trimmed(), days: Number(days.value) });
    sendButton.disabled = false;
    if (answer) {
      if (contacts && answer.result === 'saved') say(t('chat.saved', { n: contacts.length }));
      else say(t(`send.${answer.result}`), answer.result !== 'saved');
      if (answer.result === 'saved') {
        if (input.value === sent) { input.value = ''; drafts.delete(id); count(); }
        scroll.scrollTop = scroll.scrollHeight;
      }
    }
    input.focus();
  }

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

  function item({ message, newDay }) {
    const onWay = message.state === 'waiting' || message.state === 'travelling';
    const open = actionsFor === message.id;
    const button = (focus, key, run, danger) =>
      h('button', { class: danger ? 'danger' : '', 'data-focus': focus, onclick: run },
        icon({ copy: 'copy', delete: 'bin', cancel: 'stop' }[focus]), t(key));
    return h('li', { class: message.mine ? 'mine' : '' },
      newDay && h('div', { class: 'day' }, day(message.time)),
      h('div', { class: 'line' },
        h('p', { class: message.unsupported ? 'bubble unsupported' : 'bubble', dir: 'auto' },
          message.unsupported ? t('msg.unsupported') : message.text),
        h('div', { class: 'meta' },
          h('span', { class: 'when' }, new Date(message.time).toLocaleTimeString(document.documentElement.lang,
            { hour: '2-digit', minute: '2-digit' }), ' ·'),
          messageState(message)),
        h('button', {
          class: 'quiet', 'data-focus': 'more', 'aria-expanded': String(open), 'aria-label': t('chat.actions'),
          onclick: () => { actionsFor = open ? null : message.id; draw(); },
        }, icon('more'))),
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
    const items = shown.map((message, i) => ({
      message, newDay: !i || new Date(message.time).toDateString() !== new Date(shown[i - 1].time).toDateString(),
    }));
    sync(list, items, item => item.message.id, item => [item, actionsFor === item.message.id, today], item);
    older.hidden = shown.length < limit || limit >= data.maxMessages;
    none.hidden = shown.length > 0;
    if (!none.hidden && !none.children.length) none.prepend(rain('thread'));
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
      disc.hidden = status.hidden = true;
      shown = [];
      list.replaceChildren();
      older.hidden = unreadOlder.hidden = true;
      composer.replaceChildren();
      return;
    }
    text(name, c.name);
    text(disc, initial(c));
    disc.hidden = status.hidden = false;
    text(inputLabel, t('chat.input', { name: c.name }));
    several.hidden = !data.contacts.some(other => other.id !== id && other.state === 'verified');
    if (mode !== c.state) {
      mode = c.state;
      status.className = `tag ${c.state}`;
      status.replaceChildren(icon(c.state), t(`contact.${c.state}`));
      composer.replaceChildren(c.state === 'verified' ? form :
        h('div', { class: c.state === 'pending' ? 'blocked' : 'blocked changed' },
          h('p', { class: 'note' }, icon(c.state), t(c.state === 'pending' ? 'chat.pending' : 'chat.keyChanged')),
          h('a', { class: 'button primary', href: `#/contact/${id}` }, t('chat.verify'))));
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
    icon(no ? 'pending' : 'invalid'), h('h2', { id: 'ask' }, t(title, values)),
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
  const rows = h('ul', { class: 'rows' });
  const none = h('div', { class: 'empty' }, t('contacts.none'));
  const me = data.identity;
  const node = h('div', { class: 'page' }, h('div', { class: 'contacts' },
    heading(t('contacts.title')),
    h('section', { 'aria-labelledby': 'mine' },
      h('h2', { id: 'mine' }, icon('qr'), t('contacts.mine')),
      h('p', { class: 'muted' }, t('contacts.mineText')),
      data.qr ? h('img', { class: 'qr', src: `${base}code.svg`, alt: t('contacts.qr') }) : h('p', null, t('contacts.noQr')),
      h('p', { class: 'small muted' }, t('contacts.codeLabel')),
      h('p', { class: 'code' }, me.code),
      h('p', null, h('button', { onclick: () => copy(me.code) }, icon('copy'), t('contacts.copyCode'))),
      h('h2', null, t('contacts.myNumber')),
      h('p', { class: 'muted' }, t('contacts.myNumberText')),
      safetyNumber(me.number)),
    h('section', { class: 'people' },
      h('header', null, h('h2', null, t('contacts.list')),
        h('a', { class: 'button primary', href: '#/add' }, icon('plus'), t('add.title'))),
      none, rows)));
  return {
    node,
    update() {
      none.hidden = data.contacts.length > 0;
      if (!none.hidden && !none.children.length) none.prepend(rain('chats'));
      rows.hidden = data.contacts.length === 0;
      sync(rows, data.contacts, c => c.id, c => [c.name, c.state], c => h('li', null,
        h('a', { class: 'row', href: `#/contact/${c.id}`, 'data-focus': 'open' },
          avatar(c), h('span', { class: 'name', dir: 'auto' }, c.name), tag(c))));
    },
  };
}

function backToContacts() {
  return h('a', { class: 'button quiet', href: '#/contacts' }, icon('back'), t('contacts.title'));
}

function addView() {
  const name = h('input', { id: 'name', type: 'text', maxlength: '40', autocomplete: 'off', required: true });
  const code = h('textarea', { id: 'code', rows: '3', autocomplete: 'off', spellcheck: 'false', required: true });
  const result = h('p', { class: 'card flash', role: 'alert', hidden: true });
  const node = h('div', { class: 'page' },
    h('header', null, heading(t('add.title')), backToContacts()),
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
    // The same changed code again: it is saved, and it still waits for confirmation.
    const blocked = answer.result === 'unchanged' && contact(answer.contact)?.state === 'key_changed';
    const message = t(blocked ? 'add.key_changed' : `add.${answer.result}`);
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
  const box = h('div', { class: 'comparison' });
  const title = heading('', { dir: 'auto' });
  const status = h('div');
  const node = h('div', { class: 'page contact' },
    h('header', null, title, status, backToContacts()), flashBox(), box);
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
      changed && h('section', { class: 'changed' }, icon('key_changed'),
        h('div', null, h('h2', null, t('detail.changedTitle')), h('p', null, t('detail.changedText', { name: c.name })),
          h('button', { onclick: () => confirm('detail.stop', 'detail.stopText', 'detail.stop', async () => {
            const answer = await act('cancelall', { contact: id, key: c.code });
            if (answer) say(t(answer.ok ? 'detail.stopped' : 'detail.verifyFailed', answer));
          }) }, t('detail.stop')))),
      h('section', null,
        verified && h('p', null, h('a', { class: 'button primary', href: `#/chat/${id}` }, icon('compose'), t('detail.write'))),
        h('h2', null, t('detail.number', { name: c.name })),
        moved && h('p', { role: 'alert' }, h('strong', null, t('detail.moved'))),
        h('p', { class: 'muted' }, verified ? t('detail.verifiedText') : t('detail.compare', { name: c.name })),
        safetyNumber(c.number),
        !verified && h('p', { class: 'muted' }, t('detail.compareMine', { name: c.name })),
        !verified && verification(c)),
      h('form', {
        class: 'rename',
        onsubmit: async event => {
          event.preventDefault();
          const answer = await act('rename', { contact: id, name: rename.value });
          if (answer) say(t(['added', 'unchanged', 'replaced'].includes(answer.result) ? 'detail.renamed' : `add.${answer.result}`));
        },
      },
      h('div', { class: 'field' }, h('label', { for: 'rename' }, t('detail.rename')), rename),
      h('div', { class: 'actions' },
        h('button', { type: 'submit' }, icon('edit'), t('detail.save')),
        h('button', {
          class: 'danger', type: 'button',
          onclick: () => confirm('detail.removeTitle', 'detail.removeText', 'detail.remove', async () => {
            if (await act('remove', { contact: id })) location.hash = '#/contacts';
          }, { name: c.name }),
        }, icon('bin'), t('detail.remove')))),
    ].flat().filter(Boolean);
  }

  return {
    node,
    update() {
      const c = contact(id);
      if (!c) {
        text(title, t('chat.gone'));
        status.replaceChildren();
        box.replaceChildren();
        built = null;
        return;
      }
      text(title, c.name);
      const signature = JSON.stringify([c.code, c.state, c.name]);
      if (signature === built?.signature) return;
      moved = built !== null && built.code !== c.code;
      built = { signature, code: c.code };
      status.replaceChildren(tag(c));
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
  const fonts = h('ul', { class: 'licences' }, ['Rethink Sans', 'Spline Sans Mono'].map(name =>
    h('li', null, h('a', { href: `/OFL-${name.replaceAll(' ', '')}.txt`, target: '_blank', rel: 'noopener' },
      `${name} · SIL OFL 1.1`))));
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
  const files = card('net.files', h('p', { class: 'muted' }, t('net.filesText')),
    h('p', null, h('a', { class: 'button', href: `${base}export.dropnet`, download: 'messages.dropnet' }, icon('file'), t('net.export'))),
    h('label', { for: 'import' }, t('net.import')), file, result);
  const node = h('div', { class: 'page network' },
    heading(t('net.title')),
    !me && h('p', { class: 'card' }, t('intro.partCarrier')),
    card('net.part', h('label', { class: 'check' }, running, h('span', null, t('net.running'))),
      h('p', { class: 'muted small' }, t('intro.stop'))),
    card('net.links', links),
    card('net.numbers', numbers),
    me && card('net.receiptsTitle',
      h('label', { class: 'check' }, receipts, h('span', null, t('net.receipts'))),
      h('p', { class: 'muted small' }, t('net.receiptsText'))),
    files,
    card('net.report', h('p', { class: 'muted' }, t('net.reportText')),
      h('p', null, h('button', { onclick: makeReport }, icon('report'), t('net.reportMake'))), report, reportActions),
    card('net.program',
      h('div', { class: 'field' }, h('label', { for: 'language' }, t('net.language')), language),
      h('p', { class: 'muted small' }, t('net.lockText')),
      h('div', { class: 'actions' },
        h('button', { onclick: lock }, t('net.lock')),
        h('button', { onclick: quit }, t('net.quit')),
        h('button', { class: 'danger', onclick: erase }, icon('bin'), t('net.erase')))),
    h('details', { class: 'card' }, h('summary', null, icon('about'), t('net.licences')), about, notices, fonts));

  function update() {
    const o = data.overview;
    running.checked = data.running;
    files.hidden = data.clockWaiting;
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
    const signs = { 'net.encounters': 'encounter', 'net.carried': 'carried', 'net.memory': 'storage' };
    sync(numbers, rows, r => r[0], r => r[1], ([key, value]) =>
      h('div', null, h('dt', null, signs[key] && icon(signs[key]), t(key)),
        h('dd', null, typeof value === 'number' ? new Intl.NumberFormat(document.documentElement.lang).format(value) : value)));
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
