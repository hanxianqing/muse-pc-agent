#!/usr/bin/env python3
"""Open the Muse Agent chat UI (Edge/Chrome app mode).
Desktop + Start Menu shortcut target. Starts the agent first if needed.
"""
import json
import os
import socket
import subprocess
import time

BASE = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("MUSE_AGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MUSE_AGENT_PORT", "8765"))
URL = f"http://{HOST}:{PORT}/ui"
CREATE_NO_WINDOW = 0x08000000

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def running():
    try:
        with socket.create_connection((HOST, PORT), timeout=1.5):
            return True
    except OSError:
        return False


def main():
    if not running():
        subprocess.Popen(["schtasks", "/run", "/tn", "MuseAgent"],
                         creationflags=CREATE_NO_WINDOW)
        for _ in range(30):
            if running():
                break
            time.sleep(0.5)
    w, h = 1360, 840  # wide enough for split-screen preview
    try:
        with open(os.path.join(BASE, "ui-size.json"), encoding="utf-8") as f:
            d = json.load(f)
        w = max(900, min(int(d["w"]), 2400))
        h = max(600, min(int(d["h"]), 1400))
    except Exception:
        pass
    for exe in BROWSERS:
        if os.path.exists(exe):
            subprocess.Popen([exe, f"--app={URL}", f"--window-size={w},{h}"],
                             cwd=BASE)
            return
    os.startfile(URL)  # fallback: default browser


if __name__ == "__main__":
    main()
