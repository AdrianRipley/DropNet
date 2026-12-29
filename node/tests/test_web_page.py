# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the static page that can be checked without a browser."""
import importlib.metadata
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import dropnet_node.web
from dropnet_node.api import AddResult, ContactState, LinkKind, MessageState, SendResult

STATIC = Path(dropnet_node.web.__file__).parent / 'static'
HTML, SCRIPT, STYLE = ((STATIC / name).read_text('utf-8') for name in ('index.html', 'app.js', 'style.css'))
STRINGS = json.loads((STATIC / 'strings.json').read_text('utf-8'))
LINK_STATES = ('off', 'on', 'scan_only', 'incoming_only', 'no_roles', 'no_adapter', 'denied', 'unsupported', 'unavailable', 'failed')


class Markup(unittest.TestCase):
    def test_no_inline_code_or_outside_resources(self):
        for script in re.findall(r'<script\b([^>]*)>(.*?)</script>', HTML, re.S):
            self.assertIn('src="/', script[0])
            self.assertEqual('', script[1].strip())
        self.assertIsNone(re.search(r'<style\b|\sstyle=|\son[a-z]+=|javascript:', HTML))
        self.assertIsNone(re.search(r'(src|href)="(?!/)', HTML))
        self.assertNotIn('//', STYLE.replace('/*', '').replace('*/', ''))
        self.assertNotIn('@import', STYLE)
        self.assertEqual(['http://www.w3.org/2000/svg'], re.findall(r'https?://[^\'"`\s)]+', SCRIPT))

    def test_texts_of_others_never_become_markup(self):
        self.assertIsNone(re.search(r'innerHTML|outerHTML|insertAdjacent|document\.write|\beval\(|new Function|'
                                    r'createContextualFragment|DOMParser|srcdoc', SCRIPT))

    def test_the_ticket_leaves_the_address_bar_before_it_is_used(self):
        start = SCRIPT[SCRIPT.index('async function start()'):]
        self.assertLess(start.index('history.replaceState'), start.index('await login(hash)'))

    def test_the_page_knows_nothing_of_the_secret_of_the_terminal(self):
        self.assertNotIn('secret', SCRIPT + HTML)
        self.assertIn('JSON.stringify({ ticket })', SCRIPT)

    def test_a_refused_address_is_explained(self):
        start = SCRIPT.split('async function start() {')[1].split('\n}')[0]
        self.assertIn('refused = !await login(hash);', start)
        self.assertIn('if (!base) { gate(refused); return; }', start)
        self.assertIn("if (refused) say(t('gate.stillOpen'))", start)
        self.assertIn("else if (refused && screen === 'gate') gate(true)", start)
        self.assertLess(start.index('await refresh()'), start.index("say(t('gate.stillOpen'))"))
        self.assertIn("if (used) notice('gate', 'gate.title', 'gate.used', 'gate.usedWho')", SCRIPT)
        for lang, other in (('it', 'un altro programma o un\'altra persona'), ('en', 'another program or another person'),
                            ('fr', 'un autre programme ou une autre personne'), ('es', 'otro programa u otra persona'),
                            ('de', 'ein anderes Programm oder eine andere Person'), ('pt', 'outro programa ou outra pessoa')):
            self.assertIn('dropnet open', STRINGS[lang]['gate.used'])
            self.assertIn(other, STRINGS[lang]['gate.usedWho'])
            self.assertIn(STRINGS[lang]['net.lock'], STRINGS[lang]['gate.usedWho'])
        self.assertIn("act('lock', {})", SCRIPT)

    def test_a_ticket_pasted_in_an_open_tab_starts_login(self):
        changed = SCRIPT.split("window.addEventListener('hashchange', () => {")[1].split('\n}')[0]
        self.assertIn('const hash = location.hash.slice(1)', changed)
        self.assertIn("if (hash && !hash.startsWith('/')) { start(); return; }", changed)

    def test_a_file_goes_as_it_is(self):
        self.assertIn("'Content-Type': 'application/octet-stream' }, body }", SCRIPT)
        self.assertIn("act('import', chosen)", SCRIPT)
        self.assertIsNone(re.search(r'FileReader|readAsDataURL|arrayBuffer|btoa', SCRIPT))

    def test_what_stays_out_of_an_import_is_said(self):
        self.assertIn("answer.refused ? t('net.partial', answer) : ''", SCRIPT)
        for lang, again in (('it', 'importa di nuovo lo stesso file'), ('en', 'import the same file again'),
                            ('fr', 'importe à nouveau le même fichier'), ('es', 'vuelve a importar el mismo archivo'),
                            ('de', 'Importiere dieselbe Datei erneut'), ('pt', 'volta a importar o mesmo ficheiro')):
            self.assertIn('{refused}', STRINGS[lang]['net.partial'])
            self.assertIn(again, STRINGS[lang]['net.partial'])
            self.assertNotIn('{refused}', STRINGS[lang]['net.imported'])

    def test_read_is_asked_only_for_what_is_shown(self):
        self.assertIn('limit >= data.maxMessages', SCRIPT)
        self.assertIn("act('send', { contact: id, key:", SCRIPT)
        self.assertIn('drafts.clear()', SCRIPT.split('function gate(used)')[1].split('function intro()')[0])
        self.assertIn('answer.limited', SCRIPT)
        self.assertEqual(1, SCRIPT.count("act('read'"))
        self.assertIn('const asked = { contact: id, shown: limit, last: shown[shown.length - 1].id };', SCRIPT)
        self.assertIn('asked.highest = Math.max(...shown.map(message => message.id))', SCRIPT)
        self.assertIn('if (!unread || further ||', SCRIPT)
        self.assertIn('unreadOlder.hidden = !further', SCRIPT)

    def test_a_name_that_exists_is_asked_about(self):
        self.assertIn("if (answer.result === 'same_name')", SCRIPT)
        self.assertIn("confirm('same.title', 'same.text', 'same.yes', () => { yes = true; add(answer.contact); }", SCRIPT)
        self.assertNotIn('code.value.trim()', SCRIPT)  # the node alone decides what may surround a code
        self.assertIn('`add.${answer.result}`));', SCRIPT)  # a name that is taken is said as such

    def test_a_contact_is_confirmed_explicitly(self):
        self.assertIn("class: 'primary', disabled: true", SCRIPT)
        self.assertIn('button.disabled = !check.checked', SCRIPT)
        self.assertIn("act('verify', { contact: id, key: shownCode })", SCRIPT)

    def test_arrivals_are_announced(self):
        self.assertRegex(HTML, r'aria-live="polite"')
        self.assertIn("say(t('app.newFrom'", SCRIPT)


class Words(unittest.TestCase):
    def test_all_outgoing_states_are_explained(self):
        for lang, words in STRINGS.items():
            with self.subTest(lang=lang):
                for state in ('waiting', 'travelling', 'delivered', 'expired', 'cancelled'):
                    self.assertIn(words['state.' + state].split(' · ')[0], words['chat.legend'])
                self.assertIn('dropnet open', words['app.offline'])
                self.assertIn('{n}', words['state.travelling'])
                self.assertIn('{n}', words['banner.held'])
                self.assertNotEqual(words['banner.privacyOff'], words['banner.privacyUnknown'])
        self.assertNotIn('never', STRINGS['en']['net.receiptsText'])
        self.assertNotIn('messages stay on hold', STRINGS['en']['detail.changedText'])

    def test_all_languages_say_the_same_things(self):
        self.assertEqual(set(STRINGS), {'en', 'it', 'fr', 'es', 'de', 'pt'})
        for lang, words in STRINGS.items():
            with self.subTest(lang=lang):
                self.assertEqual(words.keys(), STRINGS['en'].keys())
                for key, value in words.items():
                    self.assertTrue(value.strip(), key)
                    self.assertEqual(sorted(re.findall(r'\{\w+\}', STRINGS['en'][key])),
                                     sorted(re.findall(r'\{\w+\}', value)), key)

    def test_every_catalogue_can_be_selected(self):
        menu = re.search(r'const languages = \{([^}]+)\}', SCRIPT).group(1)
        self.assertEqual(set(re.findall(r"(\w+): '[^']+'", menu)), set(STRINGS))
        self.assertIn('...Object.entries(languages)', SCRIPT)

    def test_every_answer_and_state_has_words(self):
        wanted = [f'{prefix}.{value.value}' for prefix, values in (
            ('add', AddResult), ('send', SendResult), ('state', MessageState), ('contact', ContactState),
            ('link', LinkKind)) for value in values]
        wanted += [f'link.{state}' for state in LINK_STATES]
        wanted += [f'chat.days.{days}' for days in (1, 3, 7)]
        wanted += [f'nav.{name}' for name in ('chats', 'contacts', 'network')]
        wanted += re.findall(r"""\bt\('([\w.]+)'""", SCRIPT)
        wanted += re.findall(r"""'((?:net|chat|detail|gate|stopped|banner|same)\.\w+)'""", SCRIPT)
        for key in wanted:
            self.assertIn(key, STRINGS['en'])

    def test_italian_does_not_assign_a_gender_to_who_reads(self):
        for key, value in STRINGS['it'].items():
            self.assertIsNone(re.search(r'\b(benvenut[oa]|sei (pront|sicur|stat|conness|registrat|collegat)[oa])\b',
                                        value, re.I), key)

    def test_the_limits_of_a_test_version_are_said_at_the_start(self):
        for lang, word in (('it', 'emergenze'), ('en', 'emergencies'), ('fr', 'urgence'), ('es', 'emergencias'),
                           ('de', 'Notfälle'), ('pt', 'emergências')):
            self.assertIn(word, STRINGS[lang]['intro.not'])

    def test_the_common_words_of_all_versions(self):
        """The table of docs/ARCHITECTURE.md, section 7."""
        delivered = ("È arrivato sul dispositivo dell'altra persona. Non vuol dire che sia stato letto.",
                     'It reached the other person\'s device. That does not mean it has been read.')
        cancelled = ('Chiede ai dispositivi che lo trasportano di scartarlo. Può essere già arrivato.',
                     'Asks the devices that carry it to discard it. It may have arrived already.')
        clock = ("Alcuni dispositivi vicini hanno un'ora diversa. Se quella di questo dispositivo è giusta, non "
                 'cambiare nulla.',
                 'Some devices nearby have a different time. If the time of this device is right, change nothing.')
        names = {'nav.chats': ('Conversazioni', 'Chats'), 'contact.pending': ('Da verificare', 'To be verified'),
                 'contact.key_changed': ('Codice cambiato', 'Code changed'),
                 'chat.cancel': ("Annulla l'invio", 'Cancel sending'),
                 'net.receiptsTitle': ('Conferme di consegna', 'Delivery confirmations'),
                 'net.import': ('Importa un file', 'Import a file'), 'net.export': ('Esporta un file', 'Export a file')}
        extra = {
            'fr': ('Discussions', 'À vérifier', 'Code modifié', 'Annuler l’envoi', 'Confirmations de remise',
                   'Importer un fichier', 'Exporter un fichier', 'Rencontres', 'Cela ne veut pas dire qu’elle l’a lu.'),
            'es': ('Chats', 'Por verificar', 'Código cambiado', 'Cancelar el envío', 'Confirmaciones de entrega',
                   'Importar un archivo', 'Exportar un archivo', 'Encuentros', 'Eso no significa que lo haya leído.'),
            'de': ('Chats', 'Prüfung ausstehend', 'Code geändert', 'Versand abbrechen', 'Zustellbestätigungen',
                   'Datei importieren', 'Datei exportieren', 'Begegnungen', 'Das heißt nicht, dass sie gelesen wurde.'),
            'pt': ('Conversas', 'Por verificar', 'Código alterado', 'Cancelar envio', 'Confirmações de entrega',
                   'Importar ficheiro', 'Exportar ficheiro', 'Encontros', 'Isso não significa que tenha sido lida.'),
        }
        for lang, words in STRINGS.items():
            if lang in extra:
                terms = extra[lang]
                for key, expected in zip(names, terms[:7], strict=True):
                    self.assertEqual(expected, words[key], (lang, key))
                encounter, meaning = terms[7:]
            else:
                at = ('it', 'en').index(lang)
                for key, value in names.items():
                    self.assertEqual(value[at], words[key], key)
                self.assertEqual(clock[at], words['banner.clock'])
                self.assertEqual(cancelled[at], words['chat.cancelText'])
                encounter, meaning = ('Incontri', 'Encounters')[at], delivered[at]
            legend = words['chat.legend'].lower()
            self.assertIn(meaning.lower(), legend)
            self.assertIn(words['chat.cancelText'].lower(), legend)
            self.assertIn(encounter, words['net.encounters'])
            # Delivered never means opened, and the clock warning never blames this computer.
            for key in ('chat.legend', 'net.receiptsText', 'state.delivered'):
                self.assertIsNone(re.search(r'apert|opened', words[key]), key)
            self.assertIsNone(re.search(r'sbagliat|wrong|controlla|check', words['banner.clock'], re.I))


def luminance(colour):
    channels = [int(colour[at:at + 2], 16) / 255 for at in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


class Colours(unittest.TestCase):
    PAIRS = (('text', 'canvas'), ('text', 'sheet'), ('detail', 'canvas'), ('detail', 'sheet'),
             ('detail', 'secondary'), ('state', 'canvas'), ('state', 'secondary'), ('link', 'canvas'),
             ('alert-ink', 'canvas'), ('alert-ink', 'secondary'), ('on-link', 'link'), ('on-press', 'press'),
             ('on-primary', 'primary'), ('on-primary-down', 'primary-down'), ('on-secondary', 'secondary'),
             ('on-inactive', 'inactive'), ('on-avatar', 'avatar'), ('on-outgoing', 'outgoing'),
             ('on-incoming', 'incoming'), ('on-ember', 'ember'), ('on-notice', 'notice'), ('on-nav', 'nav-selected'))

    def test_contrast_in_both_themes(self):
        blocks = re.findall(r':root\s*\{(.*?)\}', STYLE, re.S)
        self.assertEqual(2, len(blocks))
        light, dark = (dict(re.findall(r'--rain-([\w-]+):\s*(#[0-9a-fA-F]{6});', block)) for block in blocks)
        self.assertEqual(set(light), set(dark))
        for theme in (light, dark):
            for front, back in self.PAIRS:
                high, low = sorted((luminance(theme[front]), luminance(theme[back])), reverse=True)
                self.assertGreaterEqual((high + 0.05) / (low + 0.05), 4.5, (front, back, theme[front], theme[back]))

    def test_narrow_and_still(self):
        self.assertIn('prefers-color-scheme: dark', STYLE)
        self.assertIn('width=device-width', HTML)
        self.assertIsNone(re.search(r'\banimation\b|\btransition\b|@keyframes', STYLE))


class Fonts(unittest.TestCase):
    def test_local_faces_with_fallback(self):
        self.assertCountEqual(['RethinkSans.ttf', 'SplineSansMono.ttf'], re.findall(r'url\("/([^"]+)"\)', STYLE))
        self.assertEqual(2, STYLE.count('font-display: swap'))

    def test_fonts_and_licences_in_wheel(self):
        try:
            version = importlib.metadata.version('setuptools')
        except importlib.metadata.PackageNotFoundError:
            self.skipTest('building the wheel needs setuptools')
        if tuple(map(int, re.findall(r'\d+', version)[:3])) < (77, 0, 3):
            self.skipTest('building the wheel needs setuptools >= 77.0.3')
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('README.md', 'LICENSE', 'pyproject.toml'):
                shutil.copyfile(source / name, root / name)
            shutil.copytree(source / 'dropnet_node', root / 'dropnet_node')
            build = 'from setuptools.build_meta import build_wheel; build_wheel(".")'
            built = subprocess.run([sys.executable, '-c', build],
                                   cwd=root, capture_output=True, text=True)
            self.assertEqual(0, built.returncode, built.stderr)
            wheel, = root.glob('*.whl')
            with zipfile.ZipFile(wheel) as package:
                for face in ('RethinkSans', 'SplineSansMono'):
                    for name in (face + '.ttf', f'OFL-{face}.txt'):
                        self.assertEqual((STATIC / name).read_bytes(), package.read('dropnet_node/web/static/' + name))


if __name__ == '__main__':
    unittest.main()
