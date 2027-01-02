<div align="center">

# agentdesk

**Self-hosted cockpit for GitHub issues, coding-agent terminals, automated PR loops, and CalDAV calendars.**

[![License: MIT](https://img.shields.io/badge/license-MIT-3a9bff)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3a9bff)
![Zero Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-30d158)
![Agents](https://img.shields.io/badge/agents-any%20CLI%20agent-7c5cff)

<p>
  <a href="#quick-start">Quick Start</a> ·
  <a href="#features">Features</a> ·
  <a href="#agent-loop">Agent Loop</a> ·
  <a href="#security">Security</a> ·
  <a href="#architecture">Architecture</a>
</p>

<img src="docs/demo.gif" alt="AgentDesk walkthrough: multi-org GitHub issues, project view, calendar, and persistent coding-agent terminals" width="100%">

</div>

---

## Why AgentDesk?

Running multiple coding agents across dozens of repositories means juggling browser tabs, lost SSH terminals, scattered GitHub notifications, and forgotten PRs. **AgentDesk** puts everything on one fast, zero-dependency, self-hosted page that works on desktop and mobile:

- **One unified issue tracker** across all your GitHub accounts and organisations, with overdue/due-soon triage, filters, and Kanban boards.
- **Persistent terminals backed by `tmux`** for any CLI agent (OpenCode, Antigravity, Pi, Codex, Claude Code, or plain shells). Sessions survive closed tabs, server restarts, and reboots.
- **Agent-agnostic status & Chat view**: hook-driven status dots and notifications tell you when an agent finishes or needs input, without babysitting terminals.
- **Built-in Agent Loop control plane**: monitor automated issue-to-PR runs, configure multi-model fallback chains, set per-repo `auto-merge` / `pr-only` modes, retry blocked tickets, and inspect headless alert repairs.

## Quick Start

Try the live demo on synthetic data in 10 seconds (no token required):

```sh
git clone https://github.com/mahdidaemon/agentdesk && cd agentdesk
python3 demo/run.py
# Demo: http://127.0.0.1:8765  (Ctrl+C stops it)
```

Run on your own GitHub accounts:

```sh
mkdir -p ~/.local/share/agentdesk/secrets
# Save a GitHub token to ~/.local/share/agentdesk/secrets/github-token (chmod 600)
DASH_LOCAL_TERMINALS=1 python3 server.py    # http://127.0.0.1:8420
```

> **Note:** `DASH_LOCAL_TERMINALS=1` allows shell access from localhost. Read [Security](#security) before exposing it.

## Features

| Area | What you get |
| :--- | :--- |
| **Multi-org Issues** | All open issues across accounts and orgs in list or board views, with priority, due dates, sticky filter sidebar, and fast keyboard search (`/`). |
| **Assign to agent** | On an issue you opened in a cloned repository: the button starts the "Auto" choice, the chevron beside it picks Claude, Antigravity or OpenCode with a model and a reasoning effort (last choice kept per repository). The tab is named after what was started (`#19 Claude opus max`), also shown on the issue. Auto's tiers are the agent loop's coding chain, and it moves down them only on [verifiable failures](docs/instance.md#assign-to-agent). |
| **Persistent Terminals** | WebSocket-relayed `xterm.js` sessions backed by `tmux` in their own systemd scope, plus optional remote machine terminals over SSH. Each repository shows its own icon (its favicon or app icon, including repo-named app icons, when the clone has one; logos of unrelated nested client sites are ignored) in terminal tabs and the project list, configurable in Settings. |
| **Chat View & Hooks** | Terminals open as a chat (one click back to the terminal view, default set per device in Settings). Questions, permissions, plans, menus and first-run screens of Claude Code, OpenCode, Antigravity and Pi are answered there, and a terminal without agent shows its command line. Above the message box, model and reasoning-effort selectors follow the agent: Claude Code has two lists (sent as `/model` and `/effort`, which also become its defaults for future sessions; the effort reads "Effort" until the conversation says which one is set), Antigravity and OpenCode have two buttons that open their own pickers in the chat (`/model` and `/effort`, `/models` and `/variants`), and other terminals have none. A permission asked by an Antigravity sub-agent shows in a card that leaves the message box usable, with Approve (only when the command is read whole) and Manage. A usage limit error recorded by Claude Code or Antigravity stands out as "Usage limit reached". Live conversation view with file attachments (images, video, audio, PDF, Markdown, code) and an in-page preview: cited files become clickable chips in the message, an image embedded in Markdown (`![alt](/path/shot.png)`, `file://` too) shows as a picture, and clicking a cited folder lists its previewable files on demand. Pictures sent to Claude Code (png, jpg, gif, webp) show as thumbnails in your message, also after a reload, and a file whose path stays in the message text shows as a file card. This does not cover pictures that OpenCode or Pi record as attachments: once recorded, they can show only as a "File" / "N files" label. A collapsible left panel (remembered across visits, drawer on touch screens) shows the current chat's details and lists every shared media/file to open it directly. Messages sent by another agent session appear in their own block with the sender session name, whether the agent was working or waiting when they arrived. Status dots (`working`, `waiting`, `done`) work for any CLI agent via simple hook scripts ([docs/instance.md](docs/instance.md#agent-status-hooks)). A Claude permission prompt answered in the terminal stops showing as `waiting` a few seconds after it was raised, without waiting for the command to finish. |
| **Agent Loop (`#loop`)** | Dedicated tab for [agent-loop](https://github.com/mahdidaemon/agent-loop): active PRs with cloud review verdicts, blocked-ticket retry, per-repo `auto-merge` / `pr-only` / `off` modes, model fallback chains, and headless repair logs. |
| **CalDAV Calendar** | Day, week, month, and 6-month views synced with any CalDAV server (tested with Radicale), showing issue due dates alongside events. |
| **Mobile-First Controls** | Responsive layout with a virtual key bar, image paste, and optional speech-to-text dictation (`DASH_STT`) that ends an utterance automatically after a short silence (manual stop still works). |
| **Voice Control (optional)** | Talk button: hands-free voice over a realtime model (natural full-duplex with Qwen-Audio-4-Live, or turn based with Qwen Omni Realtime) that passes your requests to the agents and tells you their answers: list, read, read the chat, answer, interrupt, rename, move or close terminals, send instructions, open a terminal locally or on the remote machine (opencode, claude, agy or shell) with a chosen harness and model, start an agent in an open shell, change Claude's model, get the agent's answer spoken when it finishes or waits, navigate issues and calendar, answer about past sessions when [hindsight](https://github.com/emoubarak/hindsight) is installed (read only), and remember durable rules by voice (`DASH_TALK_*`). |

## Agent Loop

When paired with [agent-loop](https://github.com/mahdidaemon/agent-loop) (optional), the `#loop` tab becomes your autonomous PR dashboard:

- **Activity**: open agent PRs with CI state and review verdict, external PR security reviews, ready queue, and one-click `Retry` on blocked tickets.
- **Projects**: toggle repos on/off, choose `auto-merge`, `pr-only` (staging/manual release), or `off`, set target base branches, and see detected capabilities (`Graph`, `UI`, `Browser`).
- **Models & Guardrails**: configure ordered fallback chains for fixing and reviewing (local GPU + cloud providers) and daily limits. The coding chain is also the tier list of [Assign to agent](docs/instance.md#assign-to-agent).
- **Repairs**: inspect headless alert repair runs without cluttering your working terminals.

## Security

A terminal is a shell on the host. By default, AgentDesk binds to loopback and refuses terminal access there. Remote access is designed for **Tailscale**, restricted to untagged devices on your own tailnet, and requests arriving through Tailscale Funnel are rejected. There is no built-in password; do not expose the port on a public network.

## Requirements

- Linux, Python 3.10+ (standard library only), `git`, `tmux`
- A GitHub token for issues/PRs; optional CalDAV server for the calendar
- Node.js is only needed to run the frontend test suite

## Architecture

- **One Python process** (zero pip dependencies) and **one HTML file** (zero build step).
- **Hand-written WebSocket relay** so terminals share the page's origin and access checks.
- **SWR caching** for GitHub GraphQL and loop status so switching tabs stays instant.
- **Optional integrations** (off by default): [agent-loop](https://github.com/mahdidaemon/agent-loop), [browsie](https://github.com/mahdidaemon/browsie), [routines](https://github.com/mahdidaemon/routines), remote SSH host, and local STT. See [docs/instance.md](docs/instance.md). The issues view does not assign issues to browsie; issues already linked to it keep their status, and their schedules can be stopped from the issue.

## Tests

```sh
python3 -m unittest discover -s tests    # HTTP, iCal, terminals (needs tmux)
npm ci && node --test tests/*.test.js    # UI tests in jsdom
```

## License

MIT, El Mahdi Moubarak. Vendored frontend libraries (`xterm.js`, `marked`, `DOMPurify`, `Inter`) carry their own licenses under `vendor/`.
