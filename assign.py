"""Assign an issue to an agent: a harness, model and reasoning effort chosen by hand, or by the "Auto" policy.

Auto's tiers are the agent loop's coding chain (data.json, ui.loop.fix_chain): cheapest first. An issue goes one tier up
only when something that can be checked says the last attempt failed (CI red or changes requested on its pull request,
ticket blocked or failed in the loop). The tier reached is kept in assign.json (DASH_ASSIGN), written here only."""
import json, os, re, threading

import config

HARNESSES = {"claude": "Claude", "agy": "Antigravity", "opencode": "opencode"}
EFFORTS = {"claude": ["low", "medium", "high", "xhigh", "max"], "agy": ["low", "medium", "high"],
           "opencode": ["low", "medium", "high", "xhigh", "max"]}
CLAUDE_MODELS = ["opus", "sonnet", "haiku"]
_MODEL = re.compile(r"[A-Za-z0-9][\w.\-/:~]{0,120}")  # never starts with "-": it is an argument of a command
_UNATTENDED = ("claude", "agy-auto", "opencode-auto")
_LOCK = threading.Lock()


def _path():
    return config.path("DASH_ASSIGN", "assign.json")


def tiers(chain):
    """[(harness, model, effort)] of a chain such as "local:m,agy:<model>[:<effort>],claude:<model>[:<effort>],
    <provider/model[#effort]>". "local" entries are the loop's own model: no terminal can be opened on it."""
    out = []
    for e in str(chain or "").split(","):
        e = e.strip()
        kind, _, rest = e.partition(":")
        if kind in ("claude", "agy"):
            model, _, effort = rest.partition(":")
        elif e == "opencode" or kind == "opencode" or "/" in e and kind != "local":
            kind, (model, _, effort) = "opencode", (rest if kind == "opencode" else e).partition("#")
        else:
            continue
        if model and not _MODEL.fullmatch(model):
            continue
        known = EFFORTS[kind] + (["minimal"] if kind == "opencode" else [])  # another one would stop the program
        out.append((kind, model, effort if effort in known else ""))
    return out


def default_tier(agent):
    """The single tier when no chain is set: the agent of the one-click buttons, with its own model and effort."""
    return (next((h for h in ("agy", "opencode") if agent.startswith(h)), "claude"), "", "")


def signals(repo, n, prs, blocked):
    """What says an attempt on this issue failed, as {fingerprint: text}. prs: the agent's open pull requests
    (github.agent_prs); blocked: the loop's blocked and failed tickets. A red CI is known by its commit and a request
    for changes by its date: a comment or a label on the pull request is not a new failure, a new push still red is
    one. What an agent says about itself is never read."""
    out = {}
    for p in prs or []:
        if str(p.get("repo", "")).lower() != repo.lower() or p.get("fixes") != n:
            continue
        if p.get("ci") in ("failure", "error"):
            out[f"ci:{p.get('url')}@{p.get('head')}"] = f"CI is red on PR #{p.get('n')}"
        if p.get("review") == "CHANGES_REQUESTED":
            out[f"review:{p.get('url')}@{p.get('asked')}"] = f"changes requested on PR #{p.get('n')}"
    for b in blocked or []:
        if str(b.get("key", "")).lower() == f"{repo}#{n}".lower():
            out[f"blocked:{b.get('status')}:{b.get('reason')}"] = f"{b.get('status') or 'blocked'} in the agent loop"
    return out


def _records():
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def auto(key, chain, agent, found):
    """The tier Auto gives issue key now; nothing is written (see record)."""
    ladder = tiers(chain) or [default_tier(agent)]
    last = _records().get(key)
    if last:
        level = last.get("tier", 0) + bool(set(found) - set(last.get("seen", [])))
    else:
        level = int(bool(found))
    level = min(level, len(ladder) - 1)
    h, model, effort = ladder[level]
    return {"harness": h, "model": model, "effort": effort if h != "opencode" or model else "", "tier": level + 1,
            "tiers": len(ladder), "signals": list(found.values())}


def record(key, pick, found):
    """An Auto assignment was opened: its tier, and the failures already counted."""
    with _LOCK:
        d = _records()
        d[key] = {"tier": pick["tier"] - 1, "seen": sorted({*d.get(key, {}).get("seen", []), *found})}
        os.makedirs(os.path.dirname(_path()) or ".", exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(_path() + ".tmp", _path())


def manual(d):
    """A choice made in the picker, checked. Raises ValueError."""
    h, model, effort = (str(d.get(k) or "") for k in ("harness", "model", "effort"))
    if h not in HARNESSES:
        raise ValueError("unknown harness")
    if model and not _MODEL.fullmatch(model):
        raise ValueError("invalid model")
    if effort and effort not in EFFORTS[h]:
        raise ValueError("unknown effort")
    if effort and h == "opencode" and not model:
        raise ValueError("choose a model to set the effort in opencode")
    return {"harness": h, "model": model, "effort": effort}


def kind(harness, agent):
    """Terminal kind: skips permission prompts only when the agent of the one-click buttons does."""
    loose = agent in _UNATTENDED
    return {"claude": "claude" if loose else "claude-ask", "agy": "agy-auto" if loose else "agy", "opencode": "opencode"}[harness]


def with_choice(cmd, pick):
    """cmd (the program and its instructions, as the server builds it for claude or agy) with the model and effort."""
    flags = [x for k in ("model", "effort") if pick[k] for x in ("--" + k, pick[k])]
    if not flags:
        return cmd
    if cmd[:2] == ["env", "CLAUDE_ROUTE=auto"]:  # automatic routing would replace the chosen model
        cmd = cmd[2:]
    return [cmd[0], *flags, *cmd[1:]]


def opencode_cmd(exe, prompt, pick):
    """`mini` takes a model (the full TUI does not) and stays open; the effort is the model's "#variant"."""
    model = pick["model"] + ("#" + pick["effort"] if pick["effort"] else "")
    return [exe, "mini", "--standalone", *(["-m", model] if model else []), "--prompt", prompt]
