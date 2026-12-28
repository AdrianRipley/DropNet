# DropNet for iPhone, iPad and Mac

One SwiftUI app for iOS and iPadOS 17 or later and macOS 14 or later.

| Folder | What it holds |
| --- | --- |
| `DropNetCore/Sources/DropNetCore` | the node: identity, envelopes, encounters, store |
| `DropNetCore/Sources/DropNetLinks` | what the links need and can be tested without a radio |
| `App/Sources/Links` | Bluetooth and the local network |
| `App/Sources/Host` | Keychain, files, background time; the one node of the app (`Participation`) |
| `App/Sources/Main`, `App/Sources/Screens` | start and screens |
| `App/Sources/Test` | a node with invented content, only in debug builds |
| `App/LiveActivity` | a separate step, see below |
| `App/Resources` | texts in six languages, icon, privacy manifest |
| `App/UITests` | opens every screen and keeps pictures |

**State: test version.** The app was written on a computer without Xcode. GitHub's Macs, Intel and Apple silicon, build it
with Xcode 26.6. The package `DropNetCore` is tested on Linux.
Nothing here says that the app works on real devices until somebody has tried it there and written down the result.

## Build with a Mac

Needed: macOS with Xcode 26 or later (Swift 6.2 or later, for the pinned swift-crypto).

```sh
cd apple
swift test --package-path DropNetCore
sh App/make-project.sh          # downloads a fixed XcodeGen, checks its SHA-256, makes DropNet.xcodeproj
open DropNet.xcodeproj
```

With XcodeGen already installed, `xcodegen` in this folder does the same. The project file and `App/Info.plist` are
made from `project.yml`: change that file, not them.

- **Mac**: choose the scheme DropNet and "My Mac", then Run. The app is signed only for this computer.
- **Simulator**: choose an iPhone or iPad, then Run. The simulator has no Bluetooth; add the launch argument
  `-invented-node` to see the screens with content, and `-first-start` for the first screen.
- **iPhone or iPad**: in *Signing & Capabilities* choose your team; a free Apple ID is enough. The identifier
  `org.dropnet.app` can belong to one team only: with a free account change it to one of your own.

All screens with pictures, for example:

```sh
xcodebuild test -project DropNet.xcodeproj -scheme DropNet -destination 'platform=iOS Simulator,name=iPhone 17' \
  -derivedDataPath output/build -resultBundlePath output/screens.xcresult
xcrun xcresulttool export attachments --path output/screens.xcresult --output-path output/pictures
```

## Without building: the files of the workflow

The workflow *Apple core, app and screens* keeps an unsigned iPhone app and a Mac app for 14 days, with `SHA256SUMS`.
Compare them with `shasum -a 256 -c SHA256SUMS`.

**iPhone and iPad.** iOS installs only signed apps. A tool for sideloading, such as AltStore, SideStore or
Sideloadly, signs `DropNet-unsigned.ipa` with your own Apple ID:

1. Consider a separate Apple ID: these tools need its password, and they are not made or checked by DropNet.
2. Install the IPA with the tool. On the device allow *Settings → Privacy & Security → Developer Mode*, and trust the
   certificate in *Settings → General → VPN & Device Management*.
3. With a free Apple ID the signature **ends after 7 days**. Then the app no longer opens until it is signed again
   with the same Apple ID and identifier; its messages and keys stay. A free account can have three such apps at a time.

Installing with another Apple ID, or removing the app, makes a new installation: contacts have to verify it again.

**Mac.** The app has no Apple certificate and no notarisation, so macOS refuses it the first time. After trying to open
it, use *System Settings → Privacy & Security → Open Anyway*. Do this only if the SHA-256 is the expected one.

## Availability

*Network* remembers your choice. Search and visibility show which Bluetooth roles are available. Scans have
pauses. The link count includes connections being set up. A link alone says nothing about storage or delivery.

On Mac, *Network → Open DropNet at login* is off by default. It registers the main app with the system.
Approve it in System Settings if asked. Turning it off leaves the current session open. The network choice
is independent, so a paused installation stays paused after login.

## Live Activity, a separate step

The optional build can request a Live Activity while the app is open. Build it with

```sh
sh App/make-project.sh project.live-activity.yml
```

This adds a small widget extension and a switch in *Network*, off at first. The widget shows the time when
at least one Bluetooth role was last confirmed available. After five minutes or without confirmation, it asks
you to open DropNet to check. The widget can outlive the app. After swiping DropNet away, reopen it to resume.

## Known limits

- **In the background an iPhone takes part less.** iOS slows scanning down, hides the service from devices that are not
  made by Apple, and stops the local network. After *swiping the app away* it does nothing until it is opened again.
- Between two iPhones that are both in the background, encounters are rare or do not happen.
- Core Bluetooth lets the peripheral neither disconnect a central nor see the difference between a disconnection and the
  end of a subscription. The peripheral asks for the end with the closing value, and the central disconnects.
- An iPhone that is off the screen can be found over Bluetooth only by other Apple devices that are looking for it.
- When the app leaves the screen it asks iOS for a little time to finish what it is writing, then it rests until
  Bluetooth wakes it. Whether that time is always enough can only be seen on a device.
- Core Bluetooth can show the name of the device to others who connect to it. DropNet neither sends nor reads that name.
- On the local network DropNet calls only addresses inside the networks of its own interfaces, on the interface where
  the other device was found. Devices behind a router of another network are not reached.
- The local network needs a permission, and many public networks keep their devices apart. Two Apple devices can also
  meet without a router (peer-to-peer Wi-Fi), which uses more battery.
- When enabled, a Mac can take part without a window while the app runs and the Mac is awake.
- While the Keychain cannot be read, for example before the first unlock, a new installation waits and writes nothing.
  An installation that already exists carries envelopes, and shows its messages when the keys can be read again.
- A copied message stays on this device and leaves the clipboard after 60 seconds, on a Mac also when
  DropNet quits. A contact code is copied normally, because it is made to be given to others.
- In the list of recent apps a plain cover hides the content on iPhone and iPad. It does not prevent screenshots.
- **The Keychain survives the removal of the app.** Use *Network → Erase everything* before removing it. DropNet deletes
  old keys when it starts without its database.
- A Mac build without an Apple team cannot use the Keychain of the data protection, so the keys go into the login
  keychain, and macOS may ask for the password after the app has been built again.
- Messages, contacts and envelopes are in a database protected by the encryption of the system, not by a password of
  DropNet. It is not part of backups: a new device is a new installation.
- Publishing in the App Store needs a decision about the terms of the store and the GPL, and a new look at the answer
  about encryption (`ITSAppUsesNonExemptEncryption` in `project.yml`).
