<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Nodes of different languages against each other

The vectors show that an implementation reads and writes the same bytes. `run.py` shows that whole nodes
get along: it starts small programs, one for each node, gives them orders through standard input and
lets them meet over TCP on this computer. No radio is involved.

From the repository root with the [Python dependencies](../../node/README.md), try one implementation first.

```sh
python3 -m unittest discover -s protocol/interop
python3 protocol/interop/run.py python='python3 node/scripts/interop_node.py' --jobs 1
```

For all three, also install the [Android build tools](../../docs/ANDROID.md) and a compatible
[Swift toolchain](../../apple/DropNetCore/README.md). Use paths without spaces for the commands below.

```sh
(cd android && sh gradlew --no-daemon :core:interopClasspath)
(cd apple/DropNetCore && swift build -c release --product DropNetInterop)
python3 protocol/interop/run.py \
  python='python3 node/scripts/interop_node.py' \
  kotlin="java -cp $(cat android/core/build/interop.classpath) org.dropnet.core.InteropNodeKt" \
  swift="$PWD/apple/DropNetCore/.build/release/DropNetInterop" --jobs 4
```

Each scenario covers all ordered pairs of the first two roles, including self-pairs. A third role
varies with the first two, so this is a sample of triples. Give each program a distinct name.
The runner independently checks both the contact code encoding and safety number when making friends.
Use `--only direct,boundaries` for direct delivery, the UTF-8 limit, file damage and reimport after
restart and local deletion.
Use `--only key_exhaustion,simultaneous_known,full_store,withdraw,inspection_cap` to check the 64th
receive key and recovery, repeated DATA before the first ACK, both kinds of eviction, withdrawal
before publication and the 100,000-item inspection boundary. The DATA test uses two overlapping
connections on drivers that support them. A serial driver gets both copies on one connection.
A nonzero process exit fails the scenario, including at shutdown.

## The program

It is started as `COMMAND FOLDER`. The folder is empty, or was left by an earlier run of the same
program. In that case the node continues with the same identity and data. The program reads one UTF-8 JSON object per
line and answers each with one JSON object on one line, in order. An exception gives
`{"error": "text"}`. At the end of its input it ends. Everything else goes to standard error.

It uses the limits of a phone. Its clocks are those of the computer plus a shift that starts at 0 in
every run.

| `do` | Other fields | Answer |
|---|---|---|
| `code` | | `code`, `safety` (own contact code and safety number) |
| `add` | `name`, `code`, `in_person` | `result`, and `contact` (its number) if there is one |
| `verify` | `contact` | `ok`; the key compared is the one the node shows |
| `remove` | `contact` | |
| `send` | `contact`, `text`, `days` | `result` |
| `messages` | `contact` | `messages`: list of `id`, `text`, `created`, `expires`, `state`, `taken_by`, oldest first, at most 1000 |
| `cancel`, `delete` | `message` | `ok` |
| `receipts` | `on` | |
| `overview` | | `carried`, `travelling`, `unread`, `held_back`, `clock_suspect` |
| `counters` | | the counters |
| `advance` | `ms` | both clocks go forward by so much |
| `wall` | `ms` | only the clock of the day moves, forward or back |
| `maintain` | | `next` |
| `listen` | | `port` on 127.0.0.1 for incoming connections, optional `parallel` true for two concurrent responders |
| `connect` | `port` | `closed`, `outcome`, once the encounter as initiator is over |
| `settle` | | answered when no link of this node is open |
| `export` | | `data` (base64), `items` |
| `import` | `data` | `stored`, `known`, `refused`, `damaged` |

Names of results and states are the lower-case ones of `node/dropnet_node/api.py`. The label of a
neighbour is new for every connection.
