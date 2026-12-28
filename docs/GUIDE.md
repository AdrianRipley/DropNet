<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet guide

Use invented messages only. This test version awaits independent security review.
Delivery can take hours or days or fail altogether. Anyone nearby may notice
participation. Never rely on DropNet for emergencies or anonymity.

## First message

1. Choose [Android](ANDROID.md), the [Apple app](../apple/README.md) or the
   [computer program](../node/README.md). Both people need protocol 4. Check the
   date and time on both sides.
2. [Add each other](#adding-a-person). Open the verified contact and send a short
   text. Keep the apps open and enable a link both sides support, or
   [use a file](#carrying-messages-in-a-file).
3. Look in the other person's chat. A neighbour can carry the message without
   reading it. **Travelling** alone cannot tell you whether it arrived.

## Adding a person

**Each person has to verify the other's code.** If the message arrives first, it
can stay hidden. Verification lets DropNet try again if it still has a live copy.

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
to be them. Check the replacement with the person before accepting it. Earlier
copies may still reach whoever holds the old keys.

## Writing

Send one-to-one text of up to **800 bytes** after trimming. Plain English letters
take one byte each. Emoji and accented letters can take several.

Choose **1, 3 or 7 days** (default 3). The expiry shifts by up to 6 hours either
way for one day, or 12 hours for the others, then rounds up to a whole hour.
A one-day message can travel for 18 to just under 31 hours.

### What the states mean

| State | Meaning |
|---|---|
| Waiting | No neighbour has reported storing it yet. Exporting a file does not count |
| Travelling · taken by N | N replies reported storage. They may come from the same neighbour |
| Delivered | A matching receipt came back. Normally the other device opened it. A person may never have seen it |
| Expired | Time ran out without confirmation. The message may still have arrived |
| Cancelled | Local sending stopped. A cancellation may reach other copies too late |

The computer program counts both **Waiting** and **Travelling** in its total on the way.

### Delivery confirmations

By default, the recipient schedules a requested confirmation 10 to 60 minutes
after opening the message. DropNet must get time to run while the message is
still live. The confirmation needs a route back. It can arrive late or be lost.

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
- **Computer program.** Keep it running. Linux can call and answer over Bluetooth
  with a suitable adapter. Use **BlueZ 5.69 or later** for separate notifications.
  On macOS and Windows the Python program can only call. Two such programs need
  a local network or a file. The native Mac app is separate. If the Python
  program is running and the browser page has closed, use `dropnet open`
  with the installed command.

In the apps, turn participation off to stop automatic encounters. File exchange
remains available. New-message alerts, where available, omit the text and sender.

## Carrying messages in a file

Choose **Export a file** under **Network**, pass the `.dropnet` file on and
choose **Import a file** at the other end. It may also contain other people's
encrypted messages, confirmations and cancellations. Anyone with a copy can
recognise the same items elsewhere and see when they expire.

A damaged or large file can be read only in part. Already stored items stay.
Reimport starts at the beginning. It can skip known entries, but the apps and
computer program inspect at most **100,000 items** per import, including skipped
ones. Byte limits can stop them earlier. Ask for a smaller file if progress
stops. See [file limits](ARCHITECTURE.md#files).

## Helping as a carrier

A [computer left on](../node/README.md#a-computer-that-is-always-on) can act as
a letterbox wherever people pass. With no identity it has no contact code, cannot
write or open messages and only carries encrypted copies and receipts. Its
operator can still observe encounters. A [small C carrier](../carrier/README.md)
is also under development. Its board firmware has never run on hardware.

## Lost or changed device

- On a new installation check **My code**. A new identity needs verification by
  every contact. DropNet has no account recovery or supported identity transfer.
- If someone can unlock your device, they may read your chats and write in your
  name. Tell contacts by another route to remove the old contact.
- Use **Erase everything** in the app before giving a device away. Uninstalling
  alone can leave keys behind. Erasure cannot recall exports or other copies.
  Expiry stops forwarding and leaves saved conversations in place.
- Protect the computer's data folder. It can contain unencrypted keys and texts.
  Restoring an old copy can lose newer keys and the record of messages already seen.

## Common problems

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
