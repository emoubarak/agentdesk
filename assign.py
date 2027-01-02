"""Assigning an issue to an agent: the "Auto" policy, or a harness, model and reasoning effort picked by hand.
Auto's tiers are the agent loop's coding chain (data.json ui.loop.fix_chain), so both read one list."""
import json, os, re, threading

import term

# claude[:model[:effort]], agy[:model[:effort]], opencode[:provider/model[#effort]] or a bare provider/model[#effort].
# Anything else (local:…, another loop's own prefix) names nothing a terminal here can start.
ENTRY = re.compile(r"(?:(claude|agy)(?::([\w.\-]*)(?::([\w\-]*))?)?|opencode(?::([\w.\-/:~#]+))?|([\w.\-]+/[\w.\-/:~#]+))\Z")
NAMES = {"claude": "Claude", "agy": "agy", "opencode": "opencode"}
# harness -> (kind that asks first, unattended kind)
KINDS = {"claude": ("claude-ask", "claude"), "agy": ("agy", "agy-auto"), "opencode": ("opencode", "opencode")}
REJECTED = ("changes_requested", "security_risk")  # reviewer verdicts of the agent loop
_LOCK = threading.Lock()


def parse(entry):
    """(harness, model, effort) of one chain entry, or None."""
    m = ENTRY.match(str(entry).strip())
    if not m:
        return None
    if m[1]:
        return m[1], m[2] or "", "" if m[3] in (None, "none") else m[3]
    model, _, effort = (m[4] or m[5] or "").partition("#")
    return "opencode", model, effort


def signals(repo, n, prs, loop):
    """Verifiable signs that work on issue n failed, as (reason, fingerprint): on a pull request fixing it, red CI,
    a rejecting review or a closing without merge; or the issue being in the agent loop's blocked/failed list."""
    out, reviews = [], loop.get("pr_reviews") or {}
    for p in prs:
        if p["repo"].lower() != repo.lower() or p.get("fixes") != n:
            continue
        if p.get("closed"):
            out.append(("pull request closed unmerged", "closed " + p["url"]))
            continue
        at = f"{p['url']} {p.get('updated')}"
        if p.get("ci") in ("failure", "error"):
            out.append(("CI failed", "ci " + at))
        if p.get("review") == "CHANGES_REQUESTED" or (reviews.get(p["url"]) or {}).get("verdict") in REJECTED:
            out.append(("review rejected", "review " + at))
    for b in loop.get("blocked") or []:
        if str(b.get("key", "")).lower() == f"{repo}#{n}".lower():
            out.append(("blocked", f"blocked {b.get('status')} {b.get('reason')}"))
    return out


def _path():
    return os.path.join(term.STATE, "assign.json")


def _records():
    try:
        with open(_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _record(key, rec):
    with _LOCK:
        d = _records()
        d.pop(key, None)
        if rec:
            d[key] = rec
        os.makedirs(term.STATE, exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(_path() + ".tmp", _path())


def plan(choice, key, chain, default_kind, facts):
    """What to start for `choice` ("auto" or a chain entry). chain: the tier list; default_kind: DASH_AGENT;
    facts(): (signals, sources that could not be read), asked only when there is a tier to move to.
    Returns harness, model, effort, kind, why, and done(), to call once the terminal is open."""
    unattended = term.BYPASS and default_kind in ("claude", "agy-auto")
    why, done = "", lambda: None
    if choice != "auto":
        got = parse(choice)
        if not got:
            raise ValueError("unknown harness, model or effort")
    else:
        tiers = [t for t in map(parse, chain.split(",")) if t]
        if not tiers:  # no list: the DASH_AGENT agent, Claude if that one cannot take an issue
            h = next((h for h, kinds in KINDS.items() if default_kind in (*kinds, h + "-auto")), "claude")
            kind = default_kind if default_kind in KINDS[h] else KINDS[h][0]
            return {"harness": h, "model": "", "effort": "", "kind": kind, "why": why, "done": done}
        level = 0
        if len(tiers) > 1:
            found, unread = facts()
            rec = _records().get(key) or {}
            seen = set(rec.get("seen") or [])
            now = {f for _, f in found}
            level = rec.get("level", 0)
            if now - seen:  # one tier down the list for each new failure, never for the same one twice
                level += 1
                done = lambda: _record(key, {"level": min(level, len(tiers) - 1), "seen": sorted(seen | now)})
            elif not now and not unread:
                level, done = 0, lambda: _record(key, None)
            level = min(level, len(tiers) - 1)
            if level:
                why = f"tier {level + 1} of {len(tiers)}" + (": " + ", ".join(sorted({r for r, _ in found})) if found else "")
            if unread:
                why = "; ".join(filter(None, [why, "not read: " + ", ".join(unread)]))
        got = tiers[level]
    h, model, effort = got
    return {"harness": h, "model": model, "effort": effort, "kind": KINDS[h][unattended], "why": why, "done": done}


def label(p):
    """What was started, as in "Claude opus max": shown in the terminal tab and on the issue."""
    words = [NAMES[p["harness"]], p["model"].split("/")[-1], p["effort"]]
    return " ".join(w for w in words if w)
