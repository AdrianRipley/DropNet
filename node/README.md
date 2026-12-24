# DropNet for computers and Raspberry Pi

*[Italiano più sotto](#dropnet-per-computer-e-raspberry-pi)*

DropNet carries encrypted messages from device to device when they meet, over Bluetooth or the local
network, without the Internet. This program does it on Linux, Raspberry Pi, macOS and Windows.
**It is a test version**: it does not guarantee delivery and is not suitable for emergencies.

## Windows and Linux executable

Download and extract the [workflow artifact](../.github/workflows/programs.yml) for Windows x64,
Linux x86_64 or Linux ARM64. The executable includes Python. Compare its hash with the matching
line in `SHA256SUMS`. On Windows PowerShell use `Get-FileHash .\dropnet-0.7.0.dev0-windows-x64.exe`.
On Linux use `sha256sum -c SHA256SUMS`.

The file is unsigned and Windows SmartScreen may show a warning. On Windows, double-click it.
If the window closes immediately, run the file from PowerShell to read the error.
On Linux, give it execute permission with `chmod +x dropnet-0.7.0.dev0-linux-x86_64` (use your file's
name) and launch it. Linux builds require glibc 2.35 or newer. Starting without arguments opens the
local page in your browser when a desktop is available. You can also run the file from a terminal
with `--help` or `licenses`. Use the pipx installation below to install a service.

To remove the program, stop it with Ctrl+C and delete the executable. To delete your data too,
run the executable with `erase` before deleting it. By default the data are in
`%LOCALAPPDATA%\DropNet` on Windows and `~/.local/share/dropnet` on Linux
(`$XDG_DATA_HOME/dropnet` if configured).

## Standalone carrier

A Linux computer with Python 3.11 or newer can carry messages for others without an identity.
Copy the file and run `python3 dropnet-carrier-0.7.0.dev0.pyz`. No installation or Internet is needed.
It uses the local network and files. With BlueZ it looks for other nodes and accepts Bluetooth
connections. Tested with simulated BlueZ only. Untested on a real radio or Raspberry Pi.

Append commands such as `status` or `open` to the same line. To remove it, stop it with Ctrl+C or
append `service remove` if installed as a service. Append `erase` to clear its separate data in
`~/.local/share/dropnet-carrier` (or `$XDG_DATA_HOME/dropnet-carrier`), then delete the file.

The file is a ZIP of Python sources. You can replace the `zeroconf/` directory (LGPL-2.1-or-later) inside it.

## Install

You need Python 3.11 or newer and [pipx](https://pipx.pypa.io/stable/installation/), and the Internet for
this step only. Take the `dropnet-….whl` file and, in the folder where it is, write its full name:

```sh
pipx install "./dropnet-0.7.0.dev0-py3-none-any.whl[bluetooth,network]"
```

- On Raspberry Pi OS and Debian pipx comes with `sudo apt install pipx`, then `pipx ensurepath` and a
  new terminal. Use the 64-bit system: on the 32-bit one some parts may have to be compiled.
- Macs with an Intel processor: `cryptography` has no ready-made package for them any more.
- Without `[bluetooth,network]` DropNet still works with files on a USB stick.

## Use

```sh
dropnet run        # starts, and opens its page in the browser. Ctrl+C stops it
dropnet --help     # all the commands
```

Everything can be done from the page. From a terminal, also while the program runs:

| Command | What it does |
| --- | --- |
| `dropnet open` | opens the page of the running program |
| `dropnet status` | shows links, numbers and contacts; `--report` prints the test report |
| `dropnet code` | shows your code, to give to others |
| `dropnet add NAME CODE` | adds a contact, and verifies it when you have compared the safety number |
| `dropnet send NAME` | asks for a message and sends it |
| `dropnet messages [NAME]` | shows the chats, or all unread messages and the latest ones of a chat |
| `dropnet export FILE`, `import FILE` | carries messages with a USB stick; a large file may have to be imported more than once, and the command says so |
| `dropnet erase` | deletes identity, contacts and messages |

Useful options of `run`: `--no-bluetooth`, `--no-network`, `--folder` for another data folder, `--peer
IP:PORT` when the local network does not let devices find each other (the other computer uses `--port`).
On the first start Windows and macOS may ask whether DropNet can use the network: it needs private ones only.

Bluetooth:

- On Linux you can refuse any Bluetooth pairing request, because DropNet does not need pairing.
- On Windows and macOS the program finds neighbours that can be found, such as phones and Linux computers, but
  cannot be found itself: two of these computers meet only over the local network or with a file.
- On Linux with a BlueZ older than 5.69 (Debian 12, Ubuntu 22.04) only one neighbour at a time can connect to
  the program. Debian 13 or Ubuntu 24.04 is better. `bluetoothctl --version` shows yours.

## A computer that is always on

A Raspberry Pi without screen can carry other people's messages, without an identity of its own:

```sh
dropnet service install --carrier --always-on
```

It shows the file and the commands before doing anything, asks, tries the program once, and from then on DropNet
starts with the computer (Linux with systemd), even if nobody logs in. `--always-on` keeps more messages and may
switch Bluetooth on. Of your home folder the service sees only its own data and the program; on systems that
do not allow this, the command says so.

- **Check the time first.** A computer without a battery for its clock, like most Raspberry Pi, can start with a
  wrong time when it has no Internet, and messages have an expiry time. See it with `date` before you write or
  carry messages; to correct it: `sudo date -s "2026-12-31 18:30"`.
- **The page from another computer.** The page answers only on the computer where the program runs. From another
  one you need SSH access to it with the same user: enter with `ssh`, run `dropnet open`, and it says which
  command to give on your computer and which address to open there. Every address works once and for ten
  minutes; `dropnet open` gives another. Not with `--no-page`.
  If a browser in Flatpak or Snap cannot read the temporary file, open the address
  printed in the terminal. With `dropnet open` it takes a few seconds to appear.

## Uninstall

`pipx uninstall dropnet` removes only the program. The data, the service and the permission to start without
login stay. To remove everything, **before** uninstalling:

```sh
dropnet service remove       # if you had installed it
loginctl disable-linger      # if no other program of yours must start without login
dropnet erase                # identity, contacts and messages: there is no way back
pipx uninstall dropnet
```

If you have already uninstalled it, delete the data folder below by hand.

## Data and privacy

The data are in `~/.local/share/dropnet` (Linux), `~/Library/Application Support/DropNet` (macOS) or
`%LOCALAPPDATA%\DropNet` (Windows), readable only by your user. They are not encrypted on the disk: whoever
can use your account can read them. Do not copy the folder to another computer to use both.

The program listens only on the local network and never calls Internet addresses. The devices of the same
network can see that DropNet is there, but not names, codes or texts. The page is only for this computer.

## Development

```sh
python3 -m venv ~/dropnet-venv && ~/dropnet-venv/bin/pip install -e ".[bluetooth,network]"
~/dropnet-venv/bin/python -m unittest discover -s tests    # no Bluetooth; mDNS on loopback only
~/dropnet-venv/bin/pip wheel --no-deps -w dist .           # builds the .whl file
```

Build the carrier in `dist/` with `python3 scripts/make_carrier.py`. For an offline build add
`--sources DIR` with the PyPI source archives listed in `scripts/carrier.sha256`. Set `DROPNET_SOURCES=DIR`
when running the tests to include the offline build and carrier encounters (Linux with `dbus-daemon`).

Licence: GPL-3.0-or-later. Libraries: [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
Protocol: [SPEC.md](../protocol/SPEC.md).

---

# DropNet per computer e Raspberry Pi

DropNet porta messaggi cifrati da un dispositivo all'altro quando si incontrano, con il Bluetooth o la rete
locale, senza Internet. Questo programma lo fa su Linux, Raspberry Pi, macOS e Windows.
**È una versione di prova**: non garantisce la consegna e non è adatta alle emergenze.

## Eseguibile per Windows e Linux

Scarica ed estrai l'[artefatto del flusso di lavoro](../.github/workflows/programs.yml) per Windows x64,
Linux x86_64 o Linux ARM64. L'eseguibile include Python. Confronta la sua impronta con la riga
corrispondente in `SHA256SUMS`. In PowerShell usa `Get-FileHash .\dropnet-0.7.0.dev0-windows-x64.exe`.
Su Linux usa `sha256sum -c SHA256SUMS`.

Il file è privo di firma e Windows SmartScreen può mostrare un avviso. Su Windows aprilo con un
doppio clic. Se la finestra si chiude subito, avvialo da PowerShell per leggere l'errore.
Su Linux rendilo eseguibile con `chmod +x dropnet-0.7.0.dev0-linux-x86_64` (usa il nome
del tuo file) e avvialo. Le versioni Linux richiedono glibc 2.35 o successiva. Senza argomenti si apre
la pagina locale nel browser se è disponibile un ambiente grafico. Da terminale puoi passare
`--help` o `licenses`. Per installare un servizio usa pipx come spiegato sotto.

Per rimuovere il programma, fermalo con Ctrl+C ed elimina l'eseguibile. Per cancellare anche i dati,
avvialo con `erase` prima di eliminarlo. I dati si trovano in `%LOCALAPPDATA%\DropNet` su Windows e in
`~/.local/share/dropnet` su Linux (`$XDG_DATA_HOME/dropnet` se impostato).

## Un file per chi porta soltanto

Un computer Linux con Python 3.11 o più recente può portare i messaggi degli altri senza avere
un’identità. Copia il file ed esegui `python3 dropnet-carrier-0.7.0.dev0.pyz`. Non servono installazione
né Internet. Usa rete locale e file. Con BlueZ cerca altri nodi e accetta connessioni Bluetooth.
Le prove hanno usato BlueZ simulato. Non è stato provato con una radio vera né su un Raspberry Pi vero.

Aggiungi alla stessa riga comandi come `status` o `open`. Per toglierlo, fermalo con Ctrl+C oppure
aggiungi `service remove` se lo hai installato come servizio. Aggiungi `erase` per cancellare i dati
separati in `~/.local/share/dropnet-carrier` (o `$XDG_DATA_HOME/dropnet-carrier`), poi elimina il file.

Il file è uno ZIP di sorgenti Python. Puoi sostituire la cartella `zeroconf/` (LGPL-2.1 o successiva) al suo interno.

## Installare

Servono Python 3.11 o più recente e [pipx](https://pipx.pypa.io/stable/installation/), e Internet solo per
questo passo. Prendi il file `dropnet-….whl` e, nella cartella dove si trova, scrivi il suo nome intero:

```sh
pipx install "./dropnet-0.7.0.dev0-py3-none-any.whl[bluetooth,network]"
```

- Su Raspberry Pi OS e Debian pipx si installa con `sudo apt install pipx`, poi `pipx ensurepath` e un nuovo
  terminale. Usa il sistema a 64 bit: su quello a 32 bit alcune parti potrebbero dover essere compilate.
- Mac con processore Intel: per loro `cryptography` non ha più un pacchetto pronto.
- Senza `[bluetooth,network]` DropNet funziona comunque con i file su una chiavetta.

## Usare

```sh
dropnet run        # si accende e apre la sua pagina nel browser. Ctrl+C lo ferma
dropnet --help     # tutti i comandi
```

Dalla pagina si fa tutto. Dal terminale, anche mentre il programma è acceso:

| Comando | Che cosa fa |
| --- | --- |
| `dropnet open` | apre la pagina del programma acceso |
| `dropnet status` | mostra collegamenti, numeri e contatti; `--report` stampa il rapporto di prova |
| `dropnet code` | mostra il tuo codice, da dare agli altri |
| `dropnet add NOME CODICE` | aggiunge un contatto, e lo verifica quando avete confrontato il numero di sicurezza |
| `dropnet send NOME` | chiede un messaggio e lo manda |
| `dropnet messages [NOME]` | mostra le conversazioni, o di una sola tutti i messaggi da leggere e gli ultimi |
| `dropnet export FILE`, `import FILE` | porta i messaggi con una chiavetta; un file grande può dover essere importato più volte, e il comando lo dice |
| `dropnet erase` | cancella identità, contatti e messaggi |

Opzioni utili di `run`: `--no-bluetooth`, `--no-network`, `--folder` per un'altra cartella dei dati, `--peer
IP:PORTA` quando la rete locale non lascia che i dispositivi si trovino (l'altro computer usa `--port`).
Al primo avvio Windows e macOS possono chiedere se DropNet può usare la rete: bastano quelle private.

Bluetooth:

- Su Linux puoi rifiutare eventuali richieste di abbinamento Bluetooth perché DropNet non lo richiede.
- Su Windows e macOS il programma trova i vicini che si fanno trovare, come i telefoni e i computer con Linux, ma
  non può essere trovato: due di questi computer si incontrano solo con la rete locale o con un file.
- Su Linux con un BlueZ più vecchio di 5.69 (Debian 12, Ubuntu 22.04) si può collegare al programma un solo vicino
  alla volta. Meglio Debian 13 o Ubuntu 24.04. `bluetoothctl --version` mostra il tuo.

## Un computer sempre acceso

Un Raspberry Pi senza schermo può portare i messaggi degli altri, senza un'identità propria:

```sh
dropnet service install --carrier --always-on
```

Prima di fare qualunque cosa mostra il file e i comandi, e chiede; poi prova il programma una volta, e da lì in
poi DropNet parte insieme al computer (Linux con systemd), anche se nessuno fa il login. `--always-on` tiene più
messaggi e può accendere il Bluetooth. Della tua cartella personale il servizio vede solo i propri dati e il programma;
sui sistemi che non lo permettono, il comando lo dice.

- **Prima controlla l'ora.** Un computer senza batteria per l'orologio, come quasi tutti i Raspberry Pi, quando non
  ha Internet può partire con un'ora sbagliata, e i messaggi hanno una scadenza. Guardala con `date` prima di
  scrivere o portare messaggi; per correggerla: `sudo date -s "2026-12-31 18:30"`.
- **La pagina da un altro computer.** La pagina risponde solo sul computer dove il programma è acceso. Da un altro
  ti serve l'accesso SSH a quel computer con lo stesso utente: entra con `ssh`, scrivi `dropnet open`, e lui ti
  dice quale comando dare sul tuo computer e quale indirizzo aprire lì. Ogni indirizzo funziona una volta sola e
  per dieci minuti; `dropnet open` ne dà un altro. Non funziona con `--no-page`.
  Se un browser in Flatpak o Snap non può leggere il file temporaneo, apri l'indirizzo
  stampato nel terminale. Con `dropnet open` compare dopo qualche secondo.

## Disinstallare

`pipx uninstall dropnet` toglie solo il programma. Restano i dati, il servizio e il permesso di partire senza
login. Per togliere tutto, **prima** di disinstallare:

```sh
dropnet service remove       # se lo avevi installato
loginctl disable-linger      # se nessun altro tuo programma deve partire senza login
dropnet erase                # identità, contatti e messaggi: non si può tornare indietro
pipx uninstall dropnet
```

Se lo hai già disinstallato, cancella a mano la cartella dei dati indicata qui sotto.

## Dati e riservatezza

I dati sono in `~/.local/share/dropnet` (Linux), `~/Library/Application Support/DropNet` (macOS) o
`%LOCALAPPDATA%\DropNet` (Windows), leggibili solo dal tuo utente. Sul disco non sono cifrati: chi può usare
il tuo account può leggerli. Non copiare la cartella su un altro computer per usarli tutti e due.

Il programma ascolta solo sulla rete locale e non chiama mai indirizzi Internet. I dispositivi della stessa
rete possono vedere che DropNet c'è, ma non nomi, codici o testi. La pagina è solo per questo computer.
