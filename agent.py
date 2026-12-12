#!/usr/bin/env python3
"""Muse PC Agent - thin desktop driver for Muse (brain lives in main session).
Binds ONLY to the Tailscale IP. Token auth on every endpoint.
v2.0: element-level control via UI Automation (pywinauto) so Muse clicks
named controls instead of guessing screenshot coordinates; crop/JPEG
screenshots; clipboard read/write + preservation; file upload/download.
v3.0: Muse-style chat UI served at /ui (Edge app mode via open_ui.py),
two-way message channel with main session, humanized activity feed.
v5.0: frosted-glass UI (Kamo-style appearance settings: theme/accent/
density/zoom/blur/reduce-motion/perf-mode, persisted ui-settings.json)
+ AI dock (ai-accounts.json): one-click entry points to your other AI apps/accounts — brings the
window front or launches the app; entry merging only, no account cloning.
GET /ai/accounts (local-or-token), POST /ui/action {action:"open-ai",id}.
v4.0: split-screen live desktop preview (/preview.jpg, cached frames,
cursor + last-action overlay data), typing indicator (/chat/typing),
image messages (/chat/reply image_base64, /chat/image/<id>), read ticks,
quick actions (screenshot-to-chat, bring app front), window-size memory.
Endpoints:
  GET  /health                 -> {ok, screen:{w,h}, version}
  GET  /screenshot?scale=0.5&crop=x,y,w,h&format=jpeg&quality=70
                               -> image (headers X-Width/X-Height = actual px,
                                  X-Crop = crop rect in actual px if given)
  GET  /windows                -> [{title, pid}]
  GET  /ui-tree?window=<title substr>&depth=3&max=400
                               -> {window, tree:{name,control_type,rect,enabled,children}}
  POST /click-element {window, name, control_type?}
                               -> {ok, x, y, method} or {error, candidates}
  POST /set-text {window, name, text} -> {ok, method}
  GET  /clipboard              -> {text}
  POST /clipboard {text}       -> {ok}
  POST /upload {path, data_base64}    -> {ok, bytes}
  GET  /download?path=<abs>    -> {path, bytes, data_base64} (<=20MB)
  POST /click  {x,y,button,clicks}
  POST /move   {x,y}
  POST /type   {text}          -> clipboard paste, restores old clipboard
  POST /key    {keys}          -> "enter" | "ctrl+c" | "alt+tab"
  POST /scroll {x,y,amount}
  POST /shell  {cmd, timeout}  -> {stdout, stderr, code}
"""
import base64, ctypes, io, json, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import mss
import pyautogui
import pyperclip
from PIL import Image

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.05

BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, "token.txt"), encoding="utf-8") as f:
    TOKEN = f.read().strip()
HOST = os.environ.get("MUSE_AGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MUSE_AGENT_PORT", "8765"))
VERSION = "5.0.0"
MAX_DOWNLOAD = 20 * 1024 * 1024
STOP_REQUESTED = threading.Event()


def log(msg):
    try:
        with open(os.path.join(BASE, "agent.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass


# ---------- chat + activity store (v3) ----------
# Persisted to chat.json / activity.json in BASE so restarts keep history.
# UI endpoints (/ui, /chat/send, /chat/messages, /ui/action) are allowed
# without token ONLY from this PC itself (source IP == HOST); main-session
# endpoints (/inbox, /chat/reply) always require the token.
_store_lock = threading.Lock()
CHAT_FILE = os.path.join(BASE, "chat.json")
ACT_FILE = os.path.join(BASE, "activity.json")


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


IMG_DIR = os.path.join(BASE, "chat-images")
_typing_until = [0.0]
_cursor = {"x": 0, "y": 0, "ts": 0.0}
_preview_cache = {"ts": 0.0, "data": None, "ms": 0}
_preview_lock = threading.Lock()


def _real_cursor():
    try:
        class _PT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = _PT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return pt.x, pt.y
    except Exception:
        pass
    return _cursor["x"], _cursor["y"]


def _note_cursor(x, y):
    _cursor.update({"x": int(x), "y": int(y), "ts": time.time()})


_chat = _load_json(CHAT_FILE, [])
_activity = _load_json(ACT_FILE, [])
if not _chat:
    _chat = [{"id": 1, "ts": time.time(), "role": "muse", "read": True,
              "text": "你好，我是 Muse。这是你电脑上的执行端：你在这里给我发消息，"
                      "我在云端收到后处理；我在这台电脑上做的事会记在「动态」里。"}]
    _save_json(CHAT_FILE, _chat)


def add_message(role, text, image=None):
    with _store_lock:
        msg = {"id": (_chat[-1]["id"] + 1) if _chat else 1,
               "ts": time.time(), "role": role, "text": text,
               "read": role != "user"}
        if image:
            msg["image"] = image
        _chat.append(msg)
        del _chat[:-500]
        _save_json(CHAT_FILE, _chat)
        return msg


def add_activity(text):
    with _store_lock:
        if _activity and _activity[-1]["text"] == text \
                and time.time() - _activity[-1]["ts"] < 15:
            _activity[-1]["ts"] = time.time()  # dedupe bursts (screenshots)
        else:
            _activity.append({"ts": time.time(), "text": text})
            del _activity[:-200]
        try:
            _save_json(ACT_FILE, _activity)
        except Exception:
            pass


def preview_frame():
    """Cached desktop JPEG for the UI split-screen (max ~1.25 fps capture).
    Returns (data, capture_ms, frame_ts). Never logs activity."""
    now = time.time()
    with _preview_lock:
        if _preview_cache["data"] and now - _preview_cache["ts"] < 0.8:
            return _preview_cache["data"], _preview_cache["ms"], _preview_cache["ts"]
        t0 = time.time()
        data, _w, _h, _c = screenshot(0.5, None, "jpeg", 62)
        ms = int((time.time() - t0) * 1000)
        _preview_cache.update({"ts": now, "data": data, "ms": ms})
        return data, ms, now


def save_chat_image(data_b64):
    os.makedirs(IMG_DIR, exist_ok=True)
    raw = base64.b64decode(data_b64)
    name = "img-%d.jpg" % int(time.time() * 1000)
    with open(os.path.join(IMG_DIR, name), "wb") as f:
        f.write(raw)
    return "/chat/image/" + name


def screenshot_to_chat():
    data, _w, _h, _c = screenshot(0.6, None, "jpeg", 72)
    os.makedirs(IMG_DIR, exist_ok=True)
    name = "shot-%d.jpg" % int(time.time() * 1000)
    with open(os.path.join(IMG_DIR, name), "wb") as f:
        f.write(data)
    add_activity("截了一张桌面图发到聊天里")
    return add_message("muse", "当前桌面截图", image="/chat/image/" + name)


def bring_front(title_substr):
    """Bring first visible window whose title contains substr to front."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    for win in list_windows():
        if title_substr.lower() in win["title"].lower():
            hwnd = win["hwnd"]
            fg = user32.GetForegroundWindow()
            pid = ctypes.c_ulong()
            t_fg = user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            t_me = kernel32.GetCurrentThreadId()
            user32.AttachThreadInput(t_me, t_fg, True)
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.AttachThreadInput(t_me, t_fg, False)
            return win["title"]
    return None

# ---------- AI dock (v5): entry points to other AIs, not account cloning ----------
AI_FILE = os.path.join(BASE, "ai-accounts.json")
DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop")
DEFAULT_AI = [
    # Edit ai-accounts.json (auto-created on first run) to match your setup.
    # kind: "chat" = this agent's chat, "window" = bring a window front /
    # launch an app, "diehao" = account hosted inside the 叠号 app.
    {"id": "muse-main", "label": "指挥官 Muse", "sub": "当前聊天 · 我",
     "letter": "M", "color": "#2f7cf6", "kind": "chat"},
    {"id": "group-chat", "label": "群聊", "sub": "多 AI 群聊窗口",
     "letter": "群", "color": "#ec4899", "kind": "window", "match": "群聊",
     "hint": "群聊应用已打开，在里面点开群聊窗口"},
    {"id": "claude-2", "label": "Muse · 账号二", "sub": "另一个 Muse 账号",
     "letter": "M", "color": "#7c5cff", "kind": "diehao", "match": "Muse"},
    {"id": "assistant-2", "label": "其他 AI 助手", "sub": "示例入口，改成你的",
     "letter": "A", "color": "#22c55e", "kind": "window", "match": "Assistant",
     "launch": r"C:\Path\To\YourApp.exe"},
]
_proc_cache = {"ts": 0.0, "names": set()}


def _process_names():
    if time.time() - _proc_cache["ts"] < 5:
        return _proc_cache["names"]
    names = set()
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"],
                             capture_output=True, timeout=10,
                             creationflags=0x08000000).stdout
        for line in out.decode("utf-8", "ignore").splitlines():
            parts = line.split('","')
            if parts:
                names.add(parts[0].strip('"').lower())
    except Exception:
        pass
    _proc_cache.update(ts=time.time(), names=names)
    return names


def ai_accounts():
    cfg = _load_json(AI_FILE, None)
    if not cfg:
        cfg = DEFAULT_AI
        _save_json(AI_FILE, cfg)
    wins = [w["title"] for w in list_windows()]
    procs = _process_names()
    out = []
    for a in cfg:
        running = a.get("kind") == "chat"
        m = (a.get("match") or "").lower()
        if m and any(m in t.lower() for t in wins):
            running = True
        pr = (a.get("process") or "").lower()
        if pr and any(pr in n for n in procs):
            running = True
        if a.get("kind") == "diehao" and any("multi-agent" in n for n in procs):
            running = True
        out.append({**a, "running": running})
    return out


def open_ai(aid):
    cfg = _load_json(AI_FILE, DEFAULT_AI)
    a = next((x for x in cfg if x.get("id") == aid), None)
    if not a:
        return {"ok": False, "error": "未知入口"}
    if a.get("kind") == "chat":
        return {"ok": True, "chat": True}
    # 1) exact window already open -> bring front
    if a.get("match"):
        title = bring_front(a["match"])
        if title and a.get("kind") == "window":
            add_activity("把「%s」窗口切到了前面" % title)
            return {"ok": True, "window": title}
    # 2) diehao-hosted account -> bring diehao front, user picks account inside
    if a.get("kind") == "diehao":
        title = bring_front("叠号") or bring_front(a.get("match", ""))
        if title:
            add_activity("打开了叠号（找「%s」）" % a["label"])
            return {"ok": True, "window": title,
                    "hint": "叠号已切到前面，在里面点「%s」" % a["label"]}
    # 3) launch the app / shortcut
    import glob as _glob
    target = a.get("launch")
    if not target and a.get("launch_glob"):
        hits = sorted(_glob.glob(a["launch_glob"]))
        target = hits[-1] if hits else None
    if target and os.path.exists(target):
        try:
            os.startfile(target)
            add_activity("启动了「%s」" % a["label"])
            return {"ok": True, "launched": a["label"],
                    "hint": a.get("hint") or ("正在打开 %s…" % a["label"])}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    return {"ok": False, "error": "没找到「%s」的窗口或程序" % a["label"]}


def screen_size():
    with mss.mss() as s:
        m = s.monitors[1]
        return m["width"], m["height"]


def screenshot(scale=1.0, crop=None, fmt="png", quality=70):
    with mss.mss() as s:
        shot = s.grab(s.monitors[1])
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    w, h = img.size
    if crop:
        x, y, cw, ch = crop
        x = max(0, min(x, w - 1)); y = max(0, min(y, h - 1))
        cw = max(1, min(cw, w - x)); ch = max(1, min(ch, h - y))
        img = img.crop((x, y, x + cw, y + ch))
        crop = (x, y, cw, ch)
    if scale and scale != 1.0:
        img = img.resize((max(1, int(img.width * scale)),
                          max(1, int(img.height * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    if fmt == "jpeg":
        img.save(buf, format="JPEG", quality=int(quality))
    else:
        img.save(buf, format="PNG")
    return buf.getvalue(), w, h, crop


def list_windows():
    user32 = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                out.append({"title": buf.value, "pid": pid.value, "hwnd": hwnd})
        return True

    user32.EnumWindows(cb, 0)
    return out


# ---------- UI Automation (pywinauto) ----------
# UIA must run on one STA thread; HTTP handler threads enumerating windows
# returned empty lists after the first call (2026-12-12). Serialize all UIA
# work through a single-thread executor with COM initialized once.
import concurrent.futures
_uia_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="uia")
_uia_ready = threading.Event()


def _uia_init():
    import comtypes
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
    except Exception:
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
    _uia_ready.set()


_uia_executor.submit(_uia_init)


def _uia_call(fn, *args, **kwargs):
    return _uia_executor.submit(fn, *args, **kwargs).result(timeout=30)


def _uia_desktop():
    from pywinauto import Desktop
    return Desktop(backend="uia")


def _find_window(title_substr):
    """Return pywinauto wrapper for top-level window whose title contains
    title_substr (case-insensitive); empty substr = foreground window."""
    desk = _uia_desktop()
    if not title_substr:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        for w in desk.windows():
            if w.handle == hwnd:
                return w
        return None
    sub = title_substr.lower()
    cands = [w for w in desk.windows() if sub in (w.window_text() or "").lower()]
    if not cands:
        return None
    # prefer exact-ish shortest title
    cands.sort(key=lambda w: len(w.window_text() or ""))
    return cands[0]


def _elem_node(el, depth, budget):
    info = el.element_info
    r = info.rectangle
    node = {
        "name": info.name or "",
        "control_type": info.control_type or "",
        "rect": [r.left, r.top, r.right - r.left, r.bottom - r.top],
        "enabled": bool(info.enabled),
    }
    if depth > 0 and budget[0] > 0:
        kids = []
        try:
            children = el.children()
        except Exception:
            children = []
        for c in children:
            if budget[0] <= 0:
                break
            budget[0] -= 1
            try:
                kids.append(_elem_node(c, depth - 1, budget))
            except Exception:
                continue
        if kids:
            node["children"] = kids
    return node


def ui_tree(title_substr, depth=3, max_nodes=400):
    return _uia_call(_ui_tree_impl, title_substr, depth, max_nodes)


def _ui_tree_impl(title_substr, depth=3, max_nodes=400):
    win = _find_window(title_substr)
    if win is None:
        return None
    budget = [max_nodes]
    return {"window": win.window_text(), "tree": _elem_node(win, depth, budget)}


def _search_elements(win, name, control_type=None):
    """All descendants (incl. window) whose name contains `name`."""
    sub = name.lower()
    exact, partial = [], []
    try:
        elems = [win] + win.descendants()
    except Exception:
        elems = [win]
    for el in elems:
        try:
            n = (el.element_info.name or "")
            ct = el.element_info.control_type or ""
        except Exception:
            continue
        if control_type and ct.lower() != control_type.lower():
            continue
        if n.lower() == sub:
            exact.append(el)
        elif sub in n.lower():
            partial.append(el)
    return exact + partial


def _candidate_list(els, limit=20):
    out = []
    for el in els[:limit]:
        try:
            r = el.element_info.rectangle
            out.append({"name": el.element_info.name or "",
                        "control_type": el.element_info.control_type or "",
                        "rect": [r.left, r.top, r.right - r.left, r.bottom - r.top]})
        except Exception:
            continue
    return out


def click_element(title_substr, name, control_type=None):
    return _uia_call(_click_element_impl, title_substr, name, control_type)


def _click_element_impl(title_substr, name, control_type=None):
    win = _find_window(title_substr)
    if win is None:
        return {"error": "window not found", "candidates": []}
    matches = _search_elements(win, name, control_type)
    # only clickable-sized, enabled, on-screen matches first
    def usable(el):
        try:
            r = el.element_info.rectangle
            return el.element_info.enabled and r.width() > 0 and r.height() > 0
        except Exception:
            return False
    good = [e for e in matches if usable(e)]
    if not good:
        return {"error": "element not found", "candidates": _candidate_list(matches)}
    el = good[0]
    r = el.element_info.rectangle
    cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    method = None
    try:
        el.iface_invoke.Invoke()
        method = "invoke"
    except Exception:
        pass
    if method is None:
        try:
            el.click_input()
            method = "click_input"
        except Exception:
            pyautogui.click(x=cx, y=cy)
            method = "coords"
    return {"ok": True, "x": cx, "y": cy, "method": method,
            "name": el.element_info.name or "",
            "control_type": el.element_info.control_type or ""}


def set_text(title_substr, name, text, control_type=None):
    return _uia_call(_set_text_impl, title_substr, name, text, control_type)


def _set_text_impl(title_substr, name, text, control_type=None):
    win = _find_window(title_substr)
    if win is None:
        return {"error": "window not found", "candidates": []}
    matches = _search_elements(win, name, control_type)
    if not matches:
        # maybe the edit control has empty name; try first Edit/Document
        for ct in ("Edit", "Document"):
            matches = _search_elements(win, "", ct) if name == "" else []
            if matches:
                break
    if not matches:
        return {"error": "element not found", "candidates": _candidate_list(matches)}
    el = matches[0]
    try:
        el.iface_value.SetValue(text)
        return {"ok": True, "method": "value-pattern",
                "name": el.element_info.name or ""}
    except Exception:
        pass
    # fallback: focus + select-all + paste (clipboard preserved)
    try:
        el.set_focus()
    except Exception:
        r = el.element_info.rectangle
        pyautogui.click(x=(r.left + r.right) // 2, y=(r.top + r.bottom) // 2)
    time.sleep(0.15)
    pyautogui.hotkey("ctrl", "a")
    paste_text(text)
    return {"ok": True, "method": "paste", "name": el.element_info.name or ""}


def paste_text(text):
    old = None
    try:
        old = pyperclip.paste()
    except Exception:
        pass
    pyperclip.copy(text)
    time.sleep(0.05)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.1)
    if old is not None:
        try:
            pyperclip.copy(old)
        except Exception:
            pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log("%s %s" % (self.address_string(), fmt % args))

    def _is_local(self):
        return self.client_address[0] in (HOST, "127.0.0.1", "::1")

    def _auth_ok(self):
        t = self.headers.get("X-Token") or ""
        if not t:
            a = self.headers.get("Authorization", "")
            t = a[7:] if a.startswith("Bearer ") else ""
        return t == TOKEN

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        # Chat UI: local PC (or token) only, no token needed on the PC itself
        if u.path in ("/ui", "/ui/icon.png", "/chat/messages", "/preview.jpg",
                      "/ai/accounts", "/ui/settings") \
                or u.path.startswith("/chat/image/"):
            if not (self._is_local() or self._auth_ok()):
                return self._send_json({"error": "unauthorized"}, 401)
            try:
                if u.path == "/ui":
                    with open(os.path.join(BASE, "ui.html"), "rb") as f:
                        return self._send_bytes(f.read(), "text/html; charset=utf-8")
                if u.path == "/ai/accounts":
                    return self._send_json({"ok": True, "accounts": ai_accounts()})
                if u.path == "/ui/settings":
                    return self._send_json({"ok": True, "settings":
                        _load_json(os.path.join(BASE, "ui-settings.json"), {})})
                if u.path == "/ui/icon.png":
                    with open(os.path.join(BASE, "icon.png"), "rb") as f:
                        return self._send_bytes(f.read(), "image/png")
                if u.path == "/preview.jpg":
                    data, ms, fts = preview_frame()
                    cx, cy = _real_cursor()
                    w, h = screen_size()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Capture-Ms", str(ms))
                    self.send_header("X-Frame-Ts", "%.3f" % fts)
                    self.send_header("X-Cursor-X", str(cx))
                    self.send_header("X-Cursor-Y", str(cy))
                    self.send_header("X-Width", str(w))
                    self.send_header("X-Height", str(h))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if u.path.startswith("/chat/image/"):
                    name = os.path.basename(u.path)
                    path = os.path.join(IMG_DIR, name)
                    if not os.path.isfile(path):
                        return self._send_json({"error": "not found"}, 404)
                    with open(path, "rb") as f:
                        return self._send_bytes(f.read(), "image/jpeg")
                since = int(q.get("since", ["0"])[0])
                with _store_lock:
                    msgs = [m for m in _chat if m["id"] > since]
                    act = list(_activity[-60:])
                    read_upto = max([m["id"] for m in _chat
                                     if m["role"] == "user" and m["read"]] + [0])
                cx, cy = _real_cursor()
                w, h = screen_size()
                return self._send_json({
                    "ok": True, "version": VERSION, "addr": f"{HOST}:{PORT}",
                    "messages": msgs, "activity": act,
                    "typing": time.time() < _typing_until[0],
                    "read_upto": read_upto,
                    "cursor": {"x": cx, "y": cy},
                    "screen": {"w": w, "h": h},
                    "latest": act[-1] if act else None})
            except Exception as e:
                return self._send_json({"error": str(e)}, 500)
        if not self._auth_ok():
            return self._send_json({"error": "unauthorized"}, 401)
        if u.path == "/inbox":
            with _store_lock:
                unread = [m for m in _chat if m["role"] == "user" and not m["read"]]
                if q.get("peek", ["0"])[0] != "1":
                    for m in unread:
                        m["read"] = True
                    _save_json(CHAT_FILE, _chat)
            return self._send_json({"ok": True, "messages": unread})
        if u.path == "/activity":
            with _store_lock:
                return self._send_json({"ok": True, "activity": list(_activity[-60:])})
        try:
            if u.path == "/health":
                w, h = screen_size()
                self._send_json({"ok": True, "version": VERSION, "screen": {"w": w, "h": h}})
            elif u.path == "/screenshot":
                scale = float(q.get("scale", ["1"])[0])
                fmt = q.get("format", ["png"])[0].lower()
                quality = int(q.get("quality", ["70"])[0])
                crop = None
                if "crop" in q:
                    crop = tuple(int(v) for v in q["crop"][0].split(","))
                data, w, h, crop = screenshot(scale, crop, fmt, quality)
                add_activity("截图查看了桌面")
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg" if fmt == "jpeg" else "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Width", str(w))
                self.send_header("X-Height", str(h))
                if crop:
                    self.send_header("X-Crop", ",".join(str(v) for v in crop))
                self.end_headers()
                self.wfile.write(data)
            elif u.path == "/windows":
                add_activity("查看了打开的窗口列表")
                self._send_json({"windows": [{k: v for k, v in x.items() if k != "hwnd"}
                                            for x in list_windows()]})
            elif u.path == "/ui-tree":
                add_activity("读取了「%s」窗口的界面元素" % (q.get("window", ["当前"])[0] or "当前"))
                res = ui_tree(q.get("window", [""])[0],
                              int(q.get("depth", ["3"])[0]),
                              int(q.get("max", ["400"])[0]))
                if res is None:
                    self._send_json({"error": "window not found"}, 404)
                else:
                    self._send_json(res)
            elif u.path == "/clipboard":
                add_activity("读取了剪贴板")
                self._send_json({"text": pyperclip.paste()})
            elif u.path == "/download":
                path = q.get("path", [""])[0]
                size = os.path.getsize(path)
                if size > MAX_DOWNLOAD:
                    return self._send_json({"error": "file too large", "bytes": size}, 413)
                with open(path, "rb") as f:
                    data = f.read()
                add_activity("从电脑取走了文件 %s" % os.path.basename(path))
                self._send_json({"path": path, "bytes": len(data),
                                 "data_base64": base64.b64encode(data).decode()})
            else:
                self._send_json({"error": "not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def do_POST(self):
        u = urlparse(self.path)
        # UI-originated posts: local PC (or token) only
        if u.path in ("/chat/send", "/ui/action"):
            if not (self._is_local() or self._auth_ok()):
                return self._send_json({"error": "unauthorized"}, 401)
            try:
                d = self._read_json()
                if u.path == "/chat/send":
                    text = str(d.get("text", "")).strip()
                    if not text:
                        return self._send_json({"error": "empty"}, 400)
                    return self._send_json({"ok": True, "message": add_message("user", text)})
                action = d.get("action")
                if action == "screenshot-to-chat":
                    return self._send_json({"ok": True, "message": screenshot_to_chat()})
                elif action == "open-diehao":
                    title = bring_front("叠号")
                    if title:
                        add_activity("把「%s」窗口切到了前面" % title)
                        return self._send_json({"ok": True, "window": title})
                    return self._send_json({"ok": False,
                                            "error": "没找到叠号窗口，它可能没打开"})
                elif action == "open-ai":
                    return self._send_json(open_ai(str(d.get("id", ""))))
                elif action == "save-settings":
                    _save_json(os.path.join(BASE, "ui-settings.json"),
                               d.get("settings") or {})
                    return self._send_json({"ok": True})
                elif action == "save-size":
                    _save_json(os.path.join(BASE, "ui-size.json"),
                               {"w": int(d.get("w", 1280)), "h": int(d.get("h", 820))})
                    return self._send_json({"ok": True})
                elif action == "open-log":
                    _open_log()
                elif action == "open-status":
                    _open_status_window()
                elif action == "stop":
                    self._send_json({"ok": True})
                    threading.Timer(0.4, _stop).start()
                    return
                else:
                    return self._send_json({"error": "unknown action"}, 400)
                return self._send_json({"ok": True})
            except Exception as e:
                return self._send_json({"error": str(e)}, 500)
        if not self._auth_ok():
            return self._send_json({"error": "unauthorized"}, 401)
        try:
            d = self._read_json()
            if u.path == "/chat/typing":
                _typing_until[0] = time.time() + 15 if d.get("on", True) else 0.0
                return self._send_json({"ok": True})
            if u.path == "/chat/reply":
                text = str(d.get("text", "")).strip()
                image = save_chat_image(d["image_base64"]) if d.get("image_base64") else None
                if not text and not image:
                    return self._send_json({"error": "empty"}, 400)
                _typing_until[0] = 0.0
                return self._send_json({"ok": True,
                                        "message": add_message("muse", text, image)})
            if u.path == "/click":
                pyautogui.click(x=d["x"], y=d["y"], button=d.get("button", "left"),
                                clicks=int(d.get("clicks", 1)), interval=0.12)
                _note_cursor(d["x"], d["y"])
                add_activity("点击了屏幕 (%s, %s)" % (d["x"], d["y"]))
                self._send_json({"ok": True})
            elif u.path == "/click-element":
                res = click_element(d.get("window", ""), d["name"], d.get("control_type"))
                if res.get("ok"):
                    _note_cursor(res.get("x", 0), res.get("y", 0))
                    add_activity("点击了「%s」" % d["name"])
                self._send_json(res, 200 if res.get("ok") else 404)
            elif u.path == "/set-text":
                res = set_text(d.get("window", ""), d.get("name", ""), d["text"],
                               d.get("control_type"))
                if res.get("ok"):
                    add_activity("在「%s」里填写了文字" % (d.get("name") or "输入框"))
                self._send_json(res, 200 if res.get("ok") else 404)
            elif u.path == "/clipboard":
                pyperclip.copy(d.get("text", ""))
                add_activity("写入了剪贴板")
                self._send_json({"ok": True})
            elif u.path == "/upload":
                data = base64.b64decode(d["data_base64"])
                path = d["path"]
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(data)
                add_activity("往电脑传了文件 %s" % os.path.basename(path))
                self._send_json({"ok": True, "bytes": len(data), "path": path})
            elif u.path == "/move":
                pyautogui.moveTo(d["x"], d["y"], duration=float(d.get("duration", 0.15)))
                _note_cursor(d["x"], d["y"])
                self._send_json({"ok": True})
            elif u.path == "/type":
                paste_text(d["text"])
                add_activity("输入了文字：%s" % str(d["text"])[:40])
                self._send_json({"ok": True})
            elif u.path == "/key":
                keys = [k.strip().lower() for k in str(d["keys"]).split("+")]
                if len(keys) == 1:
                    pyautogui.press(keys[0])
                else:
                    pyautogui.hotkey(*keys)
                add_activity("按了快捷键 %s" % d["keys"])
                self._send_json({"ok": True})
            elif u.path == "/scroll":
                if "x" in d and "y" in d:
                    pyautogui.moveTo(d["x"], d["y"])
                pyautogui.scroll(int(d.get("amount", -5)))
                add_activity("滚动了页面")
                self._send_json({"ok": True})
            elif u.path == "/shell":
                import tempfile
                with tempfile.TemporaryFile() as fo, tempfile.TemporaryFile() as fe:
                    p = subprocess.Popen(d["cmd"], shell=True, stdout=fo, stderr=fe,
                                         stdin=subprocess.DEVNULL)
                    try:
                        code = p.wait(timeout=int(d.get("timeout", 60)))
                    except subprocess.TimeoutExpired:
                        p.kill()
                        code = -1
                    fo.seek(0); fe.seek(0)
                    out = fo.read().decode("utf-8", "replace")
                    err = fe.read().decode("utf-8", "replace")
                add_activity("运行了命令：%s" % str(d["cmd"])[:60])
                self._send_json({"code": code, "stdout": out, "stderr": err})
            else:
                self._send_json({"error": "not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)


def _open_chat_ui(icon=None, item=None):
    subprocess.Popen([sys.executable, os.path.join(BASE, "open_ui.py")], cwd=BASE)


def _open_status_window(icon=None, item=None):
    subprocess.Popen([sys.executable, os.path.join(BASE, "status_window.py")], cwd=BASE)


def _open_log(icon=None, item=None):
    try:
        os.startfile(os.path.join(BASE, "agent.log"))
    except Exception:
        pass


def _restart(icon=None, item=None):
    STOP_REQUESTED.set()
    cmd = 'timeout /t 2 /nobreak >nul & start "" "%s" "%s"' % (
        sys.executable, os.path.join(BASE, "agent.py"))
    subprocess.Popen(cmd, shell=True, cwd=BASE,
                     creationflags=subprocess.CREATE_NO_WINDOW)
    if icon is not None:
        icon.stop()
    os._exit(0)


def _stop(icon=None, item=None):
    STOP_REQUESTED.set()
    if icon is not None:
        icon.stop()
    os._exit(0)


def run_tray():
    import pystray
    icon_img = Image.open(os.path.join(BASE, "icon.png"))
    menu = pystray.Menu(
        pystray.MenuItem(f"Muse Agent 运行中 · {HOST}:{PORT}", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("打开聊天窗口", _open_chat_ui, default=True),
        pystray.MenuItem("打开状态窗口", _open_status_window),
        pystray.MenuItem("打开日志", _open_log),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("重启 Agent", _restart),
        pystray.MenuItem("停止 Agent", _stop),
    )
    icon = pystray.Icon("MuseAgent", icon_img, f"Muse Agent 运行中 · {HOST}:{PORT}", menu)
    icon.run()


if __name__ == "__main__":
    log(f"starting muse-agent v{VERSION} pid={os.getpid()}")
    try:
        srv = ThreadingHTTPServer((HOST, PORT), Handler)
    except Exception:
        import traceback
        log("bind failed:\n" + traceback.format_exc())
        raise
    log(f"muse-agent v{VERSION} listening on {HOST}:{PORT}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        run_tray()
    except Exception as e:
        log(f"tray failed, headless mode: {e}")
    if not STOP_REQUESTED.is_set():
        # Tray returned without user asking to stop (seen 2026-12-12: process
        # exited, service died). Keep serving headless instead of dying.
        log("tray exited unexpectedly, continuing headless")
        srv.serve_forever()
