"""Isolate every test run from ~/.config/agentdesk/env and live instance data, regardless of test order or runner."""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="agentdesk-tests-")
os.environ["DASH_CONFIG"] = os.devnull
for _k, _v in (
    ("DASH_HOME", _TMP),
    ("DASH_DATA", os.path.join(_TMP, "data.json")),
    ("DASH_FILES", os.path.join(_TMP, "files")),
    ("DASH_BACKUPS", os.path.join(_TMP, "backups")),
    ("DASH_TRASH", os.path.join(_TMP, "trash")),
    ("DASH_GH_CACHE", os.path.join(_TMP, "gh.json")),
    ("DASH_SECRETS", os.path.join(_TMP, "secrets")),
    ("DASH_AGENTS", os.path.join(_TMP, "agents.json")),
    ("DASH_AGENTS_LINKS", os.path.join(_TMP, "agent-links.json")),
    ("DASH_NO_SYNC", "1"),
):
    os.environ[_k] = _v
for _k, _v in (
    ("DASH_BYPASS", "1"),
    ("DASH_LOCAL_TERMINALS", "1"),
    ("DASH_SCOPE", "0"),
    ("DASH_SCRUB_PREFIXES", "RUNNER_,_RUNNER_,TERMINAL_"),
    ("DASH_SCRUB_DIR", os.path.expanduser("~/.runner")),
    ("DASH_REMOTE_ID", "laptop"),
    ("DASH_REMOTE_LABEL", "Laptop"),
    ("DASH_REMOTE_HOST", "laptop"),
    ("DASH_REMOTE_VIEW", "/mnt/dash-home"),
    ("DASH_REMOTE_MOUNT", "/mnt/dash-remote"),
):
    os.environ.setdefault(_k, _v)
