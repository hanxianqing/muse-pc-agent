#!/usr/bin/env python3
"""Minimal client example: let your AI agent (or any script) drive the PC.

Usage:
    export MUSE_AGENT_URL=http://100.x.x.x:8765   # your PC's Tailscale IP
    export MUSE_AGENT_TOKEN=<contents of token.txt on the PC>
    python examples/client.py
"""
import base64
import json
import os
import urllib.request

BASE = os.environ.get("MUSE_AGENT_URL", "http://127.0.0.1:8765")
TOKEN = os.environ.get("MUSE_AGENT_TOKEN", "")


def call(method, path, payload=None):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("X-Token", TOKEN)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, data=data, timeout=60) as r:
        return r.read()


def get_json(path):
    return json.loads(call("GET", path))


def post_json(path, payload):
    return json.loads(call("POST", path, payload))


if __name__ == "__main__":
    print("health:", get_json("/health"))
    print("windows:", [w["title"] for w in get_json("/windows")][:5])

    # Screenshot (JPEG, half scale) -> shot.jpg
    open("shot.jpg", "wb").write(call("GET", "/screenshot?scale=0.5&format=jpeg&quality=70"))
    print("saved shot.jpg")

    # Element-level control: click a named button instead of guessing pixels
    # print(post_json("/click-element", {"window": "Notepad", "name": "File"}))

    # Type text (clipboard paste, CJK-safe, restores your clipboard)
    # print(post_json("/type", {"text": "hello from my agent"}))

    # Chat channel: read messages typed in the PC window, reply into it
    inbox = get_json("/inbox")
    for msg in inbox.get("messages", []):
        print("user said:", msg["text"])
        post_json("/chat/typing", {"on": True})
        post_json("/chat/reply", {"text": "收到，我来处理。"})
