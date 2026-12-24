#!/usr/bin/env python3
"""On the remote machine, before Claude Code starts in a mounted folder: approve it if the same folder is already
approved on the host machine, so the trust prompt is not asked twice."""
import json
import os
import sys

MOUNT = os.environ.get("DASH_REMOTE_VIEW", "/mnt/dash-home")
HOME_ON_HOST = os.environ.get("DASH_REMOTE_HOME", "")
d = os.path.realpath(sys.argv[1]) if len(sys.argv) > 1 else ""
if not (d == MOUNT or d.startswith(MOUNT + "/")):
    sys.exit(0)
if not HOME_ON_HOST:
    sys.exit(0)
local = HOME_ON_HOST + d[len(MOUNT):]
try:
    with open(os.path.join(MOUNT, ".claude.json")) as f:
        src = json.load(f).get("projects") or {}
except (OSError, ValueError, AttributeError):
    sys.exit(0)
trusted, x = False, local
while x and x != "/":
    if (src.get(x) or {}).get("hasTrustDialogAccepted"):
        trusted = True
        break
    x = os.path.dirname(x)
if not trusted:
    sys.exit(0)
p = os.path.expanduser("~/.claude.json")
try:
    with open(p) as f:
        cfg = json.load(f)
except (OSError, ValueError):
    cfg = {}
if not isinstance(cfg, dict):
    cfg = {}
projects = cfg.setdefault("projects", {})
if not isinstance(projects, dict):
    projects = cfg["projects"] = {}
e = projects.setdefault(d, {})
if not isinstance(e, dict):
    e = projects[d] = {}
changed = False
for k in ("hasTrustDialogAccepted", "hasClaudeMdExternalIncludesApproved"):
    if e.get(k) is not True:
        e[k] = True
        changed = True
if changed:
    tmp = p + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(cfg, f)
        os.replace(tmp, p)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
