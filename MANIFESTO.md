# DropNet manifesto

DropNet aims to be a decentralised network made of people, who lend their devices to carry each
other's messages. This is a proposal, open to discussion: it says where we want to go, not
[what already works](README.md#what-is-checked-and-what-is-not).

## People are the network

When two devices meet, they pass on what the other lacks, including other people's sealed messages,
without the keys to open them. Nobody has to go out of their way: messages move because people cross
paths.

The more people carry, the more messages can arrive, and the sooner. When one device goes quiet,
others may still have a copy. So far only [a simulation](simulator/PARTICIPATION_STUDY.md) says so:
real phones in real streets have yet to confirm it. More encounters can also spread unwanted traffic.

## No owners, no bosses

Nobody owns the network and nobody stands above the others. It rests on trust, mutual help and the
ties between people.

The idea has two roots. One is the trackers people hang on their keys, which strangers' phones help
to find just by passing by. The other is anarchism, the idea of a society of equals that cooperates
without hierarchies. You do not need to share that view to take part.

Taking part is always a choice. The apps wait for that choice before starting discovery or
advertising. Starting a carrier explicitly also counts. Whoever lends a device should also decide how
much space, traffic and battery it gives. People choose their contacts, and communities their rules.

The project itself is not there yet: one person still looks after the code. We want to share that
work, as the [governance proposal](GOVERNANCE.md) says.

## No centre to block

Talking to each other should not need anyone's permission. DropNet messages can travel without the
Internet, so controlling the Internet is not enough to control them. There is no central server,
company or provider in the middle that could be told to stop them, and no central register of who may
write. This is how we want to make censorship harder.

People who choose a cloud file provider or use a tunnel may still send copies over the Internet.

## For when the Internet is off

A storm or a disaster can break the Internet, and somebody can switch it off on purpose. People
still meet, and messages can move with them. This suits news that can wait, such as "we are all fine
here", never a call for help.

## What we do not promise

None of this means that the network cannot be stopped. Bluetooth can be jammed, devices can be taken
or switched off, a carrier can throw copies away and a store can refuse the app. A message can take
days, or never arrive.

People nearby can notice participation and recognise copies and matching receipts.
DropNet cannot promise anonymity. The released demos use plaintext. The development
version encrypts text and still needs independent review. Use invented messages only.

## Trust that can be checked

Each person verifies the other's code locally. You can write once you have
verified their code. They must verify yours before their app shows your message.
Checking a signature ties a message to a key. You still need to check whose
key it is and judge the truth of the message yourself.

Some will send spam, pretend to be many people or drop what they carry. The design has to limit the
damage without putting a judge at the centre.

## Open to everyone

DropNet is free software under GPL-3.0-or-later ([COPYING.md](COPYING.md)). Anyone can study it,
change it, share it, write a compatible program or take it in another direction. We want to reuse
good work that already exists and give improvements back.

Roles and decisions should be public, and anyone who contributes can question them. Disagreement is
welcome; harassment and exposing people's private information are not.

## Evidence before promises

We keep simulations, software checks and observations apart. We publish the steps to
repeat them and the failures too. When a protection has not been tested or reviewed, we say so.

Our first goal is a route where one writes, one carries, one receives and the
first is switched off before the message arrives. [See the plan](TESTING.md#staged-plan).
