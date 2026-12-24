"""Settings come from environment variables, optionally read from a file. See docs/instance.md.

The file (DASH_CONFIG, default ~/.config/agentdesk/env) holds KEY=VALUE lines; a variable already set in the environment wins.
"""
import os

FILE = os.environ.get("DASH_CONFIG") or os.path.expanduser("~/.config/agentdesk/env")


def load(path=FILE):
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    for line in lines:
        key, sep, value = line.strip().partition("=")
        if not sep or key.startswith("#"):
            continue
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), os.path.expanduser(os.path.expandvars(value)))


load()
HOME = os.path.expanduser(os.environ.get("DASH_HOME") or "~/.local/share/agentdesk")


def path(env, *default):
    """The path in variable env, else a path under DASH_HOME."""
    v = os.environ.get(env)
    return os.path.expanduser(v) if v else os.path.join(HOME, *default)


def flag(env):
    return os.environ.get(env, "").lower() in ("1", "true", "yes")


# names of the GitHub labels the page writes; override with DASH_LABELS="ai=...,doing=..."
LABELS = {"ai": "ai-only", "ai_me": "ai-then-me", "me": "mine", "doing": "status:in-progress",
          "review": "status:to-review", "high": "prio:high", "low": "prio:low"}
for _pair in os.environ.get("DASH_LABELS", "").split(","):
    _k, _sep, _v = _pair.partition("=")
    if _sep and _k.strip() in LABELS and _v.strip():
        LABELS[_k.strip()] = _v.strip()

# text in bold before the date in an issue body; "Due:" is always read too
DUE_LABEL = os.environ.get("DASH_DUE_LABEL") or "Due:"
