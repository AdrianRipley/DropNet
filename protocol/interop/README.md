<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Nodes of different languages against each other

The vectors show that an implementation reads and writes the same bytes. `run.py` shows that whole nodes
get along: it starts small programs, one for each node, gives them orders through standard input and
lets them meet over TCP on this computer. No radio is involved.

    python3 protocol/interop/run.py python='python3 node/scripts/interop_node.py' kotlin='...' swift='...'

Every scenario runs with the implementations in different roles. How to build the programs is written in
`node/`, `android/` and `apple/`.

## The program

It is started as `COMMAND FOLDER`. The folder is empty, or was left by an earlier run of the same
program: then the node goes on with the same identity and data. The program reads one JSON object per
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
| `listen` | | `port`: from now on whoever connects to it on 127.0.0.1 is met as responder |
| `connect` | `port` | `closed`, `outcome`, once the encounter as initiator is over |
| `settle` | | answered when no link of this node is open |
| `export` | | `data` (base64), `items` |
| `import` | `data` | `stored`, `known`, `refused`, `damaged` |

Names of results and states are the lower-case ones of `node/dropnet_node/api.py`. The label of a
neighbour is new for every connection.
