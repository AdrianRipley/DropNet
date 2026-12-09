# Local abuse limits: small flood scenario (2026-12-09)

**Small synthetic run, 5 seeds. Not a campaign, not BLE, not phones.**
Command: `cd simulator && python3 scripts/abuse_flood.py` (Python 3.15.2, defaults
`--seeds 5 --flood 2000`).

Setup: 10 honest nodes, 300 random contacts in 3600 s (30 s, 2000 B/s, 60000-byte
budget), horizon 4000 s, epidemic policy. 20 honest messages (TTL 3600 s). The attacker M
(unlimited store) creates 2000 messages of 200 bytes at t=0, TTL 10^7 s, hop limit 255,
addressed to Z, a node with no contacts, so honest relays can only carry them.
Limits on: `StoreLimits(max_messages=64, max_ttl=7200, max_hop_limit=16, evict=True)`,
65,536-byte queue, `encounter_max_messages=16`; `shuffle` adds a seeded random offer order.

### Run 1: ranked eviction (commit 355a6e5, superseded)

| flood | limits | honest delivered per seed (/20) | max honest peak bytes | max honest queue entries at end | flood copies held at end (all honest nodes) |
|---|---|---|---|---|---|
| 0 | off | 20,20,20,20,20 | 2040 | 9 | 0 |
| 0 | on | 20,20,20,20,20 | 2040 | 9 | 0 |
| 0 | on+shuffle | 20,20,20,20,20 | 2040 | 9 | 0 |
| 2000 | off | 6,5,4,5,4 | 60812 | 206 | 2020 |
| 2000 | on | 20,20,19,20,20 | 18944 | 64 | 620 |
| 2000 | on+shuffle | 20,19,19,20,19 | 18944 | 64 | 620 |

### Run 2: relayed copies never evict relayed copies (current)

After external review: with ranked eviction every ranking field is sender-chosen,
so a max-TTL flood wins every contest. Now a full queue rejects relayed copies, and
only locally created messages displace relayed ones. Same command, same seeds.

| flood | limits | honest delivered per seed (/20) | max honest peak bytes | max honest queue entries at end | flood copies held at end | evictions | storage rejections |
|---|---|---|---|---|---|---|---|
| 0 | off / on / on+shuffle | 20 in every run | 2040 | 9 | 0 | 0 | 0 |
| 2000 | off | 6,5,4,5,4 | 60812 | 206 | 2020 | 0 | 0 |
| 2000 | on | 20,20,20,20,20 | 17780 | 58 | 503,544,519,485,490 | 0 | 4228,5211,3913,4539,3574 |
| 2000 | on+shuffle | 20,20,19,20,20 | 18168 | 61 | 564,572,559,504,536 | 3,5,1,0,2 | 11258,13860,10359,8396,8041 |

Run 2 is at least as good as run 1 here, with fewer flood copies held. Its weakness
is different. Once a queue is full of flood copies, a new honest relayed copy is
rejected until flood copies expire (up to `max_ttl` after admission). Here honest
messages are created early (0..600 s) and queues mostly stay below 64 entries, so
this scenario does not stress that case. The node-wide Android cap (128 relay copies
per 10 min) is not modelled in the simulator.

Run 1 notes (below) still describe the per-encounter quota finding.

Without a flood, the limits never bind (identical results). Under the flood, honest
store entries stay at the 64-entry cap and honest delivery stays near the no-flood
level. Random offer order did not help in this scenario, so it is not used on Android.

Observations:
- With limits off, the flood fills honest stores to ~61 KB and honest delivery
  falls to 4-6/20; plausibly because the flood uses up contact byte/time budgets (not
  isolated in this run).
- An earlier version counted every offered copy, duplicates included, against the
  per-encounter quota. With the flood that dropped honest delivery to 0-1/20, worse
  than having no limits. The quota now counts only newly stored relay copies.
  A quota counting the wrong thing can make a flood worse.
- The flood still takes most of the queue (620 of at most 640 entries are flood copies), and
  an attacker who chooses the best eviction rank (maximum TTL) wins eviction contests.
  Honest delivery holds up here because honest messages are few and the contacts are
  dense. That will not hold for every load.

Not covered: Sybil attackers (many identities/devices), attackers that adapt to the limits,
radio-level jamming, real phones. These limits bound resources; they do not authenticate anyone.
