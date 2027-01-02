# Agents

**Read [`CLAUDE.md`](CLAUDE.md).** It is the one instruction file for any coding agent working in this repo
(hard rules, environment, layout, where the docs start); the name is only the convention of the tool it was
written for first. Nothing in it needs that tool:

- most procedures it cites as "skills" are plain markdown under [`.claude/skills/`](.claude/skills/); read and
  follow them like any doc. Where one says to spawn parallel review agents or track findings with a task tool,
  run the passes one after another yourself and keep the list in a scratch file. Two named skills,
  `ui-build-verify` and `polish-loop`, live only in the maintainer's own home folder, not in this repo — an
  outside agent will not find them and should follow the fallback each caller gives (a real browser, every
  control, a stale server, for `ui-build-verify`; a review-then-fix pass for `polish-loop`);
- the `brx` tagger instrument is a standard stdio MCP server (`python -m brx_mcp`) and works with any MCP client;
- session state lives in the repo, not in a tool's memory: `docs/HANDOFF.md`, `docs/FOLLOWUPS.md`,
  `docs/experiment-log/`.

## I am building my own device

You have your own board that drives a tagger and you want it to join Mission Control as a player. Read
[`docs/build-a-device.md`](docs/build-a-device.md) and use `python -m brx_mcp.mc.device_check`. The land lane, the
session close and the bench rules in `CLAUDE.md` are for maintainers of this repo. They do not apply to you. The
safety rules for the tagger do.
