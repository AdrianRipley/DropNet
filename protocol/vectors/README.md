<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Shared test vectors

Use these files to check [protocol 4](../SPEC.md). `node/scripts/make_vectors.py` reproduces the
15 generated files from fixed inputs. Keep the separate `invalid_public_keys.txt` fixture when
regenerating them. All keys here are public and only for tests.

Format: `#` starts a comment, `[name]` a section, every other line is `key=value`. Binary values are
lowercase hexadecimal, numbers are decimal, `text` is hexadecimal UTF-8. Keys can repeat; their order
matters in `values.txt`, `invalid_values.txt`, `encounters.txt` and `invalid_encounters.txt`.
`invalid_public_keys.txt` has one `kind key reason` per line instead.

| File | An implementation must |
|---|---|
| `hpke.txt` | reproduce the official HPKE vector, if its library allows a chosen ephemeral key; otherwise open it |
| `identities.txt` | derive every public value from `ed_seed` and `x_private`, and parse `code` |
| `invalid_public_keys.txt` | reject every key when importing a contact |
| `key_verdicts.txt` | accept and reject the same byte strings as public keys |
| `invalid_codes.txt` | reject every text as contact code |
| `envelopes.txt` | open each envelope as Bob, with Alice as verified contact; compute `id`, `body_hash`, `receipt` |
| `unsupported_envelopes.txt` | open each one as a genuine message of a `type` it does not know, without a receipt |
| `invalid_envelopes.txt` | accept each one as a carrier, but not show it to Bob; `reason` names the failing check |
| `deliveries.txt` | show the same messages as Bob and choose the same key for the answer, step by step |
| `frames.txt` | decode each frame and encode it again identically, or as `same_as` where present |
| `invalid_frames.txt` | refuse each frame |
| `values.txt` | cut both frames into the listed values with one counter, and join them again |
| `invalid_values.txt` | take the values in order and close the link at the last one, not before |
| `encounters.txt` | repeat each encounter frame by frame |
| `invalid_encounters.txt` | repeat the beginning, then close the link with an error at the frame `wrong` |
| `files.txt` | read each file: the ids in `items`, in order, and damage if and only if `damaged=1` |

An implementation whose library cannot choose the ephemeral key does not reproduce `envelope` from
`ephemeral_ikm`; it opens the vectors and lets another implementation open what it seals.

A node without identity, which only carries, has no use for `hpke.txt`, `identities.txt`, `invalid_public_keys.txt`,
`key_verdicts.txt` and `invalid_codes.txt`. Of `envelopes.txt`, `unsupported_envelopes.txt`, `invalid_envelopes.txt`
and `deliveries.txt` it checks what a carrier sees: that it accepts them, their ids and their receipts.

## Keys and codes

`key_verdicts.txt` concerns the 32-byte strings `SHA-256("DropNet key test " || n u32)` for `n` from 0 to
`count - 1`. Bit `n` of `valid`, starting from the most significant bit of the first byte, is set if the rules
of section 2 accept the string as a public key of this kind. It finds mistakes in the arithmetic of
implementations that have to write these checks themselves.

## Envelopes

All times are around hour 494000. Alice has sealed every envelope at `created`. In
`invalid_envelopes.txt` Bob knows Alice and himself, but not Carol. `NOT_MINE` means that no key of Bob
opens the envelope: a node cannot tell damage from an envelope for somebody else.

`secret` is the `s` that the sender keeps; `token` is what the message carries, all zeros if no receipt
is wanted; `receipt` closes the envelope in both cases. `receive_private` is an additional receive key
that Bob still holds. `ext_1` is a receive key that Alice attached; `receive_key_counts` says whether Bob
may use it. The other `ext_` values are extensions unknown to this version. All envelopes are live at hour
494000 except `first hour of 1970`, which tests numbers below zero. Some texts contain a zero
character, a byte order mark or characters at the end of a plane: they are shown and stored unchanged.

If something is wrong in more than one way, `reason` is the first in the order of section 4 of the
specification. The envelopes with a strange `R` or `S` were signed with the key of Alice in ways that
some libraries accept. Those with a strange encapsulated key are sealed with a shared secret of zeros.

In `deliveries.txt` Bob, who has only his permanent key and has verified Alice, receives the envelopes of
each section in this order, from a neighbour or from a file. `hour` sets his clock. After each `envelope`,
`shown` says whether a new message appears. `key` is the public key to which Bob would now seal a message
for Alice: her permanent one or a receive key.

## Encounters

Envelope number `n` stands for this one, which carriers accept and nobody can open:

    token   = SHA-256("token" || n u32)[0:16]
    body    = first 480 bytes of SHA-256("body" || n u32 || 0 u32) || SHA-256("body" || n u32 || 1 u32) || ...
    expires = 494072 if n < 10000, otherwise 494000 + floor(n / 10000)
    header  = 0xD4 || SHA-256("DropNet/ack/4" || token)[0:16] || expires u32

`frames.txt` and `files.txt` also use envelope 2 with the first 992 bytes of its body.

Each section describes both sides, `initiator_...` and `responder_...`:

| Key | Meaning |
|---|---|
| `nonce`, `hour`, `room` | go into its HELLO |
| `space` | how many envelopes it stores before it answers 0 |
| `listed` | how many tokens it sends at most as lister |
| `carries`, `receipts`, `remembers` | numbers of the envelopes it carries, holds the receipt of, only remembers |

Some entries are not live at the `hour` of the side that has them: they were stored before its clock was
corrected. That side does not count them in its HELLO, and nothing about them crosses the link.

`I=` and `R=` are the frames of initiator and responder in the order in which they are delivered. To
make the result repeatable, a side sends its receipts by increasing token and offers the envelopes with
the lowest ids, as many as the other side has room for, by increasing id. Everything a side can send, it
sends as soon as the rules allow: receipts first, then at most 4 unanswered envelopes, then DONE.

A replay checks at every `I=` line that the initiator's next frame is that one, then gives it to the
responder, and the other way round for `R=`. At the end of `encounters.txt` sections both sides have
finished. In `invalid_encounters.txt` the side named by `to` receives `wrong` after the listed frames;
before that no side has closed the link.

## What the vectors do not cover

Each implementation should separately test more than 256 receipts on one link; envelopes and
receipts outside their time window; timeouts; a list that ends early because the link is slow; MISSING in
more than one frame; what changes in the store during an encounter; a receipt that closes only the envelope
with its id, not another with the same `commit` or the same body; the policy of storage, quotas and order;
more than 100,000 listed tokens; and whether private opening changes public forwarding decisions.
