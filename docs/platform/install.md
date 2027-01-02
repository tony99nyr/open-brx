# Install
Last verified: 2026-12-30

## Getting started

- **Players** need only the app. Install it from [Download](/download/), pair it with your tagger at home, and
  scan the QR code your host shows at the field.
- **Hosts** run Mission Control on a laptop. Clone the repository and run the start script (see *Quick start*
  below). `./start.sh --demo` runs a whole match with pretend players, so you can try it with no taggers. Then
  read [Host a game day](/docs/host/).
- **Contributors** run `./start.sh --setup-only` once, then `npm run mc` to start Mission Control and
  `npm run test:all` to run every test. The repository's `CONTRIBUTING.md` has the rest.

You need Node.js 22.12 or later and Python 3.11 or later. npm comes with Node.js; you do not need pnpm.

## What you need

- A laptop for Mission Control (Windows, macOS or Linux). It does not need Bluetooth: it talks to
  phones over Wi-Fi.
- A laptop with a Bluetooth radio, for `brx-mcp` and for arming taggers at the bench: Windows or macOS;
  Linux through BlueZ is untested. This can be the same laptop as Mission Control.
- Git, to clone the repository. No git? See *Without git* below.
- One phone per player for the [Open BRX app](/download/): Android or iPhone.

On macOS with Homebrew and on Windows with winget, the start script below offers to install Node.js
and Python if either is missing. On Linux, or without those tools, it prints what to install and
stops. Use the manual path further down if you would rather install them yourself.

## Quick start

```
git clone https://github.com/tony99nyr/open-brx
cd open-brx
./start.sh
```

On Windows, double-click `start.cmd` in the folder, or run `.\start.cmd` in PowerShell.
On a Mac, you can double-click `Start Open BRX.command` in the folder instead: it opens Terminal and runs
`./start.sh` for you.

First, the script makes sure Node.js 22.12 or later is installed. If it is missing or too old, the script offers
to install it (Homebrew on a Mac, winget on Windows). Then it prints five numbered steps:

1. It checks GitHub for a newer version and offers to update. The answer is no unless you type y,
   and a run with no terminal also answers no. If the update changes the app version, the script first
   prints a warning that every phone must update too. It skips this when the folder has changes of its
   own, or there is no internet.
2. It finds Python 3.11 or later, or offers to install it the same way. Then it creates a `.venv`
   folder and installs the Mission Control package into it.
3. It installs and builds the Mission Control console, the web page you open in your browser.
4. It asks once whether to install the optional `cloudflared` tool, for reaching phones over the
   internet. The default answer is no. It remembers your answer in `~/.brx-mcp/start.json`. If
   `cloudflared` is already installed through Homebrew or winget, the script updates it to the newest
   release on every start. Otherwise it prints the command to run. It warns when the installed
   version is below Cloudflare's minimum (2026.10.2). It checks for a newer release at most once a
   day. A failed update never stops the start.
5. It starts Mission Control and opens it in your browser.

Run the script again for every match. It skips every step it already did.

While Mission Control runs, it keeps the laptop awake on macOS, Windows, WSL and Linux, and prints a
`keep-awake:` line that says how. Keep the laptop plugged in and the lid open.

On Debian or Ubuntu, install `python3-venv` first: `sudo apt install python3-venv`. Step 2 needs it
to create the `.venv` folder. Without sudo, run `./start.sh --get-pip`: it makes the folder without
`python3-venv`, then downloads pip's installer from `https://bootstrap.pypa.io/get-pip.py` and runs it.

### Without git

On the [GitHub page](https://github.com/tony99nyr/open-brx), click the green **Code** button, then
**Download ZIP**. Unzip it. On Windows, double-click `start.cmd` in the unzipped folder. On macOS or
Linux, open a terminal in the unzipped folder and run:

```
sh start.sh
```

On a Mac you can double-click `Start Open BRX.command` instead. A downloaded file is not signed by Apple. If
macOS says it cannot verify it, click **Done**, open **System Settings > Privacy & Security**, click
**Open Anyway** beside the file's name, then **Open**. macOS asks only once.

The script cannot update a download: to get a newer version, download it again. To install git instead, see
[git-scm.com](https://git-scm.com/downloads).

### Useful flags

- `--demo` runs a demo instead: 8 pretend players and phones, no taggers, nothing saved.
- `--setup-only` sets everything up, then stops instead of starting Mission Control.
- `--no-update` skips the GitHub update check and the `cloudflared` update. It still warns when
  `cloudflared` is older than the minimum.
- `--yes` accepts the default answer to every question, for an unattended run. It never deletes a
  broken `.venv` folder: it stops and asks you to delete it.
- `--cloudflared` asks about `cloudflared` again, even if you said no before.
- `--get-pip` makes the `.venv` folder on Debian or Ubuntu without `python3-venv` (see above).
- `--report` makes a bug report for your newest session and opens a prefilled GitHub issue. See
  [Running a match](/docs/run-a-game/) → *Reporting a problem*.
- `--help` prints all the options.

Anything after `--` goes to Mission Control itself, for example `./start.sh -- --port 9000`.

## The manual path

Use this if you manage Node.js and Python yourself, or you only want the command line tools.

### Installing the Python package

From a clone of the repository:

```
python -m venv .venv
.venv/bin/python -m pip install -c mcp/constraints.txt -e './mcp[mc]'
```

Requires Python 3.11 or later. The `[mc]` extra adds the packages Mission Control needs
(`websockets`, `starlette`, `uvicorn`, `zeroconf`), and `pyserial`, which `enroll`, `armory` and
`usb-query` need to read a tagger over USB. Leave it off if you only want the other command line tools
and the MCP server.

Every command below runs through that same virtual environment's Python: `.venv/bin/python` on
macOS and Linux, `.venv\Scripts\python.exe` on Windows. Activate the venv first
(`source .venv/bin/activate`) if you would rather type a bare `python`.

### Building the console

**Build the web UI first, and again after every `git pull`.** Mission Control serves the console
from `webapp/mc/dist`, which is not in the repository and is not rebuilt for you:

```
cd webapp/mc && npm ci && npm run build
```

Requires Node.js 22.12 or later. A page that says "UI not built" means this step was skipped. A
console that is missing a control you expect means the build is older than the code: rebuild, then
hard-reload the browser tab.

### Running Mission Control

```
.venv/bin/python -m brx_mcp.mc
```

Mission Control keeps its identity in `~/.brx-mcp/`. Host from the same laptop each time, or
[copy three files to the new one](/docs/run-a-game/#before-each-match-day).

The server prints its URL and an operator token on launch; open the link it prints, including the
`#tok=` part. A restart mints a new token. Mission Control binds its ports before it prints the URL.
If a port is busy, it exits with one line that names the port. A second Mission Control started on other
ports also stops, because only one may use your saved games at a time: it names the first one's process id
and port. Stop that one, or the program on the port, then start again.

For a no-hardware demo:

```
.venv/bin/python -m brx_mcp.mc --demo --fake-net
```

`--demo` seeds a roster of players and taggers; `--fake-net` simulates the phone nodes in memory, so
the demo needs no phones and no taggers.

`npm run mc` (or `node scripts/mc.mjs`) starts Mission Control once the setup above is done. It skips the update, install and
`cloudflared` steps, but it still rebuilds an old console and checks that the ports are free. It shows Mission Control's
debug lines only when you pass `-v` (`npm run mc -- -v`); the session log keeps them either way.

### First contact with a tagger

```
.venv/bin/python -m brx_mcp scan
.venv/bin/python -m brx_mcp diagnose <address>
.venv/bin/python -m brx_mcp identify <address>
.venv/bin/python -m brx_mcp listen <address> [seconds]
```

`scan` finds every tagger in Bluetooth range. `diagnose` reads one tagger's firmware, ping latency
and battery; `identify` only confirms it answers and which generation it is. `listen` opens a
read-only console on a tagger's live traffic.

To test two taggers on a table with no phones, `python -m brx_mcp play tdm <address1> <address2>` runs a short scored
game. It is a bench test, not a way to host: every tagger must stay within Bluetooth range of the laptop.

### The MCP server, for agents

```
.venv/bin/python -m brx_mcp
```

With no subcommand, `brx-mcp` runs as an MCP server over stdio, so an agent can drive the bench
directly: scan, connect, send, wait for events, read diagnostics, and panic.

## Reaching phones over the internet

Optional, and only needed for players whose phone has a data plan but no Wi-Fi. Reaching phones over
the internet needs `cloudflared` on the Mission Control laptop. The start script above offers to
install it for you and keeps it current (version 2026.10.2 or later). By hand it is `brew install cloudflared`
on a Mac, or `winget install Cloudflare.cloudflared` on Windows. To update it by hand, run
`brew upgrade cloudflared` on a Mac or `winget upgrade -e --id Cloudflare.cloudflared` on Windows. On
Debian or Ubuntu, download the `.deb` for your CPU from the
[cloudflared releases](https://github.com/cloudflare/cloudflared/releases/latest) and run
`sudo dpkg -i` on it. On other Linux distributions, use the
[Cloudflare downloads page](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/). No account is needed. See
[Host a game day](/docs/host/#the-internet-backup-backhaul).

## The Android app

Download the current build from [`/download/`](/download/). The page also says how to build the app for iOS.
