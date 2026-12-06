## Open BRX phone app 0.4.49

This build installs over 0.4.6 or later. It includes everything in 0.4.33. Versions 0.4.34 to 0.4.48 were bench builds and we did not publish them, so this list includes their changes. Install the Stick firmware from the same `main` commit.

### Changed

- **A weapon swap waits for the gun's own reload.** If you press ALT while the gun reloads after a lever pull, the phone holds the new weapon until the refill ends. Before this fix, the gun could stay on the old weapon (the 2026-11-29 bench P0). The RELOADING card stays on the HUD during the wait.
- **SWITCHING stays on the HUD until the gun can fire the new weapon.** A second ALT during a swap updates the card for the new weapon.
- **The HUD waits for the gun's spawn delay before it shows WEAPONS HOT.**
- **ALT works on a stunned gun** (F465). The stun stops fire, not the swap.
- **The stun sound stops when the stun ends** (F678).
- **The Energy Rifle's gun reload counts down to the refill** (F669).
- **A heal plays the heal line, and a heal that fills your shield keeps the shield lights on** (F685).
- **A phone hill shows MATCH OVER at the end of the match** (F670). An ENEMY CAPTURED card shows when an enemy takes a hill that your team did not hold (F444).
- **A new default melee not-ready sound** (F665).

### Fixed

- **A respawn or revive that the gun did not get is sent again**, and the gun gets its spawn protection again (F416).
- **A gun that rebooted during a match gets its magazines back** (F640).
- **A Stick sends a station claim again until Mission Control confirms it** (F453).
- **Phone stations stop correctly at the end of a match**, and a late END stops a hill at Mission Control's whistle (F674, F677).
- **A station stays in its live game**, and its reports name that game (F658).
- **Many fixes to reload and swap timing** from the November benches and the firmware emulator (F226, F662, F668).

### Not visible to players

- Bench, test and documentation work from November.
