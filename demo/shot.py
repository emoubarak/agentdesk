#!/usr/bin/env python3
"""Regenerate docs/demo.png against demo/run.py (synthetic data, deterministic 1440x900 dark screenshot).

    python3 demo/shot.py
"""
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "demo.png"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_browser():
    for name in ("google-chrome", "chromium", "chromium-browser", "brave-browser", "brave"):
        p = shutil.which(name)
        if p:
            return p
    sys.exit("shot.py: no Chromium/Chrome/Brave binary found in PATH")


def main():
    port = free_port()
    browser = find_browser()
    srv = subprocess.Popen(
        [sys.executable, str(ROOT / "demo" / "run.py"), str(port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        url = f"http://127.0.0.1:{port}/"
        for _ in range(50):
            try:
                urllib.request.urlopen(url, timeout=1).read(64)
                break
            except Exception:
                time.sleep(0.15)
        else:
            sys.exit("shot.py: demo server did not start in time")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [browser, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
             "--hide-scrollbars", "--window-size=1440,900", "--force-dark-mode",
             f"--screenshot={OUT}", url],
            check=True, timeout=25, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if not OUT.is_file() or OUT.stat().st_size < 5000:
            sys.exit(f"shot.py: screenshot missing or too small: {OUT}")
        print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    main()
