# Configuring an instance

The engine holds no personal data. An instance is a config file plus a data folder.

Settings are environment variables. They can be written as `KEY=VALUE` lines in `~/.config/agentdesk/env`
(or the file named by `DASH_CONFIG`). A variable set in the environment wins over the file.

## Basics

| Variable | Default | Meaning |
|---|---|---|
| `HOST`, `PORT` | `127.0.0.1`, `8420` | listen address |
| `DASH_NAME` | `agentdesk` | name in the sidebar, the tab title and the installed app |
| `DASH_HOME` | `~/.local/share/agentdesk` | base folder of everything below |
| `DASH_DATA`, `DASH_FILES` | `$DASH_HOME/data.json`, `/files` | settings and notes, uploaded files |
| `DASH_SECRETS` | `$DASH_HOME/secrets` | `github-token`, `caldav.env` (`CALDAV_URL`, `CALDAV_USER`, `CALDAV_PASS`, `CALDAV_CAL`) |
| `DASH_BACKUPS`, `DASH_TRASH` | `$DASH_HOME/backups`, `/trash` | hourly copies, deleted files |
| `DASH_GH_CACHE`, `DASH_TERM_STATE`, `DASH_TERM_IMG` | under `$DASH_HOME` | cache, terminal state, pasted images |
| `DASH_REPOS_DIR` | `~/repos` | clones, laid out as `<owner>/<repo>` |
| `DASH_RADICALE` | `~/.local/share/radicale/collections` | backed up hourly if present |
| `DASH_ALLOWED_HOSTS` | | extra Host names, comma separated (tailnet names are accepted already) |
| `DASH_HTTPS` | tailnet name on port 8443 | https address shown for notifications and dictation |

`GITHUB_TOKEN` or `GH_TOKEN` can replace the token file.

## Terminals

Chat is the default view of every terminal; each device can choose the terminal view in Settings. What the agents ask is read
from their screen (`dialog.py`, tested on real captures in `tests/screens`): after an agent update changes its screens, an
unread window still shows in the Chat as raw text with keys; add a capture (`tmux -L dashboard capture-pane -p -e -t <id>`)
and adapt `dialog.py`.

| Variable | Default | Meaning |
|---|---|---|
| `DASH_TMUX` | `agentdesk` | tmux server name (`tmux -L`) |
| `DASH_LOCAL_TERMINALS` | off | allow terminals from loopback (without Tailscale) |
| `DASH_BYPASS` | off | offer the variants that skip the agent's permission prompts |
| `DASH_AGENT` | `claude-ask` | kind started by the one-click run buttons; for an issue, what Auto opens when no tier is set, and whether assigned agents skip permission prompts (`claude`, `agy-auto`, `opencode-auto`; OpenCode always asks) |
| `DASH_ASSIGN` | `$DASH_HOME/assign.json` | tier Auto reached on each issue, and the failures already counted |
| `DASH_PROGRAMS` | | replace commands: `kind=command;kind=command` |
| `DASH_SCOPE` | on if `systemd-run` exists | `0` keeps the tmux server in the service's own cgroup |
| `DASH_SCRUB_PREFIXES`, `DASH_SCRUB_DIR` | | variables and PATH entries that must not reach a terminal |
| `DASH_OPENER` | | command that opens links printed in a terminal |
| `DASH_STT` | `ws://127.0.0.1:8093/...` | streaming transcription server for dictation |
| `DASH_STT_SILENCE_MS` | `1000` | silence after speech that ends a dictation and triggers transcription (endpointing) |
| `DASH_STT_VAD_RMS` | `400` | PCM16 RMS level above which audio counts as speech (16 kHz mono) |
| `DASH_STT_MIN_SPEECH_MS` | `160` | minimum speech before silence can end the utterance |
| `DASH_TALK_URL` | off | realtime voice model WebSocket for the Talk button; the path picks the protocol: `…/api-ws/v1/live?model=qwen-audio-4-live` (full-duplex, billed per second while the line is open) or `…/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime` (turn based, OpenAI-compatible); empty hides the button |
| `DASH_TALK_VOICE` | `Tina`, `zhixia` on Live | voice of the spoken replies (each model has its own list) |
| `DASH_TALK_LIVE_MODEL` | `beta` | Live only: version of the speech model. `beta` keeps talking through a "mm-hmm" but swallows French word endings ("fini", "envoyé"); `alpha` says them clearly and stops at every sound you make |
| `DASH_TALK_IDLE_MIN` | `15` | Live only: hang up after that many minutes without speech (four times longer while an agent works on a request given by voice); `0` never hangs up |
| `DASH_TALK_KEY_FILE` | `$DASH_SECRETS/qwen-api-key` | API key file for the voice model (else `DASHSCOPE_API_KEY`) |
| `DASH_TALK_DEFAULT_<HARNESS>_MODEL` | `opencode-go/deepseek-v4.1-flash` (opencode), `gemini-4-carbon-medium` (agy) | model used by `open_terminal` when the voice request names none |
| `DASH_TALK_MEMORY` | `$DASH_HOME/talk-memory.md` | persistent voice rules, one per line, saved by `remember_rule` and loaded into every Talk session |
| `DASH_TALK_JOURNAL` | `$DASH_HOME/talk-journal.jsonl` | one JSON line per Talk call: user and assistant text, tool calls, start and end times |
| `DASH_TALK_RECALL` | `hindsight` if installed | command that searches past agent sessions, read only, used when a voice question is about the past; only extracts on topic are sent to the voice provider; `off` hides it |
| `DASH_PUSH` | `$DASH_HOME/push.json` | signing key and subscribed phones. Notifications on a phone while the page is closed need the Python package `cryptography` and the https address; each phone turns them on or off in Settings. The text is encrypted for the phone, the push service of its browser (Google, Mozilla, Apple) only carries it |
| `DASH_PUSH_CONTACT` | `mailto:push@example.com` | contact given to the push service, as the protocol asks; Apple may want a real one |
| `DASH_LIMIT_SCRIPT`, `DASH_RESUME_MESSAGE` | off | resume a terminal after a usage limit resets (script contract below) |
| `DASH_AGENT_CHAIN` | | ordered fallbacks for tasks launched from outside the page (`term.py agy …`, e.g. alert repairs): `agy[:model[:thinking]]`, `opencode[:provider/model[#thinking]]` or a bare `provider/model[#thinking]` (OpenCode). An `agy` entry is skipped while its quota is exhausted (`agy usage`); an `opencode` entry is probed with one tiny `opencode run` and skipped when it does not answer. The first entry that answers opens the terminal (Antigravity interactive, thinking as `--effort`; OpenCode via `opencode run -m provider/model#thinking`); when none does, Antigravity opens as usual. Editable in the page (⚙ dialog, "Repair agents": per entry a harness select, a provider select for OpenCode, a model select and a thinking select, the model lists fed by `agy models` and `opencode models --standalone`), which rewrites this line of the settings file; a read-only file is shown but cannot be saved |
| `DASH_SKILL_SUMMARIES` | | JSON file of skill summaries for the "/" menu |
| `DASH_USAGE` | off | show Antigravity, Claude, OpenCode Go, Codex and Grok plan usage in the sidebar; Settings → Display picks the plans shown; the others open with a click on the block and are read ahead every 10 minutes. The tooltip gives the end or renewal of the subscription (set in Settings → Display for Claude and Antigravity, which do not give it). Each uses the login of its own CLI on this PC (`codex` is run, `$GROK_HOME/auth.json` is read and `grok models` renews it once expired) |

### Second machine (optional)

`DASH_REMOTE_HOST` (ssh host), `DASH_REMOTE_ID` (stored with each terminal), `DASH_REMOTE_LABEL`,
`DASH_REMOTE_VIEW` (this home as mounted there), `DASH_REMOTE_MOUNT` (its home as mounted here).

## Auto policy

"Assign to agent" on an issue uses Auto. Its tiers are the agent loop's coding chain (`ui.loop.fix_chain` in `data.json`,
else the `fix_chain` that `DASH_LOOP_CMD` reports), edited on the Agent loop page, Models tab; without a loop, "Edit Auto
tiers" in the picker opens the same editor alone. Entries, cheapest first, comma separated:
`claude[:model[:effort]]`, `agy[:model[:effort]]`, `provider/model[#effort]` (OpenCode). An effort the program does not
know is left out. `local:…`, `codex:…` and `grok:…` entries belong to the loop: kept as they are by the editor, skipped
by Auto. The loop reads the others too ([syntax](https://github.com/mahdidaemon/agent-loop/blob/main/loop/chain.py)),
except a `claude` entry without a model. With no tier at all, Auto opens the `DASH_AGENT` agent.

A first assignment takes the first tier. Assigning the same issue again with Auto goes one tier up only after a new
failure: CI red or changes requested on an open pull request that fixes the issue (`Fixes #n` in its body, which the
agent is told to write), or the issue listed as blocked or failed by the loop (which is how it reports too many failed
attempts). Only pull requests of your account or labelled `DASH_AGENT_LABEL` count, and reviews from people who can write
to the repository. An issue that already has such a failure starts on the second tier. A red CI counts once per commit
and a request for changes once per review: a comment or a label on the pull request changes nothing, a new push that is
still red does. What an agent says about the difficulty is never read.

## GitHub conventions

| Variable | Default |
|---|---|
| `DASH_LABELS` | `ai=ai-only,ai_me=ai-then-me,me=mine,doing=status:in-progress,review=status:to-review,high=prio:high,low=prio:low` |
| `DASH_CHECK_MARKER` | `In Claude Code` (in an event note: a check an agent can run) |
| `DASH_DUE_LABEL` | `Due:` (written as `**Due:** 2026-01-31` in the issue body) |

## Project icons

Every repository has an icon: the best app icon or favicon found in its local clone (`public/favicon.svg`,
`icons/icon-192.png`, `apple-touch-icon.png`, `browsie-192.png`, ...; horizontal wordmarks and white/dark variants
rank lower; logos of nested client sites in a multi-site repository are ignored), else a drawn icon matching its name or
description (folder by default) with a stable tint. They are shown in terminal tabs,
terminal pickers and the project list. Per project and on/off choices live in `data.json` under `ui`:

- `ui.repoIcons`: `{"owner/repo": "auto" | "asset:<path in the clone>" | "lucide:<name>" | "none"}` (absent = `auto`).
- `ui.termIcons`: `false` hides them in terminals.
- `ui.sideIcons`: `false` hides them in the project list and project pages.

Settings → Project icons edits them. The clone is rescanned at most every two minutes; assets are served by
`/api/repo-icon?repo=owner/repo&p=<relative path>` (image files inside the clone only).

## Optional integrations

- Calendar feed: `DASH_FEED_CMD` prints a JSON list of `{"id", "date", "title", "description", "url", "days"}`,
  copied into the calendar `DASH_FEED_CAL` (default `feed`) every 10 minutes. `DASH_FEED_STATE` remembers what was written.
- `DASH_REPO_RENAMES`: a file with one `old/name new/name` per line (quotes optional, `#` comments).
- `DASH_LIMIT_SCRIPT`: a Python file defining `detect(result, exit_code, now=)`. `result` is
  `{"type": "result", "is_error": True, "result": <error text>}`; return `None`, or
  `{"resume_at": <epoch>, "label": <time shown>, "message": <text>}`.
- `DASH_HASH_ALIASES`: `old=new,...` page addresses, so that older bookmarks keep working
  (first segment, and the view name after `calendar`).
- `DASH_ROUTINES_URL`: a scheduler page shown in the calendar, read at `DASH_ROUTINES_PATH`
  (default `/api/state`). Expected JSON: `tasks[]` (`id`, `name`, `description`, `active`, `paused`,
  `when` as a systemd OnCalendar expression, `project`, `last{status, started}`),
  `others.timers[]` (`unit`, `name`, `command`, `system`, `active`, `ours`, `running`, `result`, `last`)
  and `runs[]` (`task`, `started`, `status`). A run status is `ok`, `running`, or one containing
  `fail`, `interrupt`, `timeout` or `limit`.
- `DASH_ROUTINES_ALIASES`: `source=expected,...`, for a scheduler that names fields or statuses
  differently.
- [browsie](https://github.com/mahdidaemon/browsie): list instances in `DASH_AGENTS`
  (default `~/.config/agentdesk/agents.json`): `{"instances": [{"key", "label", "dir"}]}`.
  `DASH_AGENTS_LINKS` keeps the issue to task links, `DASH_RESULT_MARKS` older result headers.
- `DASH_HUB_ORIGIN`: origin of a page that embeds the dashboard in an iframe and sends it a theme.
- `DASH_HUB_OPEN`: address that opens that page on the dashboard; a click on a phone notification opens it (installed app) instead of the dashboard alone.
- Agent loop: `DASH_LOOP_CMD` reads a JSON list of repositories on stdin and prints
  `{"repos": {name: {"default_off", "locked", "candidates", "source", "added"}}, "loop": {"candidates",
  "candidate_list", "last_run": {"running", "started", "ended"}, "week": {"rejected"}}}`.
  Pull requests are found by `DASH_AGENT_LABEL` and `DASH_APPROVAL_LABEL`; `DASH_AGENT_MODEL_RE`,
  `DASH_AGENT_REVIEW_RE`, `DASH_AGENT_CHECK_RE` parse their body.
- API budget: `DASH_API_BUDGET` (see `api_budget.py`).

## Agent status hooks

Claude Code (`~/.claude/settings.json`), same command for each event:
`UserPromptSubmit`, `PostToolUse`, `PostToolUseFailure`, `PermissionRequest`, `Notification`, `Stop`, `SessionStart`, `SessionEnd`.

```json
{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "python3 /path/to/agentdesk/hooks/claude-status.py"}]}]}}
```

pi and opencode: see `pi-extension/README.md` and `opencode-plugin/README.md`.

State file contract, for your own hook: `$DASH_TERM_STATE/$DASH_TERM.json` holds
`{"state": "busy"|"wait"|"done", "t": epoch, "msg": "", "ask": bool, "agent": "Claude"}`, plus `"bg": n` with
`done` when n commands started by the agent still run (shown at once, notified after 10 minutes without a resume), and
`$DASH_TERM.claude.json` holds `{"transcript": path, "session": id}`.

## Running as a service

```ini
[Service]
WorkingDirectory=%h/agentdesk
ExecStart=/usr/bin/python3 server.py
```
