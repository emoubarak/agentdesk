#!/usr/bin/env python3
"""Monitor of a terminal running on the remote machine. Started over ssh before the terminal's program; every second it
writes STATE/<id>.proc.json (foreground agent, pid) and, for agy, the conversation it holds open. Exits with the
parent shell."""
import json
import os
import re
import signal
import time

AGENTS = ("claude", "opencode", "agy", "pi")
TID = os.environ.get("DASH_TERM", "")
FOLDER = os.environ.get("DASH_TERM_STATE", "")
PROC = "/proc"
LOCK = re.compile(r"/presence/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.lock$")


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return b""


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
    except (OSError, IndexError):
        return False


def put(name, data):
    try:
        os.makedirs(FOLDER, exist_ok=True)
        tmp = os.path.join(FOLDER, f"{name}.{os.getpid()}.tmp")
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, os.path.join(FOLDER, name))
        return True
    except OSError:
        return False


def scan():
    """(agent, pid, foreground) of this terminal's program, and the agy conversation held open if any."""
    me = str(os.getpid())
    found, session = [], None
    tag = f"DASH_TERM={TID}".encode()
    try:
        names = os.listdir(PROC)
    except OSError:
        return None, None
    for n in names:
        if not n.isdigit() or n == me:
            continue
        try:
            with open(f"/proc/{n}/comm") as f:
                comm = f.read().strip()
        except OSError:
            continue
        if comm not in AGENTS:
            continue
        env = read_bytes(f"/proc/{n}/environ").split(b"\0")
        if tag not in env:
            continue
        try:
            with open(f"/proc/{n}/stat") as f:
                rest = f.read().rsplit(")", 1)[1].split()
            state, pgrp, tpgid = rest[0], int(rest[2]), int(rest[5])
        except (OSError, IndexError, ValueError):
            continue
        if state in ("Z", "X"):
            continue
        fg = pgrp == tpgid and state not in ("T", "t")
        found.append((not fg, int(n), comm, fg))
        if comm == "agy":
            try:
                fds = os.listdir(f"/proc/{n}/fd")
            except OSError:
                fds = []
            for fd in fds:
                try:
                    target = os.readlink(f"/proc/{n}/fd/{fd}")
                except OSError:
                    continue
                m = LOCK.search(target)
                if m:
                    session = m.group(1)
                    break
    if not found:
        return None, session
    found.sort()
    _, pid, comm, fg = found[0]
    return {"agent": comm, "pid": pid, "fg": fg}, session


def main():
    if not re.fullmatch(r"t[0-9a-f]{8}", TID) or not FOLDER:
        return
    parent = os.getppid()
    for s in (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGHUP):
        try:
            signal.signal(s, signal.SIG_IGN)
        except (OSError, ValueError):
            pass
    last, last_write, last_session = None, 0.0, None
    try:
        while os.getppid() == parent and alive(parent):
            info, session = scan()
            if session and session != last_session:
                if put(f"{TID}.agy.json", {"session": session, "t": time.time()}):
                    last_session = session
            agent, pid, fg = (info or {}).get("agent", ""), (info or {}).get("pid", 0), (info or {}).get("fg", False)
            sig = (agent, pid, fg)
            now = time.time()
            if sig != last or now - last_write > 3:
                if put(f"{TID}.proc.json", {"agent": agent, "pid": pid, "fg": fg, "t": now}):
                    last, last_write = sig, now
            time.sleep(1)
    finally:
        try:
            os.unlink(os.path.join(FOLDER, f"{TID}.proc.json"))
        except OSError:
            pass


if __name__ == "__main__":
    main()
