import ctypes, sys
u = ctypes.windll.user32
k = ctypes.windll.kernel32
target_pid = int(sys.argv[1])
found = []
@ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
def cb(hwnd, _):
    if u.IsWindowVisible(hwnd):
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == target_pid and u.GetWindowTextLengthW(hwnd) > 0:
            found.append(hwnd)
    return True
u.EnumWindows(cb, 0)
if not found:
    print("not found"); sys.exit(1)
h = found[0]
fg = u.GetForegroundWindow()
pid = ctypes.c_ulong()
t_fg = u.GetWindowThreadProcessId(fg, ctypes.byref(pid))
t_me = k.GetCurrentThreadId()
u.AttachThreadInput(t_me, t_fg, True)
u.ShowWindow(h, 9)
u.BringWindowToTop(h)
u.SetForegroundWindow(h)
u.AttachThreadInput(t_me, t_fg, False)
print("front ok")
