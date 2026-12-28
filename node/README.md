# DropNet for computers and Raspberry Pi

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

Each import inspects at most 100,000 items, including duplicates and skipped sizes. If the file
continues, the page and command report that it is too large. The command returns 1. Items already
stored are kept. Importing the same file starts at the beginning, so use a smaller file to reach
items beyond that limit.

Useful options of `run`: `--no-bluetooth`, `--no-network`, `--folder` for another data folder, `--peer
IP:PORT` when the local network does not let devices find each other (the other computer uses `--port`).
On the first start Windows and macOS may ask whether DropNet can use the network: it needs private ones only.

Bluetooth:

- On Linux you can refuse any Bluetooth pairing request, because DropNet does not need pairing.
- On Windows and macOS the program finds neighbours that can be found, such as phones and Linux computers, but
  cannot be found itself: two of these computers meet only over the local network or with a file.
- Use BlueZ 5.69 or later for separate notifications on Linux. Earlier versions can send a neighbour's
  notifications to other subscribers too, including metadata and encrypted envelopes. Check with
  `bluetoothctl --version`. You can disable Bluetooth with `--no-bluetooth`.
- If the adapter only supports incoming links or the client library detects BlueZ older than 5.55,
  the program keeps answering where possible and reports why it cannot call out.
- On Linux the program gives a new caller up to one second to subscribe before starting a scan or
  another call. This drops to a quarter second on adapters that report simultaneous roles.
  If a scan cannot start, the program retries after 5, 10, 20, 40 and then 60 seconds. After four
  refusals, `dropnet status --report` says whether it is still answering. Each retry gets a fresh
  discovery session. The program does not reset the adapter or stop other programs' searches.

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
