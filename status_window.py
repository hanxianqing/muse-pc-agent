#!/usr/bin/env python3
"""Muse Agent status window - double-click the desktop shortcut to open.
Shows run status, tailnet address, recent log lines; start/stop buttons.
"""
import os
import socket
import subprocess
import tkinter as tk

BASE = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("MUSE_AGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MUSE_AGENT_PORT", "8765"))
LOG = os.path.join(BASE, "agent.log")
ICO = os.path.join(BASE, "icon.ico")
CREATE_NO_WINDOW = 0x08000000


def is_running():
    try:
        with socket.create_connection((HOST, PORT), timeout=1.5):
            return True
    except OSError:
        return False


def log_tail(n=14):
    try:
        with open(LOG, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        return "\n".join(lines[-n:]) if lines else "（暂无日志）"
    except OSError:
        return "（暂无日志）"


def start_agent():
    subprocess.Popen(["schtasks", "/run", "/tn", "MuseAgent"],
                     creationflags=CREATE_NO_WINDOW)


def stop_agent():
    subprocess.Popen(["schtasks", "/end", "/tn", "MuseAgent"],
                     creationflags=CREATE_NO_WINDOW)
    # fallback: kill any pythonw running agent.py (not this window)
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*muse-agent*agent.py*' } "
          "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    subprocess.Popen(["powershell", "-NoProfile", "-Command", ps],
                     creationflags=CREATE_NO_WINDOW)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Muse Agent")
        self.geometry("560x430")
        self.minsize(480, 380)
        try:
            self.iconbitmap(ICO)
        except Exception:
            pass

        head = tk.Frame(self)
        head.pack(fill="x", padx=16, pady=(14, 4))
        tk.Label(head, text="Muse Agent", font=("Microsoft YaHei UI", 16, "bold")).pack(side="left")
        self.status_var = tk.StringVar(value="检测中…")
        self.status_lbl = tk.Label(head, textvariable=self.status_var,
                                   font=("Microsoft YaHei UI", 12, "bold"))
        self.status_lbl.pack(side="right")

        tk.Label(self, text=f"地址：{HOST}:{PORT}（Tailscale 私有网络，仅 Muse 可连）",
                 font=("Microsoft YaHei UI", 10), fg="#555555").pack(anchor="w", padx=16)
        tk.Label(self, text="这是 Muse 在你电脑上的执行端：看屏幕、点鼠标、打字、开软件都走它。",
                 font=("Microsoft YaHei UI", 10), fg="#555555").pack(anchor="w", padx=16, pady=(0, 8))

        tk.Label(self, text="最近操作日志：", font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", padx=16)
        self.log_text = tk.Text(self, height=12, font=("Consolas", 9), wrap="none",
                                state="disabled", bg="#f5f5f5")
        self.log_text.pack(fill="both", expand=True, padx=16, pady=(2, 10))

        btns = tk.Frame(self)
        btns.pack(fill="x", padx=16, pady=(0, 14))
        self.start_btn = tk.Button(btns, text="启动 Agent", width=14,
                                   font=("Microsoft YaHei UI", 10), command=self.on_start)
        self.start_btn.pack(side="left", padx=(0, 8))
        self.stop_btn = tk.Button(btns, text="停止 Agent", width=14,
                                  font=("Microsoft YaHei UI", 10), command=self.on_stop)
        self.stop_btn.pack(side="left", padx=(0, 8))
        tk.Button(btns, text="打开日志文件", width=14, font=("Microsoft YaHei UI", 10),
                  command=lambda: os.startfile(LOG)).pack(side="left")
        tk.Button(btns, text="关闭窗口", width=12, font=("Microsoft YaHei UI", 10),
                  command=self.destroy).pack(side="right")

        self.refresh()

    def on_start(self):
        start_agent()
        self.after(1500, self.refresh)

    def on_stop(self):
        stop_agent()
        self.after(1500, self.refresh)

    def refresh(self):
        running = is_running()
        if running:
            self.status_var.set("● 运行中")
            self.status_lbl.config(fg="#1e9e57")
        else:
            self.status_var.set("● 已停止")
            self.status_lbl.config(fg="#c0392b")
        self.start_btn.config(state="disabled" if running else "normal")
        self.stop_btn.config(state="normal" if running else "disabled")
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", log_tail())
        self.log_text.see("end")
        self.log_text.config(state="disabled")
        self.after(3000, self.refresh)


if __name__ == "__main__":
    App().mainloop()
