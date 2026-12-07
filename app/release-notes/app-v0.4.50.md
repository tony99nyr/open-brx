## Open BRX phone app 0.4.50

This build installs over 0.4.6 or later. It includes everything in 0.4.49. It fixes the problems from the 2026-12-06 field game. Update Mission Control from the same `main` commit.

### Changed

- **CONNECT AND SYNC** (F699). After a match, a phone that cannot reach Mission Control shows one big button. Walk back to Mission Control and tap it. The phone rejoins the field Wi-Fi, finds Mission Control and sends its result and log. The button shows each step, and the step that failed with what to do. A phone that syncs over mobile data gets no button.
- **The field Wi-Fi is saved in Mission Control** (A93). The host types the field Wi-Fi name and password once in Mission Control. Phones get them only over the field Wi-Fi, so CONNECT AND SYNC can rejoin the network in one tap.
- **The gun restart reads RE-ARMING** (F694). After you power-cycle a stopped gun, the HUD says the gun is restarting and to keep power on, while the phone waits for the headset. You do not need to close the app.
- **The phone looks for Mission Control on the travel router's network** (F696). It looks on its own network first, includes 192.168.8.x, and looks again when Wi-Fi comes back.
- **The phone reports its real Wi-Fi network and mobile data state** (F698). Mission Control flags a phone that is off the field Wi-Fi.

### Fixed

- **A stopped gun keeps its evidence** (F695). The phone saves its last log lines and gun messages when the gun stops, and sends them with the next log upload, even after the app closes.

### Mission Control changes

- **A new Mission Control identity is a red alert** (F697). The QR code and the network advert follow Mission Control when the Mac's network address changes.
- **KIT shows each gun's sticker id** under the player's name (F700), so you can find a gun when you rotate guns between players.
