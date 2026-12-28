# Protocol 4 simulation at equal estimated radio energy

Run from `simulator/` in a full checkout with Python 3.11 or newer. The script writes
one JSON document to standard output. Use a fresh directory to keep both runs.

```sh
out=$(mktemp -d)
python3 -B scripts/energy_trial.py --seeds 30 --fail 0.2 > "$out/main.json"
python3 -B scripts/energy_trial.py --seeds 30 --fail 0.5 > "$out/loss.json"
```

Each document includes parameters, Python version, source hashes and 30 paired
seeds (0 through 29) for each density and case. Under `summary`, compare
`delta_delivery_pct` (percentage points) and `delta_wait_s` (seconds) with
`base`. Intervals use Student's t on the paired differences between runs.
They are exploratory, with no adjustment for multiple comparisons. Seed the
experiment again with the same Python version and source to check exact replay.

## What changes

- Each seed gives 20 phones in two groups and 40 messages. The endpoints and
  creation times come from `dropnet.experiments.inputs(seed, 0)`, rounded down to
  the minute. The hour has 60 slots. Four disjoint pairs meet per minute in the
  dense case. With probability 0.25 two of these pairs cross groups. The sparse
  case keeps the first shuffled pair in two minutes out of three. Totals are
  240 and 40 contacts, respectively.
- Two optional helpers each meet one additional visitor every other minute.
  The same 60 visits go to either stationary helpers (one per group) or
  mobile helpers that change groups every four minutes. This assumes extra
  opportunities. Only the comparison of `fixed32` and `mobile32` isolates
  movement at the same capacity and with the same visitors.
- `base` uses random offers and phone limits (2,048 envelopes). `cap4` offers
  at most four envelopes per direction. `fewest` gives priority to the fewest
  locally observed STORED replies for a copy, breaking ties randomly. No peer
  history leaves the device. Both are experimental. `store8` and `store32`
  change only phone envelope capacity. An unsuccessful local write counts
  against delivery and appears in `unsent`.
- `fixed` uses always-on storage limits and the same radio budget per device
  as other cases of that size. Other helpers use phone limits with 8 or 32
  envelope slots. `fast_scan` changes the scan period from 10 to 3.7 seconds.
  `fast_ad` changes the advertising interval from 500 to 250 ms. `combined`
  adds the two mobile helpers with 32 slots and uses 250 ms on all devices.

## Timing, accounting and evidence

A pair is in range for the first 8 seconds of a slot. Either side can discover
the other. Random phases are redrawn per opportunity and scanner using the
approximation in `dropnet/energy.py`. Detection, connection failure, offer order
and message generation use separate deterministic streams. A connection needs
3 seconds and can also fail with the specified probability. Thus `failed_setup`
includes late detections. During a link, alternating frames share 2,500 bytes/s.
A truncated prefix consumes bytes without receiving the incomplete frame.

The Python node supplies the encounter state machine and frame codec, rolling
budgets, eviction criterion, random offers and initiator pauses. An in-memory
adapter models acceptance, local arrival order, remembered evictions, private
delivery even after refusal, and receipts delayed 10–60 minutes after arrival.
The model uses reception time for delivery and applies due receipts before the
next inventory. It uses synthetic opaque envelopes (501 bytes with probability
0.8, otherwise 1,013), three-day jittered expiry and matching receipt tokens.
Only the intended recipient is assigned a way to recognise a message.
There are no keys, real messages, radios, disk durability or cryptographic checks.
Expiry and the larger receipt and remembered-ID limits cannot bind in this hour.

Each run allocates 62.64 J across **all** devices, the scan and advertisement
cost for 20 radios at 5% duty and 500 ms. Per-device scan duty during the
opportunity is `(62.64 / devices / 3600 - adv_event_j / interval_s) / scan_power_w`.
The two endpoints each deduct setup and byte costs from the remaining scan
time in the same slot. The script checks the debit fits in the quiet 52 seconds.
No device has two contacts in a slot. This is a fixed budget in an expected
radio-cost model. The scheduled quiet time, independent scan phases, stable
local peer labels, effective link rates and failure rates are assumptions.
The model omits interference, fragmentation, CPU, OS wakeups and idle power.
It cannot predict battery life, range or real-device delivery.

`delivery_pct` counts delivery by the end of the hour. `wait_s` averages
time to delivery capped at 1,800 seconds across all messages, assigning the
cap to missing deliveries. All messages have at least that much follow-up.
`median_s` and `bytes_per_delivered` condition on success and can look better
when hard messages disappear. `peak_bytes` is the maximum raw envelope queue
size on one node. Transfer bytes count both directions once on the link.
