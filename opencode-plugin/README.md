# opencode status plugin

Link `dashboard-status.js` into `~/.config/opencode/plugins/` and the folder `dashboard-tab/` next to it. Inside a
dashboard terminal (`DASH_TERM` set) they write the same state file as the Claude Code hook (`busy`, `wait`, `done`) and
note the displayed conversation so the Chat view shows it and a reboot can resume it. Dashboard terminals start opencode
with `--standalone` so that the plugin sees the right terminal.
