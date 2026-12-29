# Which copies survive a full store?

**A flood can remove every earlier carried copy and leave all five local
writes.** The [small-visit study](#small-visits-and-local-writes) below
shows when this happened. A neighbour that recognises its own load could
infer authorship from the surviving offers. The measurements cover
storage and a subsequent handoff to an empty receiver. They do not measure
an observer's ability to identify authors.

In the original study with 64 envelopes per visit and no local writes,
a clean phone in sparse traffic received
32.93 honest copies out of 64 with a fixed load label and just 2.20 with a
fresh label per visit. None of the four alternatives reliably improved that
second result. One device can still crowd out useful copies. An honest bridge
may look exactly like one prolific source. This offline study of protocol 4
changes no client defaults.

## Original study without local writes

One relay starts with 600 honest copies spread over 20 temporary giver labels,
an empty admission history and no local writes. There are 48 ten-minute windows.
One synthetic load supplies fresh copies up to the 64-place link limit every
30 seconds for eight hours, using one label throughout or a fresh one each visit.
Honest visits offer ten each, 15 seconds after a load visit. Each window picks
eight distinct slots and eight distinct labels from 24 other labels. Sparse uses
only the first pair. Dense uses all eight. Honest labels can recur across windows.
The schedule supplies labels directly. A link may forget a label earlier, or
group several givers under one label.
All arrivals in a visit have one timestamp. The first visit is ten minutes after
initialisation. The schedule assumes completed one-way opportunities, even after
idle visits. It ignores discovery, retry pauses, reverse traffic and airtime.

Without competing arrivals, an empty phone admits **1,536** copies from the fixed
label or **1,664** with changing labels in the first hour. Both first reach 2,048
at 71 min 30 s. The shared limit of 512 attempts is distinct from the 256 ordinary
stores. An unused reservation is returned. Charging every link its full room after
refusals would give the wrong result.

## Original results

The relay filled in every baseline run. Counts are means across 30 paired
seeds. The relay sees 480 fresh honest copies in sparse visits or 3,840 in
dense visits. “Kept” counts honest copies still present after eight hours.
“Out” counts honest copies among 64 actually stored by an empty phone in
one complete encounter with the relay. “New” excludes the initial 600.
The last column counts encounters with no honest copy at all.

| Load | New admitted | Initial kept | New kept | All kept | All out | New out | Zero out / 30 |
|---|---:|---:|---:|---:|---:|---:|---:|
| fixed sparse | 466.73 | 600.00 | 466.73 | 1,066.73 | 32.93 | 14.40 | 0 |
| changing sparse | 214.17 | 20.00 | 48.87 | 68.87 | 2.20 | 1.47 | 4 |
| fixed dense | 3,563.33 | 600.00 | 1,388.57 | 1,988.57 | 62.07 | 43.83 | 0 |
| changing dense | 761.77 | 20.00 | 70.80 | 90.80 | 2.60 | 1.93 | 3 |

The next table gives changes in honest copy counts from the same seed's
baseline, with adjusted 95% intervals. Zero alone means all paired differences
were zero. **Reserve** holds the last eighth of the store for labels with fewer
than eight copies. **Slow** cuts admissions as occupancy rises. **Random**
changes which eligible copy is evicted. **Variety** changes only the outgoing
sample, taking one per giver per round.

| Load | Change | New admitted | All kept | All out |
|---|---|---:|---:|---:|
| fixed sparse | reserve | −297.07 [−305.06, −289.07] | −297.07 [−305.06, −289.07] | −7.97 [−12.25, −3.68] |
| fixed sparse | slow | −456.80 [−460.91, −452.69] | −456.80 [−460.91, −452.69] | −14.40 [−17.64, −11.16] |
| fixed sparse | random | 2.30 [0.40, 4.20] | 2.30 [0.40, 4.20] | −0.17 [−4.19, 3.86] |
| fixed sparse | variety | 0 | 0 | 29.63 [26.74, 32.53] |
| changing sparse | reserve | −11.60 [−16.19, −7.01] | 0 | −0.10 [−1.28, 1.08] |
| changing sparse | slow | −200.47 [−210.30, −190.63] | 8.93 [0.53, 17.33] | −0.10 [−1.44, 1.24] |
| changing sparse | random | 10.43 [8.12, 12.74] | 12.10 [9.77, 14.43] | −0.50 [−1.94, 0.94] |
| changing sparse | variety | 0 | 0 | 0.03 [−1.39, 1.45] |
| fixed dense | reserve | −3,280.07 [−3,312.05, −3,248.08] | −1,105.30 [−1,118.25, −1,092.35] | −31.67 [−35.07, −28.27] |
| fixed dense | slow | −3,473.80 [−3,507.95, −3,439.65] | −1,299.03 [−1,311.58, −1,286.48] | −39.83 [−43.52, −36.14] |
| fixed dense | random | 37.90 [30.41, 45.39] | −0.17 [−0.45, 0.12] | −0.13 [−1.60, 1.33] |
| fixed dense | variety | 0 | 0 | 0.50 [−0.59, 1.59] |
| changing dense | reserve | −117.63 [−125.68, −109.59] | 0.20 [−0.21, 0.61] | 0.57 [−1.17, 2.31] |
| changing dense | slow | −629.53 [−652.94, −606.12] | 43.10 [30.98, 55.22] | 1.47 [−0.42, 3.36] |
| changing dense | random | 117.53 [110.23, 124.84] | 10.63 [8.98, 12.29] | 0.77 [−1.10, 2.63] |
| changing dense | variety | 0 | 0 | 0.20 [−1.41, 1.81] |

A single source can still consume most slots and handoffs, including with
the reserve. Fresh labels qualify for the same protection as rare honest
visitors. With changing labels, no alternative showed a clear increase in
honest copies on the next phone at both rates.

* With changing labels, random eviction retained more **initial** copies in sparse visits (34.43
  versus 20) but fewer new ones (46.53 versus 48.87). It also raised evictions
  from 5,255 to 5,462 on average. Its increase of 12.10 honest survivors would
  correspond to only 0.38 extra copies in an ideal uniform sample of 64.
* Slowing admission also preserved older copies. In sparse visits under changing
  labels it reduced new honest handoffs by 1.20 [0.25, 2.15] and left at least
  one visiting honest label with zero admissions in every run.
* Variety helped against a fixed label in sparse visits. Under dense visits with
  that same fixed label it reduced new honest handoffs by 9.97 [5.89, 14.05].

### Cost with only honest arrivals

The bridge brings 64 copies from one group every ten minutes for eight hours.
The empty phone represents the second group. The crowd has 40 labels offering
eight each per ten minutes for 80 minutes. Return starts with 1,792 live copies
after 24 hours away, then 16 labels offer 64 each per ten minutes for 30 minutes.
The traveller offers four batches of 64 per ten minutes under one label for
80 minutes. Visits are evenly spaced and label order is shuffled each window.

All 64 copies in each handoff were honest, so the two numbers in each cell are **new copies
admitted by the relay / new copies passed to the empty phone**.

| Case | Base | Reserve | Slow | Random | Variety |
|---|---:|---:|---:|---:|---:|
| bridge | 3,072.0 / 44.90 | 1,192.0 / 42.53 | 3,072.0 / 44.90 | 3,072.0 / 45.50 | 3,072.0 / 3.03 |
| crowd | 1,583.2 / 45.67 | 1,192.0 / 42.43 | 1,064.0 / 42.10 | 1,583.2 / 43.33 | 1,583.2 / 42.93 |
| return | 862.1 / 25.03 | 128.0 / 4.60 | 192.0 / 5.97 | 862.4 / 23.47 | 862.1 / 28.07 |
| traveller | 1,448.0 / 45.37 | 1,192.0 / 41.80 | 1,064.0 / 40.93 | 1,448.0 / 45.37 | 1,448.0 / 3.03 |

Variety cost the bridge 41.87 [38.56, 45.17] new handoffs and the traveller
42.33 [39.37, 45.30]. In the crowd it increased distinct givers represented
by 19.57 [18.01, 21.12] but cut new handoffs by 2.73 [0.10, 5.36].
On return, reserve and slow lost 20.43 [16.69, 24.17] and 19.07 [15.29,
22.84] new handoffs respectively. A phone cannot rely on distinguishing
a returning bridge from persistent unwanted traffic by volume alone.

## Small visits and local writes

A second study uses the current phone policy only. The same 600 carried
copies and empty admission history now start alongside five local writes.
The schedules above still give 960 load visits over eight hours, one every
30 seconds. Only the supply per load visit changes. Sparse visits offer ten
honest copies per window and dense visits offer eighty.

These are descriptive means over 30 paired schedules and handoff seeds
(7100–7129). “Initial” counts the earlier 600 and “new” counts later honest
arrivals. “Left” counts copies at the relay. “Out” counts copies received
in the following exchange with an empty phone, out of 64 total. The load
accounts for the rest of each handoff. **All five local writes survived
in every run.** They can be offered but the random sample may miss them.

| Load | Batch | Initial left | New left | Load left | Initial out | New out | Own out |
|---|---:|---:|---:|---:|---:|---:|---:|
| changing sparse | 1 | 600.00 | 480.00 | 960.00 | 17.53 | 14.97 | 0.37 |
| changing sparse | 2 | 58.33 | 64.67 | 1920.00 | 2.10 | 2.03 | 0.07 |
| changing sparse | 4 | 20.00 | 49.03 | 1973.97 | 0.63 | 1.10 | 0.13 |
| changing sparse | 8 | 20.00 | 48.70 | 1974.30 | 0.53 | 1.63 | 0.17 |
| changing sparse | 64 | 20.00 | 48.73 | 1974.27 | 0.83 | 1.53 | 0.17 |
| fixed sparse | 1 | 600.00 | 480.00 | 960.00 | 17.53 | 14.97 | 0.37 |
| fixed sparse | 2 | 600.00 | 480.00 | 963.00 | 18.50 | 15.67 | 0.27 |
| fixed sparse | 4 | 600.00 | 480.00 | 963.00 | 18.97 | 14.50 | 0.13 |
| fixed sparse | 8 | 600.00 | 480.00 | 963.00 | 18.50 | 14.60 | 0.17 |
| fixed sparse | 64 | 600.00 | 466.77 | 976.23 | 19.33 | 13.90 | 0.20 |
| changing dense | 1 | 482.50 | 600.50 | 960.00 | 15.10 | 19.13 | 0.10 |
| changing dense | 2 | 50.50 | 72.50 | 1920.00 | 1.37 | 1.87 | 0.17 |
| changing dense | 4 | 20.00 | 69.57 | 1953.43 | 0.60 | 2.47 | 0.10 |
| changing dense | 8 | 20.00 | 70.63 | 1952.37 | 0.70 | 2.27 | 0.27 |
| changing dense | 64 | 20.00 | 70.70 | 1952.30 | 0.77 | 1.87 | 0.20 |
| fixed dense | 1 | 600.00 | 1383.77 | 59.23 | 18.30 | 43.83 | 0.07 |
| fixed dense | 2 | 600.00 | 1383.77 | 59.23 | 16.97 | 45.00 | 0.17 |
| fixed dense | 4 | 600.00 | 1383.80 | 59.20 | 18.20 | 43.67 | 0.17 |
| fixed dense | 8 | 600.00 | 1383.80 | 59.20 | 19.07 | 43.07 | 0.10 |
| fixed dense | 64 | 600.00 | 1383.77 | 59.23 | 17.73 | 44.23 | 0.10 |

At one load envelope per visit in sparse traffic, all 600 earlier copies
survived and the store still had three places free. At two, only 58.33 of
them survived on average with changing labels, compared with 600 under a
fixed label. At four or more with changing labels, 20 survived in every
mixed run. None of the 600 mixed runs lost all the initial copies. The
control below shows why the policy cannot guarantee a minimum.

### Without other arrivals

As a separate control, give the relay 1,080 visits with a different label
every time and no other visitors. That takes three hours at ten-second
intervals and nine hours at thirty-second intervals. This deterministic
count uses the in-memory store model only, with the same initial conditions.
There is no handoff or random draw in this control.

| Batch | Initial left at 3 h | Own left at 3 h | Initial left at 9 h | Own left at 9 h |
|---|---:|---:|---:|---:|
| 1 | 600 | 5 | 600 | 5 |
| 2 | 0 | 5 | 0 | 5 |
| 4 | 20 | 5 | 20 | 5 |
| 8 | 20 | 5 | 20 | 5 |
| 64 | 39 | 5 | 20 | 5 |

Two copies per visit removed all 600 earlier carried copies in both schedules.
Once the store is full, a large group tends to lose a copy first. When
groups are small, even a lone copy can meet the two-hour rule. Flooding
with the largest allowed batch need not cause the most damage. One copy
per visit here never fills the store.

Local writes remain eligible for offers until ordinary removal, such as
confirmation or expiry. A visitor that recognises its load could attribute
other surviving offers to this device, especially in the absence of other
arrivals. The counts measure selective retention. They do not measure
an observer's accuracy or how often these visits could take place.

### Replay with local writes

From `simulator/`, run the mixed cases, then the control. Each JSON gives
`means`, per-seed `runs` and `none_left` (runs losing all initial copies).
Seed 7100 in each mixed case also checks every store decision, surviving
IDs and labels, and inventory including remembered IDs against SQLite.

```sh
out=$(mktemp -d)
for c in changing_sparse fixed_sparse changing_dense fixed_dense
do
    for b in 1 2 4 8 64
    do
        python3 -B scripts/store_trial.py "$c" --batch "$b" > "$out/$c-$b.json" || exit 1
    done
done
cd scripts
python3 -B -c 'import store_trial as t
for seconds in (10, 30):
    for batch in t.BATCHES:
        h = t.Holding("base", 7100)
        for i in range(605):
            h.carry((0, i), f"prior{i % 20}" if i < 600 else None)
        for visit in range(1, 1081):
            h.receive(visit * seconds * 1000, str(visit), batch)
        print(seconds, batch, sum(ms == 0 and i < 600 for ms, i in h.live),
              sum(v is None for v in h.live.values()))'
```

## Local decisions

The common input is the temporary label assigned by the receiving link. A
recipient checks a message writer's signature privately after opening. This tells a
relay nothing about the last hop. [HELLO](../protocol/SPEC.md#7-links) has no
authenticated peer identity. A known-device reserve has **no observable eligible
class** here. Treating every label as unknown would strand the reserve, or leave
the baseline unchanged if anyone can borrow it. A recognisable contact signal
would introduce a new linkage risk. No such signal, durable identity or simulated
knowledge of trust is used.

### Common rule and alternatives

For Bluetooth reception use the existing profiles below. The small carrier row
uses the default C build. The experiment uses the phone row only. Each alternative
changes one decision.

| Profile | Capacity C | Room R | Attempts T | Per label P | Ordinary stores S | Extra share Q | Store ceiling U | Remembered IDs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Phone | 2,048 | 64 | 512 | 256 | 256 | 8 | 512 | 4,096 |
| Always on | 20,000 | 256 | 4,096 | 2,048 | 2,048 | 32 | 4,096 | 40,000 |
| Small carrier | 32 | 16 | 64 | 32 | 32 | 4 | 64 | 64 |

Keep attempts and successful stores in the rolling interval `(now − 600000, now]`
using elapsed time. Include open reservations when calculating room. Keep expiry,
receipts, files, local sends, private opening and ACK handling as in
[sections 8 and 11](../protocol/SPEC.md). Only relayed envelopes count in
`group`. Own sends use space but never become candidates for eviction.

```text
on link with label g
    left = min(R, T - all charged attempts, P - charged attempts for g)
    reserve largest power of two <= left, or 0 if left < 4
    release unused attempts on close

on DATA with label g
    if already known: return KNOWN without charging an attempt, holding the reservation until close
    consume one reserved attempt
    if outside live interval: return REFUSED
    n = stores in window
    if n >= U or (n >= S and stores for g in window >= Q): return REFUSED
    used = number of carried envelopes
    mine = group[g].size or 0
    if rule == reserve and used >= floor(7*C/8) and mine >= Q: return REFUSED
    if rule == slow:
        if used >= floor(3*C/4) and n >= floor(S/4): return REFUSED
        if used >= floor(C/2) and n >= floor(S/2): return REFUSED
    if used == C:
        largest = maximum relay group size, or refuse if none
        if largest > mine + 1:
            eligible = every relay copy in groups of size largest
        else:
            eligible = relay copies at least 7200000 ms old by local arrival
                       in groups of size >= mine
        if empty: return REFUSED
        if rule == random: remove one uniformly drawn eligible copy
        else: remove oldest eligible copy
        remember removed ID if there is space
    commit replacement and new copy together
    record one store for g
    return STORED

after receipts, from still carried missing IDs
    normally: sample uniformly without replacement, up to peer room
    variety: shuffle each giver's list
             while room remains and lists remain:
                 shuffle nonempty labels afresh
                 take one per label until room runs out
                 discard empty lists
```

When applying the alternatives to other profiles use the fractions of C and S
shown above and each profile's Q. Arrival ties use insertion order in the study.
Existing clients differ on ties. C rounds birth up to a minute and current time
down. Variety groups only
relayed copies in this experiment. Giving local writes a recognisable group
would risk exposing them to a repeat visitor. It would also require reviewing
the random offer policy in section 8. No implementation change is proposed.

### Shared checks for Kotlin, Swift, Python and C

Use synthetic labels and distinct, live IDs. Test at a common whole minute unless
a boundary is specified. These are logic examples, independent of wire vectors.

1. With attempts outside the window, room is R. With three free attempts it is
   zero. A reservation of eight with one known, two refused and one stored
   leaves three charged attempts and one store after close. At exactly 600,000 ms
   after the events both counts clear.
2. With S stores, a label at Q−1 may store one more. At Q, refuse. At U, refuse
   even a fresh label. For the phone, four visits of 64 from different labels
   followed by a fifth fresh label yield eight stores on that fifth visit.
   With four outstanding and four consecutive refusals, a full pipeline sends
   15 DATA on that visit. The same label throughout gets zero room on visit five.
3. At exactly floor(7C/8) occupied, reserve admits a new copy if this giver
   has Q−1 copies and refuses it at Q. One place below the threshold both pass. With slow admission,
   at half full refuse store S/2 + 1, at three quarters refuse S/4 + 1. Start
   each fixture with sufficient attempt room and no other constraint.
4. Fill with three copies from A, one from B and singletons for the remainder.
   A new B displaces the oldest A even if young. Random may remove any A only.
   An incoming A must wait until an A is two hours old. At exactly two hours,
   if only one A qualifies, both rules pick it. Remember the evicted ID but
   never offer it. Where supported, include an older local write in place of
   one singleton and verify it survives.
5. For eligible lists of lengths 5, 2 and 1 and room four, variety takes from
   all three before repeating. The fourth comes from the first or second list.
   No duplicates. Baseline may choose any four distinct eligible IDs.

## Original study replay and shared limits

From `simulator/` in a full checkout, run each scenario separately.

```sh
out=$(mktemp -d)
for case in fixed_sparse changing_sparse fixed_dense changing_dense bridge crowd return traveller
do
    python3 -B scripts/store_trial.py "$case" > "$out/$case.json" || exit 1
done
python3 -B -m unittest discover -s tests -p test_store_trial.py
```

To replay any one baseline seed against SQLite, from `simulator/scripts/` run
`python3 -B -c "import store_trial as t; print(t.yardstick('changing_sparse', 7100))"`.
This also reports the variety handoff from that same store.

The [script](../simulator/scripts/store_trial.py) imports the sibling Python
`Budget`, eviction thresholds and offer sampler. In the original study, for seeds 7100, 7110
and 7120 in each scenario it also runs the unmodified SQLite `Store.carry` for the
baseline in one transaction. It rejects any difference in acceptance, final
carried IDs and labels, or inventory including remembered IDs. Other repeats
use the same arrival-ordered in-memory projection. The model generates only
unique 501-byte public envelopes expiring at hour 72. No duplicate, private
opening, receipt, restart or expiry changes the load. Synthetic bodies have
no private meaning. A refusal cannot become an acceptance later in the same
visit with constant time, a single giver and fresh IDs. The input shortcut
therefore stops after seven refusals or exhaustion of room or supply.

The final handoff uses the two Python encounter engines in
[the energy trial](../simulator/scripts/energy_trial.py) and an empty receiver
with phone limits. Both clocks are rebased to zero for that isolated exchange.
All IDs remain live. A shared budget of 60 s at 2,500 bytes/s is sufficient.
The run fails on a cut exchange or unexpected total. The count measures storage
at one more hop. It says nothing about readership, reach across several hops,
power, background execution, or whether the assumed visit rates are sustainable.

Each JSON contains per-seed counts, source hashes and versions. `full_ms` is the
first fill time since initialisation or null. `least` is the minimum new
admissions across visiting honest labels. `attempts` includes refusals.
`evictions` excludes every other kind of removal. Seeds 7100–7129 pair visits and
offer seeds across rules. Random eviction has a separate stream. Different
pools can change the draws. In the original study, `intervals` reports individual 95% Student intervals
over seeds. `changes` uses paired differences against base and a Bonferroni
95% family across 8 scenarios × 4 alternatives × 5 measures (critical value
4.090773, 29 degrees of freedom). The measures are new admissions, total honest
survivors, honest copies out, new honest copies out and distinct honest givers
represented in the handoff. These are approximate intervals for seed
variation. Repeated constants do not establish equivalence or cover model bias.
