<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# A carrier on a small Linux computer

Use an existing computer on a regular route, or leave one where two groups
pass at different times. Get permission first. A carrier has no personal
identity, contacts or message keys. It stores sealed copies and public
receipts. Nearby observers can recognise participation and repeated copies.
Use invented messages. Never depend on it for emergencies.

## What you need

- Linux with Python 3.11 or newer, persistent writable storage, a private
  user account and reliable power. No desktop or Internet connection is
  required to run the [standalone carrier](../node/README.md#standalone-carrier).
- For BLE, use a working BlueZ service, access to the system bus, **BlueZ
  5.69 or newer** and an adapter that can scan, connect, advertise and
  answer GATT calls. Older versions can expose notifications to other
  subscribers. Check both directions. An adapter may support only one role.
  Android uses BLE or files. It cannot reach a LAN-only station over Wi-Fi.
- For optional local networking, use a trusted network that permits peers
  to discover and connect to each other. Check for client isolation or
  tunnels. With no common link, [carry a file](GUIDE.md#carrying-messages-in-a-file).
- Check `date -u` against a trusted clock **before starting** and after every
  power loss. An incorrect clock can discard live messages or keep expired
  ones. A neighbour cannot set it for you. For automatic start offline use
  a reliable battery-backed clock and verify it after a cold start. If time
  is uncertain, keep the service off until someone checks it. The program
  [waits on some wrong clocks](../node/README.md#a-computer-that-is-always-on),
  such as one well behind its last recorded time. It cannot notice them all.

## Start with one link

Take `dropnet-carrier-0.7.0.dev0.pyz` from a trusted source. Check the
revision and compare its SHA-256 with an [independent build](../TESTING.md#automated-checks).
The [carrier workflow](../.github/workflows/node.yml) compares two architectures.
Keep the file at a stable path under your account. Run from that directory.

```sh
python3 --version
date -u
bluetoothctl --version
python3 dropnet-carrier-0.7.0.dev0.pyz run --carrier --always-on --no-network
```

Running this command explicitly starts a carrier. `--always-on` can power
on Bluetooth and raises the store limit to 20,000 envelopes. The first
example excludes the LAN. Replace `--no-network` with `--no-bluetooth`
for LAN only. Omit both to use both. Keep the local control page enabled
so the next commands can reach the running process. Protect its launch
link and the private data directory, normally `~/.local/share/dropnet-carrier`.

## Check the route

From a second terminal under the same account, run the following.

```sh
python3 dropnet-carrier-0.7.0.dev0.pyz status
python3 dropnet-carrier-0.7.0.dev0.pyz status --report
```

Check the carrier role, participation and link states. If paused, review
the choice on the local page with `open`. Check the clock, adapter permissions
and which side can call. Give repeated scan failures time to recover.
A running process alone tells you little about forwarding.

1. With only the writer nearby, send an invented text to a verified recipient.
   Check for a storage report and an increase in the carried count.
2. Switch off the writer. Stop the carrier with Ctrl+C, check the time and
   restart in the same folder. Bring only the recipient near. Check for one
   visible message there and no readable text at the carrier.
3. [Check the receipt separately](../TESTING.md#3-the-receipt-comes-back-to-a).
   Record elapsed times, failed encounters and counter changes before each
   restart. Check the report before sharing. Repeat with the roles reversed.

## Leave it running or stop

After checking the route and clock, stop the foreground process. On Linux
with systemd user services, review the proposed unit, data access, commands
and start without login before consenting.

```sh
python3 dropnet-carrier-0.7.0.dev0.pyz service install --carrier --always-on --no-network
python3 dropnet-carrier-0.7.0.dev0.pyz status
```

To withdraw, run `python3 dropnet-carrier-0.7.0.dev0.pyz service remove`.
This leaves the data and the ability to start user services without login.
See [cleanup](../node/README.md#uninstall) before changing that setting.
Removing local data cannot recall other copies.

## Decide whether it earns its cost

Try borrowed equipment first. Budget for power, storage wear, a clock,
maintenance and any missing adapter or supply. Measure at the wall over
matched idle and active periods. Each extra average watt costs 24 Wh per
day. Multiply average extra watts by hours and divide by 1,000 for kWh,
then multiply by the local tariff. Include the whole draw of a dedicated
station. Compare additional unique arrivals at 24 and 72 hours per extra
Wh against the same journeys without it. Count the cost of missed visits too.
