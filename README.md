# Muse PC Agent

**Open-source desktop control agent with a frosted-glass split-screen UI — let your AI agent see and operate your Windows PC.**

**开源的桌面控制 Agent，带毛玻璃分屏界面——让你的 AI 能看见并操作你的 Windows 电脑。**

![Split-screen UI](docs/screenshot-split.jpg)

## What is this / 这是什么

Muse PC Agent is a thin "eyes + hands" service that runs on your Windows PC.
The brain (your AI agent — Muse, or anything that can make HTTP calls) lives
wherever you want: cloud, another machine, a script. The PC side exposes a
small token-authenticated HTTP API for screenshots, mouse/keyboard,
element-level UI Automation control, clipboard, files and shell — plus a
local chat window where you can talk to your agent and **watch it work in a
live split-screen preview**.

Muse PC Agent 是一个跑在你 Windows 电脑上的轻量「眼睛 + 手」服务。
大脑（你的 AI Agent）可以在云端、另一台机器或脚本里；电脑端提供带
token 鉴权的 HTTP API：截图、鼠标键盘、元素级 UI Automation 控制、
剪贴板、文件、Shell。还带一个本地聊天窗口：你可以在里面给 Agent
发消息，并通过**分屏实时画面看着它操作你的电脑**。

## Architecture / 架构

```
┌─────────────────────────┐        Tailscale (private tailnet)       ┌──────────────────────────────┐
│  Your AI agent (brain)  │  ────  HTTP + X-Token header  ────────▶  │  Windows PC                  │
│  cloud / script / LLM   │                                          │  agent.py  (this repo)       │
│                         │  ◀──── screenshots, UI trees, chat ────  │  binds ONLY to tailnet IP    │
└─────────────────────────┘                                          │  tray icon + chat UI (/ui)   │
                                                                     └──────────────────────────────┘
```

- No external LLM inside the agent; it only executes and reports. / Agent 内不含大模型，只执行和汇报。
- Binds only to the address you configure (`MUSE_AGENT_HOST`, default `127.0.0.1`); use your Tailscale IP for remote access. / 只监听你配置的地址，远程访问请绑 Tailscale IP。
- Every control endpoint requires the token. The chat UI is token-free only from the PC itself. / 所有控制接口都要 token；聊天界面仅在本机免 token。

## Features / 功能

- **Frosted-glass split-screen UI** — chat on the left, live desktop preview on the right (cursor ring, last-action banner, pause, fps/latency stats); layouts: chat / split / screen. / 毛玻璃分屏：左聊天右实时画面，带光标标记和操作横幅。
- **Appearance settings** — theme (light/dark/system), accent colors, density, UI zoom, glass blur strength, reduce-motion, performance mode. / 外观设置：主题、强调色、密度、缩放、模糊强度、性能模式。
- **Two-way chat channel** — type in the PC window, your agent polls `/inbox` and replies into the window; typing indicator, read ticks, image messages. / 双向消息通道，打字指示、已读标记、图片消息。
- **Humanized activity feed** — every action logged in plain language ("点击了「保存」"), not HTTP lines. / 人话动态流。
- **Element-level control** — UI Automation tree (`/ui-tree`), click named controls (`/click-element`), set text via ValuePattern (`/set-text`); no screenshot coordinate guessing. / 元素级控制，点名字不猜坐标。
- **Screenshots** — PNG/JPEG, scale, crop; cached low-fps preview frames that never fight real screenshots. / 截图支持缩放、裁剪、JPEG。
- **Mouse / keyboard / clipboard** — click, move, scroll, hotkeys, CJK-safe typing via clipboard paste with clipboard restore. / 中文输入安全，剪贴板自动恢复。
- **Files & shell** — upload/download (≤20 MB), run commands. / 文件上传下载、执行命令。
- **AI dock** — one-click entry points to your other AI apps/accounts (bring window front or launch); configurable via `ai-accounts.json`. Entry merging only, no account cloning. / AI 入口坞，一键切换其他 AI 窗口。
- **System tray + autostart** — tray icon with status/menu, scheduled-task autostart on logon, desktop shortcut. / 托盘图标、开机自启、桌面快捷方式。

![Appearance settings](docs/screenshot-settings.jpg)

## Install / 安装

Requirements: Windows 10/11, Python 3.10+, [Tailscale](https://tailscale.com) (recommended for remote access).

```powershell
git clone https://github.com/hanxianqing/muse-pc-agent.git
cd muse-pc-agent
# Local-only (127.0.0.1):
powershell -ExecutionPolicy Bypass -File windows\install.ps1
# Remote via Tailscale (use your PC's tailnet IP, e.g. 100.x.x.x):
powershell -ExecutionPolicy Bypass -File windows\install.ps1 -TailnetIP 100.x.x.x
```

The installer copies files to `%USERPROFILE%\muse-agent`, installs pip deps,
generates `token.txt`, adds a tailnet-only firewall rule, registers the
`MuseAgent` logon scheduled task, and creates a desktop shortcut.

安装脚本会把文件装到 `%USERPROFILE%\muse-agent`，装依赖、生成 token、
加仅限 tailnet 的防火墙规则、注册登录自启任务、创建桌面快捷方式。

Manual run / 手动运行：

```powershell
pip install -r requirements.txt
# create token.txt with a random secret, then:
$env:MUSE_AGENT_HOST = "100.x.x.x"   # your tailnet IP, or omit for 127.0.0.1
python agent.py
```

## Usage / 使用

Open the chat UI from the desktop shortcut or `http://<host>:8765/ui`.
From your agent side, see [`examples/client.py`](examples/client.py):

```bash
export MUSE_AGENT_URL=http://100.x.x.x:8765
export MUSE_AGENT_TOKEN=<contents of token.txt>
python examples/client.py
```

### API

| Endpoint | Description |
|---|---|
| `GET /health` | `{ok, version, screen}` |
| `GET /screenshot?scale=0.5&crop=x,y,w,h&format=jpeg&quality=70` | screenshot image |
| `GET /preview.jpg` | cached live-preview frame (UI) |
| `GET /windows` | open windows `[{title, pid}]` |
| `GET /ui-tree?window=<substr>&depth=3&max=400` | UI Automation control tree |
| `POST /click-element {window, name, control_type?}` | click a named control |
| `POST /set-text {window, name, text}` | set control text |
| `POST /click {x,y,button,clicks}` / `/move {x,y}` / `/scroll {x,y,amount}` | mouse |
| `POST /type {text}` / `/key {keys:"ctrl+c"}` | keyboard (CJK-safe paste) |
| `GET/POST /clipboard` | clipboard read/write |
| `POST /upload {path, data_base64}` / `GET /download?path=` | files (≤20 MB) |
| `POST /shell {cmd, timeout}` | run a command |
| `GET /inbox` | unread messages from the PC chat window |
| `POST /chat/reply {text, image_base64?}` | reply into the PC window |
| `POST /chat/typing {on}` | typing indicator |
| `GET /activity` | humanized activity feed |
| `GET /ai/accounts` | AI dock entries + running state |

All endpoints need header `X-Token: <token>` (or `Authorization: Bearer`),
except the local chat UI when accessed from the PC itself.

## Configuration / 配置

| Env var | Default | Meaning |
|---|---|---|
| `MUSE_AGENT_HOST` | `127.0.0.1` | bind address; set to your Tailscale IP for remote control |
| `MUSE_AGENT_PORT` | `8765` | port |

- `token.txt` — auth secret, generated by the installer. Never commit it.
- `ai-accounts.json` — AI dock entries; start from `ai-accounts.example.json`.
- `chat.json` / `activity.json` / `ui-settings.json` — runtime state, created automatically.

## Security / 安全说明

This agent can see your screen and operate your mouse, keyboard and shell.
Treat the token like a password.

- **Never bind to `0.0.0.0` or expose the port to the internet.** Use Tailscale (or another private network) and keep the firewall rule scoped to `100.64.0.0/10`.
- The token is compared on every control request; rotate it by replacing `token.txt` and restarting.
- The chat UI skips the token **only** for requests originating from the PC itself; everything else needs the token.
- Revoke access anytime: stop the `MuseAgent` scheduled task, or remove the device from your tailnet.

这个 Agent 能看你的屏幕、动你的鼠标键盘和 Shell，token 请当密码保管：
不要绑 `0.0.0.0`、不要暴露到公网；用 Tailscale 私有网络 + 仅限
tailnet 网段的防火墙规则。停用：结束 `MuseAgent` 计划任务，或在
Tailscale 后台移除设备。

## Known limitations / 已知限制

- Preview is ~0.6 fps stills by design (cheap, not a video stream).
- Electron/Chromium apps expose shallow UI Automation trees; use screenshot + coordinates there.
- Single monitor; download cap 20 MB; typing overwrites the clipboard briefly (restored after).
- The agent side must poll `/inbox` for chat messages (no push yet).

## Contributing / 参与升级

Issues and PRs welcome — this project was built in a day of pair-programming
with an AI agent and is meant to be studied, forked and improved.
欢迎提 Issue 和 PR，一起研究升级。

## License

[MIT](LICENSE)
