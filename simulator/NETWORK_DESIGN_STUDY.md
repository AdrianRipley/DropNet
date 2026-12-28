# Network design study

What should the next DropNet network look like? This study compares design choices in a simulated
town before they are written into the protocol. **All numbers are model output, not radio
measurements.** They are useful for comparing choices; they do not predict what real phones will do.

## Answers

These are historical 0.6.0-dev results. The campaign explicitly selects
`replay=True` to reproduce them. Near expiry and the observation boundary,
the original model can credit a late transfer, count an entire truncated
inventory or start a receipt delay early. The default town simulation now
checks those boundaries. A link can still reserve storage before completion.
Latency is conditional on delivery. The intervals describe individual
comparisons without adjustment for testing many variants.

"Data" is message bytes; "total" adds receipts, inventories and control bytes. Traffic is sent per phone per day.
± is a 95 % interval over 10 seeds. "pt" is percentage points.

1. **Hop limit: remove it.** Without the counter, delivery changes by +0.3 ± 0.7 pt (150 people),
   −0.1 ± 0.5 (60) and +0.3 ± 0.3 (400). Data grows by 2 % or less. Expiry, the queue and the seen-ID memory
   already stop copies: the longest delivered path was 9 to 19 hops long, depending on the case. With receipts, keeping the limit
   *costs* 1.6 MB, because copies stuck at the limit keep inventories different.
2. **Receipts: adopt them.** With today's queue of 512 at 600 messages/day in the area, delivery goes from 92.1 to 99.2 %
   (+7.1 ± 1.4 pt), delivery within 24 h from 57 to 75 %, data from 1.5 to 0.19 MB and total from 9.2 to 1.6 MB. The queue is no
   longer full. Senders learn of delivery within the 72 h for 95 % of messages, at a median of 27 h after writing.
   Receipts cost 39 kB, 2 % of the total. The 10-60 min delay performs almost like 2-20 min
   (delivery +0.02 ± 0.09 pt, confirmation 29 h instead of 27, total +0.27 MB).
   Part of the gain is simply room: a queue of 2048 *without* receipts reaches 98.2 %. Receipts on top of that add
   0.8 ± 0.4 pt, cut data by 37 % and use a third of the queue.
3. **Hidden recipient: affordable.** A recipient that keeps forwarding adds 0.7 % data without receipts
   (0.5 % with them). Without receipts and with a full queue it also costs 1.2 ± 0.9 pt of delivery; with receipts, nothing
   measurable (+0.02 ± 0.11).
4. **Fixed nodes: useful, not necessary.** At 150 people, 1 / 3 / 10 nodes add 2.0 / 3.4 / 6.7 pt to delivery within 24 h and save
   0.6 / 0.9 / 1.6 h at the median; delivery in 72 h was already 99 %. They help more in a group of 60
   (3.4 / 5.2 / 8.7 pt) and less in one of 400 (3 nodes: 1.0, 10 nodes: 2.8). With receipts their queue peaked below 450 copies on average,
   so 20,000 places were never needed at these loads.
5. **Phone queue: 2048.** 512 is enough at 600 messages/day in the area but not at 1,500 (91.4 % against 97.6 %).
   8192 gave exactly the results of 2048 up to 1,500 messages/day, and +0.3 pt at 3,000 (compared with difference-based inventories).
6. **Load: about 1,500 messages per day in the whole area**, because every phone carries everything. See below.
7. **iPhones in the pocket: tolerable.** With 30 % of such phones no effect on delivery was measurable. With 60 %, delivery within 24 h
   falls by 2.4 ± 1.2 pt and the median grows by 0.6 h; three fixed nodes more than recover it. With 60 people the
   loss is similar (2.9 ± 0.8 pt, 1.0 h).

### How much the network carries

Receipts, no hop limit, hidden recipient, queue 2048.

| People | Messages/day each | Messages/day, all | Delivered in 72 h | Within 24 h | Sender informed | Total per phone/day | Queue full |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 60 | 1 | 60 | 99.2 ± 0.9 % | 78 % | 94 % | 0.1 MB | 0 % of the time |
| 150 | 1 | 150 | 99.2 ± 0.7 % | 77 % | 95 % | 0.2 MB | 0 % of the time |
| 60 | 4 | 250 | 98.7 ± 1.2 % | 76 % | 94 % | 0.3 MB | 0 % of the time |
| 60 | 10 | 590 | 98.5 ± 1.4 % | 76 % | 95 % | 1.2 MB | 0 % of the time |
| 150 | 4 | 600 | 99.0 ± 0.8 % | 75 % | 95 % | 1.0 MB | 0 % of the time |
| 60 | 25 | 1,500 | 97.4 ± 2.1 % | 68 % | 92 % | 5.6 MB | 0 % of the time |
| 150 | 10 | 1,530 | 97.6 ± 0.9 % | 68 % | 92 % | 4.8 MB | 0 % of the time |
| 400 | 4 | 1,600 | 97.8 ± 0.5 % | 62 % | 91 % | 4.6 MB | 0 % of the time |
| 150 | 20 | 3,020 | 94.6 ± 1.2 % | 58 % | 87 % | 24.3 MB | 2 % of the time |
| 60 | 50 | 3,040 | 94.3 ± 2.9 % | 60 % | 87 % | 29.1 MB | 3 % of the time |
| 60 | 100 | 5,880 | 77.8 ± 3.9 % | 47 % | 70 % | 71.3 MB | 25 % of the time |

People × messages is what counts, not people alone. An honest sentence for the documentation is:
*"In simulation, one area carries about 1,500 short messages a day in total with about 97 % delivered in
three days: for example 400 people writing 4 a day, 150 writing 10, or 60 writing 25. Delivery usually takes
most of a day. This has not been tested with real phones."* With receipts but a queue of 512, use 600 a day. The network loses
a few points at 3,000 and is saturated at 6,000 (78 %, 71 MB per phone per day); traffic grows much faster than the number of messages. More than 400 people were not simulated.

### What was not asked but matters

- **Inventories, not messages, are most of the traffic**: 66 % at 600 messages/day, 85 % at 1,500, 95 % at 3,000. Sending only the
  differences between two inventories (assumed cost: 64 bytes plus 16 per differing ID) gives the same delivery with
  0.40 instead of 0.98 MB, 1.26 instead of 4.75 and 3.5 instead of 24.3.
- **The memory of seen IDs must hold every live ID.** At 600 messages/day about 1,800 IDs are live, more than today's 1024, so
  phones accept again copies they had already dropped. With a memory of 4096 and nothing else changed, data falls by
  two thirds (−0.99 ± 0.18 MB) and delivery rises by 1.8 ± 1.0 pt.
- **Relaying is the network.** With direct delivery only, 38.9 % arrive.
- **Worse radio** (half of the connections fail, 2.5 kB/s, slower discovery) hardly changes delivery in 72 h
  (+0.1 ± 0.1 pt and −0.2 ± 0.3 pt at 600 and 1,500 messages/day) but adds 60-70 min of radio time a day: contacts at home and at work are long enough to retry.

## Recommendations

| Choice | Recommendation |
|---|---|
| Hop counter | Remove it |
| Receipts | Yes, after a random 10-60 min: the longer delay costs almost nothing and should hide the recipient better (privacy was not measured) |
| Recipient | Keeps forwarding until the receipt |
| Phone queue | 2048 |
| Seen-ID memory | At least all live IDs, 4096 or more (1,500/day × 3 days = 4,500) |
| Receipt memory | About 3 days of traffic: up to 3,200 at 1,500 messages/day, about 220 kB. It needs a limit |
| Inventory | Send differences before allowing more load |
| Fixed nodes | Optional: 1-3 in the busiest places, first for small groups or many iPhones; 2,048-4,096 places are enough at these loads |

## Main comparison

150 people, 4 messages a day each (597 a day in all), queue 512. Every row uses the same people, movements and messages.

| Rules | Delivered in 72 h | Within 24 h | Median | Sender informed | Data MB | Receipts kB | Inventories MB | Total MB | Mean queue |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Today (11 hops, recipient stops) | 93.0 ± 1.9 % | 58.3 % | 18.6 h | | 1.46 | | 7.6 | 9.2 | 474 |
| No hop limit | 93.3 ± 1.6 % | 58.4 % | 18.4 h | | 1.49 | | 7.6 | 9.2 | 474 |
| + hidden recipient | 92.1 ± 1.8 % | 57.4 % | 18.6 h | | 1.50 | | 7.6 | 9.2 | 474 |
| + receipts, 2-20 min | 99.2 ± 0.8 % | 75.2 % | 16.4 h | 94.7 % | 0.19 | 39 | 1.3 | 1.6 | 339 |
| + receipts, 10-60 min | 99.2 ± 0.8 % | 74.9 % | 16.5 h | 94.0 % | 0.20 | 38 | 1.5 | 1.9 | 368 |
| Receipts, 11 hops | 99.1 ± 0.9 % | 75.1 % | 16.5 h | 94.8 % | 0.19 | 39 | 2.8 | 3.2 | 338 |
| Receipts, recipient stops | 99.1 ± 0.8 % | 75.6 % | 16.3 h | 95.0 % | 0.19 | 39 | 1.3 | 1.6 | 336 |
| No receipts, queue 2048 | 98.2 ± 1.1 % | 72.7 % | 16.8 h | | 0.30 | | 0.8 | 1.2 | 1,010 |
| Receipts, queue 2048 | 99.0 ± 0.8 % | 75.1 % | 16.4 h | 95.0 % | 0.19 | 39 | 0.6 | 1.0 | 338 |

`NETWORK_DESIGN_RESULTS.json` holds every case, metric, interval and paired difference.

## Method

`dropnet/town.py` builds a town, `dropnet/netdesign.py` runs one set of protocol rules in it,
`scripts/network_design.py` runs the paired campaign. Standard library only, everything in
memory, fixed seeds. The historical simulator (`core.py`, `experiments.py`) is not touched.

**Town.** 60, 150 or 400 people *who all run DropNet* (participants, not residents), 6 days, the
first weekday changing with the seed. Homes of 1-4 participants (mean about 2); 55 % workers, of
whom 40 % spend the working day out of town and meet nobody there; teams of 4-10; 20 % students in
classes of up to 20; bars, shops, bus stops and a park; visits to friends. Nodes can link only while
they are in the same place. In four days a person shares a place with about 14, 20 and 24 other
participants (60, 150, 400 people). Nobody meets while walking and walls stop everything: neighbours
in a block of flats never connect, which is pessimistic.

**Messages.** Each person writes to five others, one mostly: usually someone at home, one or two at
work or school, the rest anywhere. About 48 %, 43 % and 37 % of messages go to someone the author shares
a place with during those four days. 85 % are 262 bytes on air, 12 % 502 and 3 % 998. They expire after 72 h.
Rates are means; activity differs between people. Messages written on day 3 are measured, each for its full
72 h, while everybody keeps writing. Traffic and queues are averaged over days 3-6.

**Rules, from the 0.6.0-dev sources.** 56 offers and 32 new copies per encounter, no more relayed offers
after 4 refusals in a row, 90 s, 65,536 bytes per direction; 128 new copies per node in 10 min, with 8 kept
for each neighbour up to 512; relayed copies stay at most 48 h and can be replaced after 2 h, or earlier if
their neighbour holds the largest share; own messages are never evicted; one outgoing link only when no
other is open, at most 3 links; pauses from 10 s to 5 min, ended early by a new copy; own messages
first, hidden among relayed ones; hop count starting at 1-4 and sometimes not increased. The memory of seen
IDs is twice the queue (1024 for 512). Each encounter sends the full inventory, 4 bytes per known ID, unless
both are identical. An identified recipient ("today") does not carry its own copy.

**Assumed, not measured.** 5 kB/s useful, shared by both directions; 3 s to connect; 20 % of connections fail;
a neighbour is found after 1-9 s, or 1-30 s when nothing happened for a minute; every node is always on.

**Receipts.** 70 bytes, verifiable by any node, sent before messages, at most 256 per direction and
encounter, kept until the message expires. A receipt alone does not end a pause early. Forged receipts are
assumed impossible.

**Statistics.** 10 seeds per case. Variants of a comparison use the same people, movements and messages.
Values are means with 95 % Student intervals over seeds; differences are computed inside each seed.

## Repeat it

From `simulator/`, Python 3.11 or newer:

```sh
python3 -m unittest tests.test_netdesign             # hand-worked cases
python3 scripts/network_design.py run --group rules  # one comparison
python3 scripts/network_design.py run                # everything missing, 3 processes
python3 scripts/network_design.py report             # tables and a fresh timestamped JSON file
```

Runs are appended to `scripts/outputs/network-design/` (ignored by Git); an interrupted campaign resumes.
Most runs take 3-60 s; the busiest take up to 4 minutes. Close other programs first: timing depends on the machine, results do not.

## The program in the same town

`node/scripts/village.py` puts the real Python nodes, with their databases, keys, encounters, limits and pauses, into the
towns of this study. Only people, movements, clock and radio are invented. 30 people, 4 messages a day each, 4 days;
messages of 24 hours measured (121, 126 and 126); same people, movements and messages on both sides:

| Town (seed) | Delivered before the end: model / program | Within 24 h | Median hours | Sender informed |
|---:|---:|---:|---:|---:|
| 1 | 86.0 / 88.4 % | 48.8 / 48.8 % | 22.8 / 23.1 | 76.0 / 76.0 % |
| 2 | 95.2 / 96.0 % | 68.3 / 68.3 % | 10.5 / 10.5 | 84.9 / 84.1 % |
| 3 | 100 / 100 % | 80.2 / 80.2 % | 11.7 / 11.7 | 99.2 / 98.4 % |

The program uses the pauses of [ARCHITECTURE](../docs/ARCHITECTURE.md) §10, the model those of 0.6.0-dev. With the same
delivery they cut encounters per phone per day from about 1,480 to 580 (both ends counted) and traffic from about 130 to
65 kB. Every text appeared once, only at the person it was written for. So the simplified model describes the program
well; neither says how real radios behave.

```sh
python3 node/scripts/village.py --people 30 --days 4 --seed 2   # about 40 s, needs the packages of the node
```

## Limits

- Mobility and conversations are invented, not traces. One town generator, one measured day per seed. The intervals cover
  the variation between seeds, not errors in the model.
- Every node is always on and scanning. There is no battery, operating system restriction or crash; the iPhone case only
  forbids links between two iPhones unless one has the app open (about 5 % of the time).
- No links through walls or while walking (pessimistic); everyone in the same place is in range (optimistic), and
  nearby links do not slow each other down.
- Neighbours are recognised between encounters; real Bluetooth addresses rotate, which weakens pauses and
  per-neighbour fairness.
- Inventories are exact. The 640-byte-per-place quota is not modelled, only the number of places. Copies
  received during a link can be passed on a few seconds early.
- Fixed nodes keep the phone limits (128 copies in 10 minutes, 48 h stay) and only have more room. They were not tested above
  600 messages/day.
- Attacks were not simulated: no spam, forged receipts or malicious nodes. A receipt that deletes copies must be
  impossible to forge by anyone but the recipient.
- The cost of sending differences is an assumption, not an implementation.
