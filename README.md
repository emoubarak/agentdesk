# agentdesk

<p align="center"><img src="docs/demo.png" alt="Issues of three demo projects, the ones due soon first" width="100%"></p>

**See which GitHub issues need you, and follow your coding agents from a computer or a phone.** A self-hosted page for
one developer: the issues of all your accounts, a CalDAV calendar, per-project notes, and terminals running Claude
Code, opencode, pi or Antigravity.

- **One list of issues.** Every account and organisation; overdue and due-this-week issues come first.
- **Terminals that stay.** Backed by tmux: they survive a closed tab or a server restart and reopen after a reboot.
- **No need to watch them.** With the [status hooks](docs/instance.md#agent-status-hooks), a dot and a notification
  say when an agent finishes or asks something.

## Install

Look first, on synthetic data in a temporary folder:

```sh
git clone https://github.com/emoubarak/agentdesk && cd agentdesk
python3 demo/run.py
```

```
Demo: http://127.0.0.1:8765  (Ctrl+C stops it)
```

Then on your own issues:

```sh
mkdir -p ~/.local/share/agentdesk/secrets
# put a GitHub token in ~/.local/share/agentdesk/secrets/github-token (chmod 600)
DASH_LOCAL_TERMINALS=1 python3 server.py    # http://127.0.0.1:8420
```

`DASH_LOCAL_TERMINALS=1` opens terminals to anything that can reach that port: read [Security](#security) first.

## Requirements

Linux, Python 3.10+ (standard library only), git. tmux for terminals; a GitHub token for issues; a CalDAV server
(tested with Radicale) for the calendar. Node is needed only for the tests.

## Features

- Open issues of your account and organisations, as lists or boards, with due dates, priority and who handles each one.
- A calendar (day, week, month, 6 months) from any CalDAV server, with issue due dates on it.
- Terminals in the page, backed by tmux: they survive a closed tab or a server restart and reopen after a reboot.
- Status dots and notifications when an agent finishes or asks something, and a Chat view of its conversation.
- A phone layout with a key bar, image paste and optional dictation.
- Optional integrations, off by default: [browser-agents](https://github.com/emoubarak/browser-agents), a second
  machine over ssh, a calendar feed, a coding-agent loop. See [docs/instance.md](docs/instance.md).

## Security

A terminal is a shell on the machine. By default the server listens on loopback and refuses terminals there; access
from other devices goes through Tailscale, limited to untagged devices of your own account, and requests arriving
through Tailscale Funnel are refused. `DASH_LOCAL_TERMINALS=1` lets any local process, and anything that can reach
the loopback port, open a shell. There is no password: do not expose the port any other way.

## Scope

- Owns the page for your issues, calendar, notes and agent terminals.
- Does not include a coding agent, a CalDAV server or a scheduler, and does not merge pull requests.
- Writes to GitHub when you act in the page: issues (including deletion), comments, labels and new repositories.
- For issues assigned to browser-agents, it also writes by itself: result comments, status labels, and closing after a finished one-time task.
- Works with [browser-agents](https://github.com/emoubarak/browser-agents), a scheduler page, a transcription server and a second machine over `ssh`, if configured. Without them those features are off.

## Data sources

Links checked 2026-12-24.

- Issues and pull requests: official GitHub [GraphQL](https://docs.github.com/en/graphql) and REST APIs, with your token.
- Calendar: your server over [CalDAV](https://www.rfc-editor.org/rfc/rfc4791).
- Terminals: local `tmux`, or `tmux` on the second machine.
- Agent status, chat and API spend estimate: local hook files and transcripts.
- Clones: local `git`, and `gh repo clone`.
- Dictation: audio from the viewing device's microphone, relayed to the server set in `DASH_STT`.

## Tests

    python3 -m unittest discover -s tests    # HTTP, iCal, terminals (needs tmux)
    npm ci && node --test tests/*.test.js    # the page in jsdom

## Design choices

- One Python process without dependencies and one HTML file without a build step.
- The WebSocket relay is written by hand so terminals share the page's origin and access check.
- tmux sessions run in their own systemd scope, outside the server's unit.
- GitHub is read with one search instead of nested per-repository queries, served from cache and refreshed behind.
- The size of a shared terminal belongs to the device that types; other devices show a scaled copy.

## Known limits

- One user. GitHub only.
- Linux only (`/proc`, systemd scopes when present).
- Agent screens are partly read from the terminal (drafts, Antigravity prompts), so a CLI update can break that.

Vendored: xterm.js, marked, DOMPurify, Inter, each with its license under `vendor/`.

MIT, El Mahdi Moubarak.
