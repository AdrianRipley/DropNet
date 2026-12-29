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

## Local policy comparisons

The separate `scripts/policy_trial.py` uses the same message generator, in-memory
adapter and protocol 4 state machine. From `simulator/`, use a fresh directory.

```sh
out=$(mktemp -d)
for stage in explore confirm; do
  for fail in 0.2 0.5; do
    python3 -B scripts/policy_trial.py "$stage" --fail "$fail" > "$out/$stage-clean-$fail.json"
    python3 -B scripts/policy_trial.py "$stage" --fail "$fail" --hostile > "$out/$stage-hostile-$fail.json"
  done
done
```

Each hour has 40, 120 or 240 disjoint opportunities for a device to meet two
neighbours. In each pair of minutes, the centre and one neighbour repeat where
scheduled. The other changes. With probability 0.25 a pair of visitors swap
groups in the first minute. The first call wins the opportunity. Both directions
can initiate. The scanner can use only advertisements received by its decision
time. Opportunities start uniformly in the first 28 s of a minute and last
5, 6, 8 or 12 s with equal probability. Setup takes 3 s. `failed_setup` includes
`late`, when setup cannot finish in time, as well as independent setup failures.
The hourly traffic, groupings, timing, setup draws, per-radio phases and transfer
randomness use separate keyed streams. A changed winner can change the exchange.

The reference has ten phones of each platform. The model uses Android's 10 s
period and 250 ms advertising. The other phone uses 11 s, shortened to 8 s
after a sighting or store for 60 s. Computers use 10 s, shortened to 8 s
after a sighting for 60 s. Assume 500 ms advertising for both. These are
energy-normalised periods. The model does not reproduce OS scanning, advertising
overrides, central jitter, concurrent links or application wakeups.

- `fast` uses 7.5 s on Android and 8 s elsewhere, with 250 ms advertising on
  powered nodes. `adaptive` uses those settings for 120 s after seeing a neighbour,
  storing any envelope or moving data or receipts. Reevaluate once a minute.
- `fair` waits up to 500 ms for a less recently called candidate after a call
  within 180 s. Normally phones call immediately and computers use 60 s.
  `retry` shortens the visible idle pause from 900 to 300 s. Retain the
  10 s early retry on local change and the normal failure backoff.
- `small` tries smaller envelopes first with random ties. `data_first` moves one
  DATA before the receipt batch. `tight` gives phones 16 slots and `newest`
  reverses the order among eligible victims at this capacity. These are
  counterfactual local policies. No identity or recipient information enters them.
- `mains` replaces two phones with powered computers using the always-on limits.
  `fixed` and `mobile` also add two identity-free carriers with 60 extra visits,
  staying in one group each or switching groups every four minutes. `mixed32`
  and `mixed8` change envelope capacity on all four powered devices. The
  `mixed_adaptive` case uses adaptive discovery with mobile carriers. `bounded`
  combines mobile carriers and fast discovery with at most four offers and
  four advertised room slots per direction on all participating honest devices.
- `--hostile` adds a source of 80 distinct small envelopes and a peer that
  refuses everything. Each visits one participant per minute. Neither stores
  incoming data. Count all copies of the flood admitted by honest nodes,
  including indirect copies, and all bytes exchanged with the refuser. These
  are offline measurements. No policy knows which labels are hostile.

Every run spends 148.608 estimated radio joules, including extra nodes.
This equals 20 radios at 12% scanning and 250 ms advertising. Each hostile
radio has 1/20 of that budget. Divide the remainder in proportion to preset
weights of 1 per phone and 1.5 per powered node. The harness sets each
local power allowance in advance. Scan duty is the remaining watts after
advertising divided by 0.0162 W. Debit setup and attempted bytes on both
ends from the final quiet 20 s each minute. This scheduled quiet time,
random scan and advertisement phases each minute, persistent labels for
one hour and extra carrier visits limit interpretation.

Seeds 100–129 explore alternatives. Seeds 1000–1059 test the fixed shortlist
independently. Compare `summary` changes against the named reference. Use
`changes.*.ci` for two-sided paired t intervals with a 95% Bonferroni family
per stage, covering both failure rates, all densities, all contrasts and
three clean and five hostile metrics. The raw `delivery` intervals are
descriptive and unadjusted. `confirmed_pct` counts receipts back at the
original sender per 100 generated messages by hour end. Low counts and
zero sample variance cannot establish equivalence. All intervals concern
random seeds only.

**Movement alone.** The [architecture comparison](../docs/ARCHITECTURE.md#where-a-carrier-helps)
pairs `mobile` with `fixed` on the same exploration seeds. Both add the same
two carriers and 60 visits. Only the group assignment changes. This is a
separate exploratory contrast. The standard exploration summary compares
each of these two rules with `base` and covers 15 contrasts (720 comparisons).

For the single movement contrast the 95% family covers 2 setup failure
rates × 3 densities × (3 clean + 5 hostile metrics) = 48 comparisons. For
each seed subtract fixed from mobile. The interval is the mean difference
± 3.644055 times the sample standard deviation of the differences divided
by √30 (two-sided Student t with 29 degrees of freedom). In sparse, clean
traffic the change in delivery at 20% failure was **+11.83 percentage points**
(7.47 to 16.20). At 50% failure it was **+4.17** (−0.23 to 8.56), consistent
with no change. Reproduce these two rows from `simulator/scripts/`.

```sh
python3 -B -c '
import policy_trial as p
for f in (.2, .5):
    m, b = ([p.run(s, "sparse", f, p.EXPLORE[k], False)
             for s in p.SEEDS["explore"]] for k in ("mobile", "fixed"))
    print(f, p.critical(30, 48), p.paired(m, b, "delivery_pct", p.critical(30, 48)))
'
```

`delivery_pct` counts delivery by the end of the hour. `wait_s` averages
time to delivery capped at 1,800 seconds across all messages, assigning the
cap to missing deliveries. All messages have at least that much follow-up.
`median_s` and `bytes_per_delivered` condition on success and can look better
when hard messages disappear. `peak_bytes` is the maximum raw envelope queue
size on one node. Transfer bytes count both directions once on the link.
