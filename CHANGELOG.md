# Changelog

The changelog of record is the [GitHub releases page](https://github.com/tony99nyr/open-brx/releases). Each phone
app release (`app-v<version>`) lists what changed in the app and in Mission Control, with the followup id of each
change.

## Versions

- **The phone app** (Open BRX Laser Tag) has a semantic version, today 0.4.x, in `app/package.json`. The download
  page always names the newest build. From 0.4.6 on, a new build installs over the old one.
- **Mission Control and brx-mcp** have no separate releases. Run them from the same `main` commit that the phone
  app was built from. The release notes say so when a phone build needs a newer Mission Control.
- **1.0.0** ships when the open MVP rows in [`docs/FOLLOWUPS.md`](docs/FOLLOWUPS.md) reach zero. What 1.0.0
  contains is [`docs/release-1.0.md`](docs/release-1.0.md).
