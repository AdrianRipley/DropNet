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

The packaged program and `dropnet run` open a welcome page on this computer. Bluetooth,
local network discovery and advertising wait for your choice. You can stay paused. Closing
the page leaves the program running. Use **Network → Stop the program** or press Ctrl+C in
the terminal. To change your choice later, open **Network**. Use `--no-page` only after
choosing, or when starting a carrier.

DropNet remembers your choice. A missing or unreadable choice leaves the program paused.
Older versions also saved “on” when nobody had chosen. In that case the page asks once
after updating. An existing pause is kept. Running with `--carrier`, starting the standalone
carrier or installing the service explicitly requests participation unless already paused.

You can also use these commands while the program runs.

| Command | What it does |
| --- | --- |
| `dropnet open` | opens the page of the running program |
| `dropnet status` | shows links, numbers and contacts; `--report` prints the test report |
| `dropnet code` | shows your code, to give to others |
| `dropnet add NAME CODE` | adds a contact, and verifies it when you have compared the safety number |
| `dropnet send NAME` | asks for a message and queues it |
| `dropnet send --also SECOND --also THIRD FIRST` | asks once and queues three separate messages |
| `dropnet cancel-pending NAME` | cancels pending messages while a changed code blocks the contact |
| `dropnet messages [NAME]` | shows the chats, or all unread messages and the latest ones of a chat |
| `dropnet export FILE`, `import FILE` | carries messages with a USB stick; a large file may have to be imported more than once, and the command says so |
| `dropnet erase` | deletes identity, contacts and messages |

In a chat you can choose up to ten different verified contacts, including the current one.
The command accepts up to nine `--also` options. Each message takes one place in the queue.
If they do not all fit, none are queued. Each is sealed separately with its own status in its
own chat. There is no group or recipient list in the messages.

**Waiting** means nobody has reported storing a copy. **Travelling** counts storage reports.
One device can report more than once. **Delivered** means a matching receipt arrived. It
does not say whether anyone read the message. A message for an earlier code keeps that label
even if its receipt arrives later. Older history can show that the code is unknown.

After a verified code changes, compare the safety number again, even if the old code returns.
Earlier sends continue unless you cancel them. Copies already handed over may still reach
the old phone.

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

A computer without a screen can carry other people's messages without an identity of its own.
The [carrier guide](../docs/LINUX_CARRIER.md) covers equipment, a first check and costs.

```sh
dropnet service install --carrier --always-on
```

It shows the file and the commands before doing anything, asks, tries the program once, and from then on DropNet
starts with the computer (Linux with systemd), even if nobody logs in. `--always-on` keeps more messages and may
switch Bluetooth on. Of your home folder the service sees only its own data and the program; on systems that
do not allow this, the command says so.

- **Check the time first.** A Linux carrier waits if its clock is before 28 December 2026 UTC or
  over an hour behind its last recorded time. It stops exchanging messages, including by file,
  and keeps stored messages until it can check expiry again. See `dropnet status`. After you
  correct the time it checks again within about five seconds and resumes if enabled. A clock set
  too far ahead can still expire messages early. If the time stays behind the recorded one for a
  whole day of running, the program accepts it, so one wrong jump ahead cannot stop a carrier for good.
- **More frequent searches while moving.** On a powered carrier add `--scan-every-4s` to
  `run --carrier` or `service install --carrier`. It requests 0.62 seconds of Bluetooth scanning
  followed by a 3.38 second pause. The default is one second followed by nine seconds, changing
  to four seconds on and four off for a minute after finding a neighbour. Calls, setup and
  retries affect the timing. The option replaces both default rhythms and can cost more power.
- **Check the report.** Preview it under **Network** or print it with `dropnet status --report`.
  DropNet does not send it. It shows link roles and states, recent encounters, storage, counters
  and time since start. Outage is time with exchanges enabled and no link reporting it works, including
  waiting for the clock. On Linux, look for a subscription request and whether it was accepted
  or refused. The last stage shows how far a call got. Compare elapsed times with the other
  side. A Bluetooth connection alone does not tell DropNet which service the caller wanted.
- **The page from another computer.** The page answers only on the computer where the program runs. From another
  one you need SSH access to it with the same user: enter with `ssh`, run `dropnet open`, and it says which
  command to give on your computer and which address to open there. Every address works once and for ten
  minutes; `dropnet open` gives another. Not with `--no-page`.
  If a browser in Flatpak or Snap cannot read the temporary file, open the address
  printed in the terminal. With `dropnet open` it takes a few seconds to appear.

### Address privacy and incoming calls

On Linux, DropNet checks the selected adapter when Bluetooth starts. If address
privacy is off, nearby listeners may recognise this computer over time. If the
check fails, treat the address as potentially stable. DropNet reads only the
current settings reported by `/usr/bin/btmgmt -i INDEX info`. It discards the
output and never requests extra privileges. Missing tools or denied access can
leave the setting unknown. An enabled setting does not prove that the address
in an advertisement changes. The [adapter identity](https://github.com/bluez/bluez/blob/master/doc/org.bluez.Adapter.rst)
alone cannot tell you that either.

On a **dedicated computer**, an administrator could try these options separately
in the `[General]` section of [BlueZ main.conf](https://github.com/bluez/bluez/blob/master/src/main.conf)
(usually `/etc/bluetooth/main.conf`). Check support in the installed version.
Save the previous values, restart the Bluetooth service after a change and
check both directions. Restore the settings if connections get worse.

- `Privacy = device` requests private addresses while allowing peers that
  use an identity address. Check the addresses visible to a separate observer.
- `ReverseServiceDiscovery = false` may help if callers stall while both sides
  look for services. It can also interfere with outgoing connections.

Both settings affect the whole computer. Neither is a proven fix. DropNet
changes neither. A report line with `subscription=missing` means that a
connection ended without subscribing to DropNet notifications. It could have
been for another service. The next search starts without the normal idle
wait when outgoing calls are available. The limit on repeated refused scans
still applies.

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

Someone nearby can [fill the store](../docs/STORE_PROTECTION.md#small-visits-and-local-writes)
until every earlier copy carried for others is gone. Pending messages written
here keep their place. Someone who recognises the other copies may then be
able to tell which messages this computer wrote, even without reading them.
Also check [Bluetooth address privacy](#address-privacy-and-incoming-calls).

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
