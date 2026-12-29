<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet guide

Use invented messages only. This test version awaits independent security review.
Delivery can take hours or days or fail altogether. Anyone nearby may notice
participation. Never rely on DropNet for emergencies or anonymity.

## First message

1. Choose [Android](ANDROID.md), the [Apple app](../apple/README.md) or the
   [computer program](../node/README.md). Both people need protocol 4. Check the
   date and time on both sides. Choose whether to take part under **Network**.
   Without a saved choice, the apps start paused.
2. [Add each other](#adding-a-person). Open the verified contact and send a short
   text. Keep the apps open and enable a link both sides support, or
   [use a file](#carrying-messages-in-a-file).
3. Look in the other person's chat. A neighbour can carry the message without
   reading it. **Travelling** alone cannot tell you whether it arrived.

## Adding a person

**Each person checks the other's code independently.** Your check lets you write.
The other person's check lets their app show your message. If the message
arrives first, it can stay hidden. After verification the app can try again
if it still has a live copy.

**Together.** Open **My code**. The other person scans it from **Contacts** in the
app and confirms only if the code is on your own screen in front of them. Swap roles.

**By pasting a code.** Use this method on the computer program too.

1. Exchange the codes starting with `dropnet:1:`. They contain public keys.
   Paste the other person's code and give the contact a name.
2. In person or over a channel you already trust, read all 13 groups of the
   **safety number** under **My code**. The other person compares them with
   their saved entry for you. Confirm only an exact match.
3. Swap roles. Each number belongs to one code. Comparing the two **My code**
   screens to each other would compare different identities.

**Code changed** can mean someone has a new identity or someone is pretending
to be them. New sends stay blocked until you confirm either code, even the one
you trusted before. Pasting it again is insufficient. Scan the live screen in
person or compare all 13 groups for the code you choose.

While blocked you can stop **all** messages still on their way to the old code
in one action. They continue unless you choose to stop them. Copies already
handed over may still reach the old phone. A receipt for an earlier code says
nothing about delivery to the replacement.

## Writing

Send text of up to **800 bytes** after trimming. Plain English letters take
one byte each. Emoji and accented letters can take several.

Choose up to **10 verified contacts** for one text. Choosing three makes three
messages, each sealed separately with its own status in its own chat. The
recipients get no list of each other and there is no group identifier. Timing
can still suggest a connection. Check the message count before sending.
All must fit within your limit of **200 waiting or travelling** or none are queued.

If a contact never replies with a message, you may keep using their permanent
encryption key. Receipts carry no fresh key. [What weekly keys protect](SECURITY_DESIGN.md#weekly-receive-keys)

Choose **1, 3 or 7 days** (default 3). The expiry shifts by up to 6 hours either
way for one day, or 12 hours for the others, then rounds up to a whole hour.
A one-day message can travel for 18 to just under 31 hours.

### What the states mean

| State | Meaning |
|---|---|
| Waiting | No neighbour has reported storing it yet. Exporting a file does not count |
| Travelling | At least one storage report, shown as a count of times carried. Reports can repeat and a neighbour can discard a copy |
| Delivered | A matching receipt came back. It cannot prove who made it or whether anyone read the text |
| Expired | Time ran out without confirmation. The message may still have arrived |
| Cancelled | Local sending stopped. A cancellation may reach other copies too late |

The total on the way includes both **Waiting** and **Travelling**. After a
code change, distinguish messages to the earlier code from new sends.

### Delivery confirmations

By default, the recipient schedules a requested confirmation 10 to 60 minutes
after opening the message. DropNet must get time to run while the message is
still live. The confirmation needs a route back. It can arrive late or be lost.
Observers can match a receipt to an envelope. Cancellations use the same format.

- Successfully turning off **Delivery confirmations** under **Network** withdraws
  all unpublished confirmations. Turning them on again does not restore those.
  If saving fails, retry and check the setting after restart.
- Removing a contact or accepting a replacement key withdraws that contact's
  unpublished confirmations, even if you already deleted the text. Deleting a
  received text alone leaves its confirmation scheduled.
- These choices cannot recall a published confirmation. They do not stop
  cancellations or the forwarding of other people's receipts.

For an outgoing message still on its way, choose **Cancel sending** before
deleting it. Carriers discard their copy when the cancellation reaches them.
Removing a contact also deletes the conversation and cancels outstanding sends
to that contact. No action erases the other person's chat.

## When the app is out of sight

- **Android.** Under **Network**, enable **Take part in the network** and
  **Keep running in the background**. **Start with the phone** also requests
  a restart after reboot. Permissions and power restrictions can interrupt
  participation. See [Android settings](ANDROID.md#permissions-and-participation).
- **iOS and iPadOS.** Ordinary background use can slow discovery and hide the
  service from other platforms. Keep the app open when you can. The optional
  [Live Activity](../apple/README.md#live-activity-a-separate-step) is a separate build.
  A swiped-away app stops until you open it again.
- **Mac app.** It works with the window closed while the app runs and the Mac is
  awake. **Open DropNet at login** under **Network** is off at first and leaves
  your participation choice unchanged.
- **Computer program.** Keep it running. It asks once whether to take part. Linux can call and answer over Bluetooth
  with a suitable adapter. Use **BlueZ 5.69 or later** for separate notifications.
  On macOS and Windows the Python program can only call. Two such programs need
  a local network or a file. The native Mac app is separate. If the Python
  program is running and the browser page has closed, use `dropnet open`
  with the installed command.

In the apps, turn participation off to stop automatic encounters. An explicit
choice survives updates. Missing or damaged settings leave the apps paused.
Starting a carrier explicitly from the command line or as a service also counts
as choosing to participate. File exchange remains available while paused,
except on a Linux carrier that is waiting for a plausible clock.
New-message alerts, where available, omit the text and sender.

## Carrying messages in a file

Choose **Export a file** under **Network**, pass the `.dropnet` file on and
choose **Import a file** at the other end. It may also contain other people's
encrypted messages, confirmations and cancellations. Anyone with a copy can
recognise the same items elsewhere and see when they expire. Framing and
receipts are readable. Choose local storage to stay offline. A file provider
may upload a copy. Exports cannot restore your contacts, chats or keys.

A damaged or large file can be read only in part. Already stored items stay.
Reimport starts at the beginning. It can skip known entries, but the apps and
computer program inspect at most **100,000 items** per import, including skipped
ones. Byte limits can stop them earlier. Ask for a smaller file if progress
stops. See [file limits](ARCHITECTURE.md#files).

## Helping as a carrier

A [small Linux computer](LINUX_CARRIER.md) can act as
a letterbox wherever people pass. With no identity it has no contact code, cannot
write or open messages and only carries encrypted copies and receipts. Its
operator can still observe encounters. A [small C carrier](../carrier/README.md)
is also under development. Its board firmware has never run on hardware.

## Lost or changed device

- On a new installation check **My code**. A new identity needs verification by
  every contact. DropNet has no account recovery or supported identity transfer.
- If someone can unlock your device, they may read your chats and write in your
  name. Warn contacts by another route. Ask them to stop pending sends to
  the old code and verify the replacement both ways. Removing the old contact
  also deletes its conversation.
- Use **Erase everything** in the app before giving a device away. Uninstalling
  alone can leave keys behind. Erasure cannot recall exports or other copies.
  Expiry stops forwarding and leaves saved conversations in place.
- Protect the computer's data folder. It can contain unencrypted keys and texts.
  Restoring an old copy can lose newer keys and the record of messages already seen.

## Common problems

After ten minutes without a new message, check both verifications, the
clocks, a shared link and permissions. Try a file if discovery fails.
Allow extra time for the confirmation and its return journey.

| Problem | What to check |
|---|---|
| Waiting | Are both sides taking part, with a common link and the necessary permissions? |
| Travelling | A route or a confirmation may be missing. Ask the recipient over another channel |
| Cannot write | Verify the contact. Check space, the clock and any key warning |
| Missing messages | Check the sender's code and look for held messages under **Network** |
| Clock warning | Compare with a trusted clock. Neighbours can be wrong |
| No discovery on Android 8–11 | Check the Location switch and permission. DropNet does not ask for coordinates |
| Unreadable keys | Unlock and restart. Keep the existing installation and data |

Review diagnostics before sharing a [test report](../TESTING.md#report).
