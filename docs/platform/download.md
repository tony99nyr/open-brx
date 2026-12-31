# Download
Last verified: 2026-12-30

Open BRX Laser Tag is the phone app that rides each tagger. Mission Control and brx-mcp are one Python package for the laptop.

## Android

The app needs Android 7.0 or later with Android System WebView 111 or later. Get the current build below.

```data
download
```

1. When Android warns about installing from outside the Play Store, allow it from the browser or Files app that downloaded the APK.
2. Open the downloaded file to install it.
3. Grant the permissions the app asks for. On Android 12 and later it asks for Nearby devices (Bluetooth). On Android 11 and older it asks for Location, and Location must also be turned on: those versions cannot scan for Bluetooth devices without it. It also asks for the camera, to scan the join QR code.

The build is release-signed by Open BRX but does not come from the Play Store, so Android shows its usual warning for an app from outside the store.

## iOS

The iPhone app is in open beta on TestFlight, Apple's app for test versions. Anyone with the link can join. It needs iOS 16.2 or later.

1. Install TestFlight from the App Store.
2. Open the [Open BRX beta link](https://testflight.apple.com/join/4GXnNHGY) on the iPhone, and tap Install.
3. Open the app, and allow Bluetooth and Local Network when it asks.

The App Store version is still in review with Apple. Until it is out, TestFlight is the way to get the app.

You can also build the app from source with Xcode on a Mac. The steps are in the repository's [`app/README.md`](https://github.com/tony99nyr/open-brx/blob/main/app/README.md), section *To build for iOS*.

## Laptop

```
git clone https://github.com/tony99nyr/open-brx
cd open-brx
./start.sh
```

On Windows, run `start.cmd` instead. The script sets everything up and starts Mission Control. See
[Install](/docs/install/) for what it does, and for the manual path if you would rather install
Python and Node.js yourself.
