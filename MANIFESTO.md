# DropNet manifesto

DropNet aims to be a decentralised network made of people, who lend their devices to carry each
other's messages. This is a proposal, open to discussion: it says where we want to go, not
[what already works](README.md#what-is-checked-and-what-is-not).

## People are the network

When two devices meet, they pass on what the other lacks, including other people's messages, which
they cannot read. Nobody has to go out of their way: messages move because people cross paths.

The more people carry, the more messages arrive, and the sooner. When one device goes quiet, others
may still have a copy. So far only [a simulation](simulator/PARTICIPATION_STUDY.md) says so: real
phones in real streets have yet to confirm it.

## No owners, no bosses

Nobody owns the network and nobody stands above the others. It rests on trust, mutual help and the
ties between people.

The idea has two roots. One is the trackers people hang on their keys, which strangers' phones help
to find just by passing by. The other is anarchism, the idea of a society of equals that cooperates
without hierarchies. You do not need to share that view to take part.

Taking part is always a choice. Whoever lends a device decides when it helps, and should also decide
how much space, traffic and battery it gives. People choose their contacts, and communities their
rules.

The project itself is not there yet: one person still looks after the code. We want to share that
work, as the [governance proposal](GOVERNANCE.md) says.

## No centre to block

Talking to each other should not need anyone's permission. DropNet messages do not cross the
Internet, so controlling the Internet is not enough to control them. There is no server, company or
provider in the middle that could be told to stop them, and no central register of who may write.
This is how we want to make censorship harder.

## For when the Internet is off

A storm or a disaster can break the Internet, and somebody can switch it off on purpose. People
still meet, and messages can move with them. This suits news that can wait, such as "we are all fine
here", never a call for help.

## What we do not promise

None of this means that the network cannot be stopped. Bluetooth can be jammed, devices can be taken
or switched off, a carrier can throw copies away and a store can refuse the app. A message can take
days, or never arrive.

DropNet does not make anyone anonymous: people nearby can notice that a device takes part. The
released demos do not encrypt messages; the development version does, but nobody outside the project
has reviewed it. For now, use it only for tests, with invented messages.

## Trust that can be checked

Two people verify each other before they can write. Carriers should not be able to read a message,
and its recipient should know who wrote it. A signature shows which key wrote it, not whether what
it says is true.

Some will send spam, pretend to be many people or drop what they carry. The design has to limit the
damage without putting a judge at the centre.

## Open to everyone

DropNet is free software under GPL-3.0-or-later ([COPYING.md](COPYING.md)). Anyone can study it,
change it, share it, write a compatible program or take it in another direction. We want to reuse
good work that already exists and give improvements back.

Roles and decisions should be public, and anyone who contributes can question them. Disagreement is
welcome; harassment and exposing people's private information are not.

## Evidence before promises

We keep simulations, tests on a computer and trials on real devices apart. We publish the steps to
repeat them, and the failures too. When a protection has not been tested or reviewed, we say so.

The first goal on real devices is small: one writes, one carries, one receives, and the first is
switched off before the message arrives. [You can help to try it](TESTING.md).
