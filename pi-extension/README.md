# pi status extension

Link `dashboard-status.ts` into `~/.pi/agent/extensions/` (run `/reload` in an open pi session). Inside a dashboard
terminal (`DASH_TERM` set) it writes the same state file as the Claude Code hook: `busy`, `wait` when a `ctx.ui` window
waits for you, `done`. It also notes the conversation file so the terminal can resume it after a reboot.
