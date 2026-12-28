# Proposed roadmap

The apps and computer program use [protocol 4](protocol/SPEC.md) in
**0.7.0-dev**. The [plaintext demo](docs/ANDROID_RELEASE.md#the-plaintext-demo)
cannot join. These priorities depend on evidence. Record the revision,
steps, failures and limitations at each stage. Keep the [private reporting
channel](SECURITY.md) available.

## 1. Make choices and status clear

- Start participation only by choice. Preserve an explicit choice on update.
  Check pause and restart on every platform.
- Distinguish storage reports from returned receipts. Show the limits of
  background discovery on iPhone. Explain when old copies can still travel.
  Require confirmation even to keep a previous contact code after a change.
  Let the sender stop pending messages to that code together.
- Check delayed discovery on Android 16, diagnose connection stages and
  remove identifying details from shared reports. Check dark mode on iPhone
  and keep all six languages and accessibility checks in step.

## 2. Establish one repeatable path

Follow [stage A](TESTING.md#staged-plan). Make ten passes per direction
with screens awake and locked. Restart the carrier, turn off the writer
and keep the endpoints apart. Measure arrival and return separately.
Check interruptions, denied permissions and battery loss against a paused
baseline. Investigate missed targets before expanding.

## 3. Prepare one maintainable Android package

[Build independently](docs/ANDROID_RELEASE.md), compare unsigned bytes,
protect and back up the signing key, sign one APK and rehearse an update
that preserves contacts. Include matching source, build instructions,
tests, provenance and notices. Request [independent review](docs/REVIEW_BRIEF.md)
of the design and implementations before wider use. Resolve critical findings.

## 4. Compare moving and fixed carriers

First try [two-minute visits](TESTING.md#11-two-minute-visits) on a regular
journey with a spare phone or a [small Linux computer](docs/LINUX_CARRIER.md).
Then try [a charging station](TESTING.md#12-charging-station-for-72-hours).
Compare extra arrivals, delays, energy and unwanted traffic. Keep
[model results](docs/ARCHITECTURE.md#where-a-carrier-helps) separate.

## 5. Grow a closed group

Follow [stages B and C](TESTING.md#staged-plan). Start with ten newcomers,
then 20–50 people with overlapping routines. Measure unaided setup, recovery,
return participation and delivery with and without extra carriers. Check
that one text to several verified contacts makes separate messages with
independent states and no group.

## 6. Protect capacity before opening participation widely

Measure how much useful traffic survives when unwanted copies occupy the
store. Compare safeguards under scarce space, including their cost to a
single useful carrier. Require evidence before inviting a wider public.

## 7. Let measurements guide new links

Consider a [small Bluetooth board](carrier/README.md) with reliable time and
power-loss recovery only after measuring the cheaper options. Then compare
long-range Bluetooth between stations and, only for a remaining gap, LoRa.
Keep the existing protocol compatible. Measure encounter durations before
changing how much inventory a short meeting compares.
