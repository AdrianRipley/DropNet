# Participation study

What changes when more or fewer people lend their phones to the messages of others, and what is left when many
phones go silent? This study changes only that, in the simulated towns of the
[network design study](NETWORK_DESIGN_STUDY.md). **All numbers are model output, not radio measurements.** The people
and their habits are invented, and no phone has confirmed anything written here.

The campaign replays the historical model with `replay=True` to preserve the published
results. The timing limitations described in the [network design study](NETWORK_DESIGN_STUDY.md)
also apply here. Its delivered-only latency differs from the wait measure here, where a missing
message counts as an infinite wait. Intervals are per comparison across ten towns.

## Answers

Ten towns of 400 people. In every run of a town the same 120 messages go from the same authors to the same recipients.
± is a 95 % interval over the ten towns.

1. **Those who carry are the network.** If nobody carries for others, author and recipient have to meet, and 34 of 100
   messages arrive within 72 hours. With one person in five carrying it is 57, with half the town 93, with everybody
   more than 99.
2. **With more people messages also arrive sooner.** The median wait is 28 hours with half the town, 21 with three in
   four and 19 with everybody. That last step adds little to what arrives in 72 hours (+1.2 ± 1.5 points), but
   10.7 ± 4.1 points to what arrives in 24.
3. **One in ten is very few people.** It means 40, and in these towns 33 to 39 of them are the authors and recipients
   themselves. 41 of 100 messages arrive, 7 more than without any help.
4. **Losing phones costs messages but does not stop the others.** Everybody takes part; then, at the midnight after the
   messages were written, half of the phones go silent for good, drawn at random but never a recipient's. 84 of 100
   messages arrive in all: 31 had arrived before that midnight, and 77 % of the others arrive after it. With three in
   four phones gone it is 63.
5. **Losing the phones that meet most people is worse, at least when half are gone.** Then it costs another 6.5 ± 3.8
   points within 24 hours and 6.9 ± 5.9 hours of median wait. Within 72 hours the difference, 4.7 ± 5.6 points, is not
   clear, and at 25 % none is.
6. **More messages cost some speed.** With the other messages of the town too, about 820 a day in all, 6.0 ± 2.7 points
   fewer arrive in 24 hours and the median wait grows by 1.3 ± 0.5 hours. In 72 hours the change is −1.1 ± 1.2 points.
   Heavier loads were not tried here.

## Results

The median is the wait of the 61st of the 120 messages to arrive, averaged over the ten towns. Where fewer than 61
arrive in some town there is none. In the third table the phones of the recipients never go silent.

### More people carry

| | People | In 72 h | In 24 h | Median wait |
|---|---:|---:|---:|---:|
| Nobody: author and recipient must meet | 400 | 34.3 ± 7.1 % | 24.8 ± 6.4 % | no median in 10 of 10 towns |
| One in ten | 40 | 41.3 ± 9.9 % | 25.2 ± 6.8 % | no median in 7 of 10 towns |
| One in five | 80 | 57.4 ± 11.5 % | 28.2 ± 6.3 % | no median in 2 of 10 towns |
| Three in ten | 120 | 77.9 ± 7.8 % | 30.5 ± 6.9 % | 47.7 ± 6.6 h |
| Half the town | 200 | 92.7 ± 5.7 % | 42.4 ± 8.1 % | 28.3 ± 4.7 h |
| Three in four | 300 | 98.2 ± 2.4 % | 58.4 ± 6.5 % | 21.4 ± 2.3 h |
| Everybody | 400 | 99.5 ± 1.1 % | 69.1 ± 6.3 % | 19.1 ± 1.8 h |

### The same groups, with other messages too

| | People | In 72 h | In 24 h | Median wait |
|---|---:|---:|---:|---:|
| One in ten, 49 messages a day | 40 | 41.3 ± 9.9 % | 25.2 ± 6.8 % | no median in 7 of 10 towns |
| One in five, 73 messages a day | 80 | 57.4 ± 11.5 % | 28.2 ± 6.3 % | no median in 2 of 10 towns |
| Half the town, 232 messages a day | 200 | 92.2 ± 5.9 % | 41.5 ± 7.9 % | 29.1 ± 4.8 h |
| Everybody, 819 messages a day | 400 | 98.4 ± 1.4 % | 63.1 ± 6.2 % | 20.3 ± 2.0 h |

### Phones go silent for good

| | People | By that midnight | In 72 h | In 24 h | Median wait |
|---|---:|---:|---:|---:|---:|
| None | 400 | 31.2 ± 5.1 % | 99.5 ± 1.1 % | 69.1 ± 6.3 % | 19.1 ± 1.8 h |
| 25 %, at random | 400 | 31.2 ± 5.1 % | 96.6 ± 1.9 % | 58.5 ± 6.0 % | 21.8 ± 2.4 h |
| 50 %, at random | 400 | 31.2 ± 5.1 % | 84.0 ± 4.3 % | 49.0 ± 4.7 % | 26.6 ± 5.1 h |
| 75 %, at random | 400 | 31.2 ± 5.1 % | 62.8 ± 10.2 % | 39.9 ± 6.4 % | no median in 2 of 10 towns |
| 10 %, starting from those that meet most people | 400 | 31.2 ± 5.1 % | 98.8 ± 1.3 % | 64.0 ± 6.0 % | 20.1 ± 1.7 h |
| 25 %, starting from those that meet most people | 400 | 31.2 ± 5.1 % | 95.9 ± 1.8 % | 57.3 ± 6.6 % | 22.8 ± 3.9 h |
| 50 %, starting from those that meet most people | 400 | 31.2 ± 5.1 % | 79.3 ± 6.1 % | 42.5 ± 7.2 % | 33.5 ± 9.7 h |

### Differences inside each town

| Change | In 72 h | In 24 h | Median wait |
|---|---:|---:|---:|
| One in ten carry, instead of nobody | +7.0 ± 4.4 points | +0.5 ± 0.8 points | no median |
| One in five carry, instead of nobody | +23.1 ± 6.8 points | +3.5 ± 2.2 points | no median |
| Three in four carry, instead of half | +5.6 ± 4.6 points | +16.0 ± 3.5 points | −6.9 ± 2.5 h |
| Everybody carries, instead of three in four | +1.2 ± 1.5 points | +10.7 ± 4.1 points | −2.4 ± 1.1 h |
| Everybody carries, with other messages too | −1.1 ± 1.2 points | −6.0 ± 2.7 points | +1.3 ± 0.5 h |
| 25 % go silent at random, instead of none | −2.9 ± 2.0 points | −10.6 ± 3.6 points | +2.7 ± 1.1 h |
| 50 % go silent at random, instead of none | −15.5 ± 3.6 points | −20.1 ± 4.0 points | +7.5 ± 3.8 h |
| 25 %: those that meet most people, instead of at random | −0.7 ± 1.5 points | −1.2 ± 4.5 points | +1.0 ± 2.2 h |
| 50 %: those that meet most people, instead of at random | −4.7 ± 5.6 points | −6.5 ± 3.8 points | +6.9 ± 5.9 h |

`PARTICIPATION_RESULTS.jsonl` holds the 180 runs, one per line, also with what arrived in 12 hours and by the first
midnight.

## Method

`scripts/participation_study.py` runs the model of `dropnet/netdesign.py` in the towns of `dropnet/town.py`. The
[network design study](NETWORK_DESIGN_STUDY.md#method) describes both, with their assumptions.

**Towns.** Seeds 0 to 9, 400 people, six days. Homes, jobs, visits and movements are the same in all runs of a town.

**Messages.** Twenty pairs of author and recipient are drawn from the messages that the town would write. 81 of the 200
pairs are ever in the same place during the six days. In every pair the author writes six messages, at random times
between 7 and 23 of the third day. They expire after 72 hours. In the second table the other messages of the town travel
too, if author and recipient both take part, so the smaller groups write much less.

**Who takes part.** The correspondents always do. The others join in an order that is random but fixed for each town, so
larger groups contain the smaller ones. Whoever does not take part neither writes nor carries. In the first row, where
nobody carries for others, it makes no difference how many other phones are on.

**Phones that go silent.** They stop at midnight, at the end of the third day, and take their copies with them. A
recipient is never among them; an author can be. The random order is one for each town. The last three rows start from
the phones that share a place with most different people over all six days, which nobody would know so early.

**Rules.** Those recommended by the network design study and adopted by protocol 4: no hop count, a recipient that keeps
carrying, receipts, 2,048 places, comparison by differences. In some details the model is older than
[protocol 4](../protocol/SPEC.md): receipts leave after 2 to 20 minutes instead of 10 to 60 (in the other study the
longer delay changed delivery by +0.02 ± 0.09 points), copies carried for others are dropped after 48 hours, a phone
accepts 32 new copies per encounter and 128 in ten minutes instead of 64 and 256, messages have the older sizes of 262,
502 or 998 bytes and live exactly 72 hours, and pauses are those of 0.6.0-dev. What it costs two phones to compare their
copies is an estimate.

**Statistics.** Means with 95 % Student intervals; differences are taken inside each town. An interval can pass 100 %
because it is symmetric.

## Repeat it

From `simulator/`, with Python 3.11 or newer and nothing else:

```sh
python3 scripts/participation_study.py run --only share --seeds 1   # one town, 20 seconds
python3 scripts/participation_study.py run --jobs 6                 # all 180 runs, about 12 minutes on a laptop
python3 scripts/participation_study.py report                       # the tables of this page
python3 -m unittest tests.test_participation_study
```

`run` adds its runs to `scripts/outputs/participation/` (ignored by Git), resumes if interrupted and says how many are
equal to the published ones.

## Limits

- The [limits of the other study](NETWORK_DESIGN_STUDY.md#limits) all apply: invented movements, phones always on and
  scanning, no battery, no radio, no links while walking or through a wall. Here no phone is an iPhone, which finds
  others less easily while it is in a pocket.
- One size of town. How many people take part and how often they meet is what counts, so one in five of 400 people says
  nothing about one in five of a city.
- Phones go silent after a day in which copies have already spread. Losing them before or while people write, or losing
  recipients, was not simulated, and the third table cannot be compared line by line with the first, where every author
  stays.
- Silent phones only stop. Nobody jams, floods, lies or cuts the town in two: this is not a study of attacks.
- With 120 messages per town one message is 0.8 points. The intervals cover the variation between towns, not the
  errors of the model.
- Nothing here has been compared with recorded encounters of real people.

This study, like the rest of DropNet, was made with AI assistance and has had no outside review.

If one of these assumptions is plainly wrong, or you know data that this could be compared with, please
[open an issue](https://github.com/AdrianRipley/DropNet/issues).
