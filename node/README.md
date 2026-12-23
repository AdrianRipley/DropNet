# DropNet for computers and Raspberry Pi

*[Italiano più sotto](#dropnet-per-computer-e-raspberry-pi)*

DropNet carries encrypted messages from device to device when they meet, over Bluetooth or the local
network, without the Internet. This program does it on Linux, Raspberry Pi, macOS and Windows.
**It is a test version**: it does not guarantee delivery and is not suitable for emergencies.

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

A Raspberry Pi without screen can carry the messages of others, without an identity of its own:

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

Licence: GPL-3.0-or-later. Libraries: [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
Protocol: [SPEC.md](../protocol/SPEC.md).

---

# DropNet per computer e Raspberry Pi

DropNet porta messaggi cifrati da un dispositivo all'altro quando si incontrano, con il Bluetooth o la rete
locale, senza Internet. Questo programma lo fa su Linux, Raspberry Pi, macOS e Windows.
**È una versione di prova**: non garantisce la consegna e non è adatta alle emergenze.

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
