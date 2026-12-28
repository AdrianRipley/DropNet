<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet guide

DropNet is a **test version** awaiting independent security review. Use invented messages only.

## What it does and what it does not

**It does:** carry encrypted text messages from one device to another when they meet, over Bluetooth, the
local network or with a file. No Internet, phone number or account is needed. Your device also carries the
messages of other people, without being able to read them.

**It does not:**
- It is not for emergencies and does not guarantee that a message arrives.
- It is not fast: it can take hours or days.
- It does not make you anonymous: people nearby can notice that your device takes part.
- It sends no photos, audio or calls, and has no groups.
- It does not reach someone far away if no device travels between you.

## Before you set off

Do all of this while you still have Internet and, better, while the people are together.

1. Install DropNet: [Android](ANDROID.md), [iPhone, iPad and Mac](../apple/README.md),
   [computer and Raspberry Pi](../node/README.md). An Android phone can also pass the app to another
   Android phone nearby ("Pass on the app").
2. Add the people you will want to write to (see below).
3. Check date and time.
4. Send a test message with the app open on both devices. It can take a few minutes.

At the first start DropNet explains which permissions it needs and why. If you refuse one, you can use the rest.

In the apps, look for **Chats**, **Conversation**, **Contacts** with **My code**, and
**Network**.

## Adding a person

**You have to add each other.** The other person sees your messages only if your code is among their
verified contacts. Until then messages can reach the device and stay hidden. After verification the
device can try again if it still carries a live copy.

### In person
1. The other person opens **My code**.
2. You open **Contacts**, add a contact and scan their code with the camera in the app.
3. When asked whether the code was on that person's screen, there with you, say yes only if it was.
4. Do the same the other way round.

The contact shows as **Verified**.

### At a distance
1. Copy your code (it starts with `dropnet:1:`) and send it. It only holds public keys.
2. The other person pastes it into DropNet and sends you theirs.
3. The contact is **To be verified**: you cannot write to it yet. Have a call in which you recognise each
   other's voice, or use another channel you already trust.
4. Read all 13 groups of the **safety number** under **My code**. The other person compares them
   with the number in their saved contact for you. Then swap roles. Each number belongs to one code,
   so the two **My code** screens should show different numbers. Confirm only an exact match for each code.

The computer program does not scan codes: there you paste the code and compare the number.

If a contact shows **Code changed**, the other person may have changed device or reinstalled the app, or
someone may be pretending to be them. Check the new code before writing again. Earlier copies may still travel.

## Writing

Open a verified contact, write and send. A text can take up to 800 bytes: about 800 plain letters, fewer
with accents and emoji.

Choose **1, 3 or 7 days** (3 by default). DropNet shifts the expiry by up to 6 hours either way for
one day, or 12 hours for the other choices. It then rounds up to a whole hour. A one-day message
can travel for 18 to just under 31 hours. The expiry still gives a clue about when you wrote.

### What the states mean

| State | Meaning |
|---|---|
| Waiting | no neighbour has reported storing it yet. Exporting a file does not count |
| Travelling · taken by N | N replies reported storage. They can come from the same device and do not prove delivery |
| Delivered | a matching receipt came back. Normally the other device opened it. A person may never have seen it |
| Expired | the time is over without a confirmation; it may still have arrived |
| Cancelled | you cancelled sending it; it may have arrived already |

**Delivery confirmations.** If enabled, a requested confirmation is due 10 to 60 minutes after the
recipient’s device opens the message. The app must run again while the message is live, and the
confirmation needs a route back. It can be delayed or lost. Turn off confirmations under **Network**
to stop publishing them for messages you receive. This does not recall confirmations already sent,
stop cancellations or stop the device carrying other people’s confirmations. Leave confirmations
off if you want to suppress one that may already be waiting. Removing a contact alone is unreliable
for this purpose.

**Cancel sending** asks the devices that carry the message to discard it. Each does so when it learns of it,
so it is no guarantee. **Delete** removes it from your device only.

## What happens in your pocket

- **Android:** with "Take part in the network" and "Keep running in the background" on, DropNet asks to run
  with the screen off. With "Start with the phone" it also tries to restart after a reboot. Permissions,
  battery settings and the operating system can interrupt it.
- **iPhone and iPad:** in ordinary background operation, iOS hides the Bluetooth service from
  non-iOS scanners and can slow down discovery in both directions. Do not
  count on anything happening with the app closed. If you can, keep it open when you are among people.
- **Python computer program:** it takes part while it runs. On Linux and Raspberry Pi, Bluetooth works both ways. On
  Windows and Mac the program finds nearby devices over Bluetooth, but no device can find the computer. So two
  such programs need a local network or a file. The native Mac app is separate.

Where supported and allowed, new-message notifications omit the text and sender.

## Carrying messages in a file

A `.dropnet` file can hold encrypted messages, confirmations and cancellations, including other
people’s. Anyone who copies it can recognise those same items elsewhere and see their expiry.

1. Under **Network** choose **Export a file**.
2. Move it on a USB stick, a memory card or any other way.
3. On the other device choose **Import a file**.

Importing a file is like meeting a neighbour. Whoever gets the file cannot read messages that are not theirs.

## A computer left on as a letterbox

A computer or Raspberry Pi in a place where people pass can receive messages and keep them until someone
comes by who takes them further, until they expire.

It can run **without an identity**. Then it only keeps and carries other people's encrypted messages: it cannot
read them and has no code of its own, so it does not write and nobody can write to it.
[Its guide](../node/README.md) says how to set it up.

Its operator may still observe when devices meet and which copies pass through.

## Saving battery

Battery use varies with settings and nearby traffic.

- Turn off "Take part in the network" under **Network** when you do not need it. This stops automatic
  encounters. You can still exchange files manually.
- On Android, turn off "Keep running in the background" to limit participation to foreground use.

## Lost or changed phone

DropNet makes no backups and does not move your identity or conversations to another device.

- **New phone:** you have a new code. Every contact has to add and verify it again.
- **Lost phone:** whoever unlocks it can read the messages and write in your name. It cannot be erased from a
  distance. Ask your contacts, by another route, to remove that contact.
- **Before giving a device away, or removing the app:** under **Network** choose **Erase everything**. Removing
  the app alone is not enough: on iPhone and iPad the keys can stay in the system. You cannot erase copies on other devices. Expiry stops forwarding
  but does not erase saved conversations or exported files.
- **Computer:** do not copy the data folder elsewhere. It holds the keys: whoever has the copy can read the
  messages. Putting an old copy back also loses messages written for newer keys.

## Common problems

| Problem | What to check |
|---|---|
| Stays "Waiting" | taking part on? Bluetooth on? permissions given? another device nearby, with DropNet open? |
| Stays "Travelling" | the message may still be travelling or the confirmation may be delayed, lost or disabled |
| "Expired" but it had arrived | the confirmation was lost, or the recipient turned them off |
| I cannot write | the contact is not verified |
| I do not see the messages of a person | is their code among your verified contacts? Under **Network** look for messages held back |
| Clock warning | some devices nearby have a different time: if yours is right, change nothing |
| Old Android finds nobody | up to Android 11 the system wants location on to search over Bluetooth; DropNet does not read where you are |
| The keys cannot be read | restart the device; do not uninstall the app |

If something is wrong you can help with the [test report](../TESTING.md): you read it and decide whether to
share it.
