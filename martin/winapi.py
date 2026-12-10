"""The few Windows calls the cat needs, through ctypes (no extra packages).

On other systems every function is a harmless no-op, so the rest of the app
(and the tests) run anywhere.
"""

import base64
import os
import sys
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"


@dataclass
class WinInfo:
    hwnd: int
    title: str
    process: str          # program file name, lower case (e.g. "chrome.exe")
    rect: tuple           # (left, top, right, bottom) in physical pixels, visible frame
    pid: int = 0
    maximized: bool = False


# Shell and system windows that are never "real" windows the cat should sit on.
_SKIP_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
    "Windows.UI.Core.CoreWindow", "TopLevelWindowForOverflowXamlIsland", "Xaml_WindowedPopupClass",
    "ForegroundStaging", "MultitaskingViewFrame", "XamlExplorerHostIslandWindow", "#32768",
    "tooltips_class32", "SysShadow", "IME", "MSCTFIME UI", "Windows.Internal.Shell.TabProxyWindow",
    "EdgeUiInputTopWndClass", "Shell_InputSwitchTopLevelWindow", "DummyDWMListenerWindow",
}

if IS_WINDOWS:
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")
    crypt32 = ctypes.WinDLL("crypt32")

    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsIconic.argtypes = [wt.HWND]
    user32.IsZoomed.argtypes = [wt.HWND]
    user32.IsWindow.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetForegroundWindow.restype = wt.HWND
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    wt.UINT]
    user32.WindowFromPoint.argtypes = [wt.POINT]
    user32.WindowFromPoint.restype = wt.HWND
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    user32.MonitorFromWindow.restype = wt.HMONITOR
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    _GetWindowLong = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    _GetWindowLong.argtypes = [wt.HWND, ctypes.c_int]
    _GetWindowLong.restype = ctypes.c_ssize_t
    dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    kernel32.CloseHandle.argtypes = [wt.HANDLE]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]

    GWL_EXSTYLE = -20
    WS_EX_TRANSPARENT = 0x20
    WS_EX_TOOLWINDOW = 0x80
    WS_EX_LAYERED = 0x80000
    WS_EX_NOACTIVATE = 0x08000000
    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    DWMWA_CLOAKED = 14
    SW_MINIMIZE = 6
    HWND_TOPMOST = wt.HWND(-1)
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x1, 0x2, 0x10, 0x200
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    GA_ROOT = 2

_process_names = {}


def _text(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _process(pid):
    if pid in _process_names:
        return _process_names[pid]
    name = ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if h:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(h)
    if len(_process_names) > 500:
        _process_names.clear()
    _process_names[pid] = name
    return name


def _frame(hwnd):
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
    return (r.left, r.top, r.right, r.bottom)


def _cloaked(hwnd):
    v = wt.DWORD()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v)) != 0:
        return False
    return v.value != 0


def _info(hwnd, need_title=True):
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd) or _cloaked(hwnd):
        return None
    ex = _GetWindowLong(hwnd, GWL_EXSTYLE)
    if ex & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
        return None
    if ex & WS_EX_TRANSPARENT and ex & WS_EX_LAYERED:   # click-through overlays
        return None
    if _class(hwnd) in _SKIP_CLASSES:
        return None
    title = _text(hwnd)
    if need_title and not title:
        return None
    rect = _frame(hwnd)
    if not rect or rect[2] - rect[0] < 120 or rect[3] - rect[1] < 60:
        return None
    pid = _pid(hwnd)
    return WinInfo(int(hwnd), title, _process(pid), rect, pid, bool(user32.IsZoomed(hwnd)))


def list_windows(exclude_pid=None):
    """Visible top-level app windows, front-most first."""
    if not IS_WINDOWS:
        return []
    found = []

    def cb(hwnd, _):
        try:
            info = _info(hwnd)
            if info and info.pid != exclude_pid:
                found.append(info)
        except Exception:
            pass
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found


def foreground_window():
    if not IS_WINDOWS:
        return None
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    try:
        return _info(hwnd, need_title=False)
    except Exception:
        return None


def window_rect(hwnd):
    if not IS_WINDOWS or not user32.IsWindow(hwnd):
        return None
    return _frame(hwnd)


def is_alive(hwnd):
    return bool(IS_WINDOWS and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd)
                and not user32.IsIconic(hwnd))


def is_minimized(hwnd):
    return bool(IS_WINDOWS and user32.IsIconic(hwnd))


def minimize(hwnd):
    """Minimizes another program's window. False if Windows didn't let us."""
    if not IS_WINDOWS:
        return False
    user32.ShowWindow(hwnd, SW_MINIMIZE)
    return bool(user32.IsIconic(hwnd))


def make_topmost(hwnd):
    if IS_WINDOWS and hwnd:
        user32.SetWindowPos(wt.HWND(hwnd), HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)


def bring_to_front(hwnd):
    if IS_WINDOWS and hwnd:
        user32.SetForegroundWindow(wt.HWND(hwnd))


def window_at(x, y):
    """Top-level window under a physical screen point (respects click-through pixels)."""
    if not IS_WINDOWS:
        return 0
    hwnd = user32.WindowFromPoint(wt.POINT(int(x), int(y)))
    return int(user32.GetAncestor(hwnd, GA_ROOT) or 0) if hwnd else 0


def ex_style(hwnd):
    return int(_GetWindowLong(hwnd, GWL_EXSTYLE)) if IS_WINDOWS else 0


def is_fullscreen(info):
    """True for a game/video covering its whole monitor (not the desktop itself)."""
    if not IS_WINDOWS or info is None:
        return False
    mon = user32.MonitorFromWindow(info.hwnd, 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    r = wt.RECT()
    user32.GetWindowRect(info.hwnd, ctypes.byref(r))
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def idle_seconds():
    """Seconds since the last keyboard/mouse input anywhere."""
    if not IS_WINDOWS:
        return 0.0
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    return ((kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0


# ---- start with Windows ------------------------------------------------------
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command():
    if getattr(sys, "frozen", False):
        return '"%s"' % sys.executable
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    script = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "martin_the_cat.py"))
    return '"%s" "%s"' % (pyw if os.path.exists(pyw) else sys.executable, script)


def set_autostart(enabled, name="Martin the Cat"):
    if not IS_WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(k, name)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


# ---- keep the API key out of plain sight (Windows DPAPI, per user) -----------
def protect(text):
    if not text:
        return ""
    if not IS_WINDOWS:
        return "plain:" + text
    data = text.encode("utf-8")
    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)),
                                               ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(blob_in), "Martin the Cat", None, None, None, 1,
                                    ctypes.byref(blob_out)):
        return "plain:" + text
    try:
        return "dpapi:" + base64.b64encode(ctypes.string_at(blob_out.pbData, blob_out.cbData)).decode()
    finally:
        kernel32.LocalFree(blob_out.pbData)


def unprotect(stored):
    if not stored:
        return ""
    if stored.startswith("plain:"):
        return stored[6:]
    if not stored.startswith("dpapi:") or not IS_WINDOWS:
        return ""
    data = base64.b64decode(stored[6:])
    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)),
                                               ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 1, ctypes.byref(blob_out)):
        return ""
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8")
    finally:
        kernel32.LocalFree(blob_out.pbData)


# ---- a soft two-note chime ---------------------------------------------------
def play_chime(path):
    if IS_WINDOWS:
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        return True
    return False


def write_chime(path):
    import math
    import struct
    import wave
    rate = 22050
    notes = [(0.0, 784.0), (0.16, 1175.0)]   # G5 then D6
    n = int(rate * 1.3)
    samples = []
    for i in range(n):
        t = i / rate
        v = 0.0
        for start, f in notes:
            if t >= start:
                u = t - start
                env = math.exp(-u * 4.2) * min(1.0, u * 200)
                v += env * (math.sin(2 * math.pi * f * u) + 0.25 * math.sin(4 * math.pi * f * u))
        samples.append(int(max(-1.0, min(1.0, v * 0.28)) * 32767))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<%dh" % len(samples), *samples))


# ---- things the AI assistant can do -------------------------------------------
_KNOWN_FOLDERS = {   # FOLDERID GUIDs: these follow OneDrive/redirected folders
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}


def known_folder(name):
    """Path of Desktop/Documents/Downloads/Pictures/Music/Videos (or None)."""
    name = name.lower()
    if name in ("home", "user", "profile"):
        return os.path.expanduser("~")
    guid = _KNOWN_FOLDERS.get(name)
    if guid is None:
        return None
    if IS_WINDOWS:
        import uuid

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]
        u = uuid.UUID(guid)
        g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))
        out = ctypes.c_wchar_p()
        shell32 = ctypes.WinDLL("shell32")
        ole32 = ctypes.WinDLL("ole32")
        if shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            path = out.value
            ole32.CoTaskMemFree(out)
            return path
    path = os.path.join(os.path.expanduser("~"), name.capitalize())
    return path if os.path.isdir(path) else None


def press_keys(*vks):
    """Presses (then releases) virtual keys, e.g. media and volume keys."""
    if not IS_WINDOWS:
        return False
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)   # KEYEVENTF_KEYUP
    return True


def window_command(hwnd, action):
    if not IS_WINDOWS:
        return False
    h = wt.HWND(hwnd)
    if action == "minimize":
        user32.ShowWindow(h, 6)
    elif action == "maximize":
        user32.ShowWindow(h, 3)
    elif action == "restore":
        user32.ShowWindow(h, 9)
    elif action == "close":
        user32.PostMessageW(h, 0x0010, 0, 0)   # WM_CLOSE: the app can still ask to save
    elif action == "focus":
        if user32.IsIconic(h):
            user32.ShowWindow(h, 9)
        press_keys(0x12)                        # an Alt tap lets us take the foreground
        user32.SetForegroundWindow(h)
    else:
        return False
    return True


def lock_workstation():
    return bool(IS_WINDOWS and user32.LockWorkStation())


def power_status():
    """(battery percent or None, plugged in?)"""
    if not IS_WINDOWS:
        return None, True

    class SPS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", wt.DWORD), ("BatteryFullLifeTime", wt.DWORD)]
    s = SPS()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return None, True
    pct = None if s.BatteryFlag & 128 or s.BatteryLifePercent == 255 else s.BatteryLifePercent
    return pct, s.ACLineStatus == 1


def memory_status():
    """(used GB, total GB)"""
    if not IS_WINDOWS:
        return None, None

    class MEMSTAT(ctypes.Structure):
        _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD), ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64), ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64), ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64), ("ullAvailExtendedVirtual", ctypes.c_uint64)]
    m = MEMSTAT()
    m.dwLength = ctypes.sizeof(MEMSTAT)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return None, None
    return (m.ullTotalPhys - m.ullAvailPhys) / 2**30, m.ullTotalPhys / 2**30


def hard_exit(code=0):
    """Ends this process at once, without Windows running every loaded DLL's shutdown code (Qt's DLLs crash
    there now and then on the build machine, which turns a finished self-test into a failed run)."""
    try:
        import logging
        logging.shutdown()
        for stream in (sys.stdout, sys.stderr):     # both are None in the windowed .exe
            if stream is not None:
                stream.flush()
    except Exception:
        pass
    if IS_WINDOWS:
        try:
            kernel32.GetCurrentProcess.restype = wt.HANDLE
            kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
            kernel32.TerminateProcess(kernel32.GetCurrentProcess(), int(code) & 0xFFFFFFFF)
        except Exception:
            pass
    os._exit(int(code))


def uptime_hours():
    if not IS_WINDOWS:
        return None
    kernel32.GetTickCount64.restype = ctypes.c_uint64
    return kernel32.GetTickCount64() / 3_600_000


# ---- pressing buttons and typing like a person ----------------------------------------------------
START_PROCESSES = {"startmenuexperiencehost.exe", "searchhost.exe", "searchapp.exe", "searchui.exe",
                   "shellexperiencehost.exe"}
BROWSERS = {"chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge", "firefox.exe": "Firefox",
            "brave.exe": "Brave", "opera.exe": "Opera", "vivaldi.exe": "Vivaldi", "arc.exe": "Arc",
            "librewolf.exe": "LibreWolf", "waterfox.exe": "Waterfox", "yandex.exe": "Yandex Browser",
            "browser.exe": "Yandex Browser", "zen.exe": "Zen Browser", "floorp.exe": "Floorp"}
VK_RETURN, VK_ESCAPE, VK_LWIN, VK_CONTROL, VK_BACK = 0x0D, 0x1B, 0x5B, 0x11, 0x08

if IS_WINDOWS:
    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                    ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]

    user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.VkKeyScanExW.argtypes = [wt.WCHAR, wt.HKL]
    user32.VkKeyScanExW.restype = ctypes.c_short
    user32.GetKeyboardLayout.argtypes = [wt.DWORD]
    user32.GetKeyboardLayout.restype = wt.HKL
    user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowW.restype = wt.HWND
    user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowExW.restype = wt.HWND


def _send(events):
    """events: [(vk, scan, flags)] -> one SendInput call."""
    arr = (INPUT * len(events))()
    for i, (vk, scan, flags) in enumerate(events):
        arr[i].type = 1                                   # INPUT_KEYBOARD
        arr[i].u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return user32.SendInput(len(events), arr, ctypes.sizeof(INPUT)) == len(events)


def _layout():
    """Keyboard layout of the window that has the focus (what the keys mean there)."""
    hwnd = user32.GetForegroundWindow()
    tid = user32.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
    return user32.GetKeyboardLayout(tid)


def type_text(text):
    """Types text into whatever has the keyboard focus. Each character is pressed as the real key
    (with Shift etc.) on the current keyboard layout, like a person typing - the Start menu only
    starts searching for real key presses. Characters the layout doesn't have are sent as Unicode."""
    if not IS_WINDOWS:
        return False
    hkl = _layout()
    events = []
    for ch in str(text):
        code = user32.VkKeyScanExW(ch, hkl) if len(ch.encode("utf-16-le")) == 2 else -1
        if code != -1 and (code & 0xFF) not in (0xFF,):
            vk, shift = code & 0xFF, (code >> 8) & 0xFF
            mods = [m for bit, m in ((1, 0x10), (2, VK_CONTROL), (4, 0x12)) if shift & bit]
            events += [(m, 0, 0) for m in mods] + [(vk, 0, 0), (vk, 0, 0x2)] + [(m, 0, 0x2) for m in reversed(mods)]
        else:
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i:i + 2], "little")
                events += [(0, unit, 0x4), (0, unit, 0x4 | 0x2)]   # KEYEVENTF_UNICODE, + KEYUP
    return _send(events) if events else True


def send_key(vk, *mods):
    """Presses a key with modifiers, e.g. send_key(ord('T'), VK_CONTROL)."""
    if not IS_WINDOWS:
        return False
    ext = 0x1 if vk in (VK_LWIN, 0x5C, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28) else 0
    down = [(m, 0, 0x1 if m == VK_LWIN else 0) for m in mods] + [(vk, 0, ext)]
    up = [(vk, 0, ext | 0x2)] + [(m, 0, (0x1 if m == VK_LWIN else 0) | 0x2) for m in reversed(mods)]
    return _send(down + up)


def foreground_raw():
    """(hwnd, class name, process, rect) of the window with the keyboard focus - any window,
    the Start menu too. None if there's none."""
    if not IS_WINDOWS:
        return None
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    try:
        return int(hwnd), _class(hwnd), _process(_pid(hwnd)), _frame(hwnd)
    except Exception:
        return None


def describe_focus():
    """For the log: which window has the keyboard focus."""
    fg = foreground_raw()
    if not fg:
        return "nothing"
    try:
        title = _text(fg[0])[:60]
    except Exception:
        title = ""
    return "%s %r (%s) %s" % (fg[2], title, fg[1], fg[3])


def start_menu_open():
    fg = foreground_raw()
    return bool(fg and fg[2] in START_PROCESSES)


def taskbar_rect():
    if not IS_WINDOWS:
        return None
    tray = user32.FindWindowW("Shell_TrayWnd", None)
    return _frame(tray) if tray else None


_START_PS = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$tb = $A::FromHandle([IntPtr]%d)
$c = New-Object System.Windows.Automation.OrCondition(
  (New-Object System.Windows.Automation.PropertyCondition($A::AutomationIdProperty, 'StartButton')),
  (New-Object System.Windows.Automation.PropertyCondition($A::ClassNameProperty, 'Start')))
$e = $tb.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $c)
if ($e) { $r = $e.Current.BoundingRectangle; '{0} {1} {2} {3}' -f [int]$r.Left, [int]$r.Top, [int]$r.Right, [int]$r.Bottom }
"""
_start_cache = {}


def start_button_rect():
    """Where the Start button is, in physical pixels: (rect, how it was found). Asks Windows'
    UI Automation (works on Windows 10 and 11, wherever the button is); falls back to the
    taskbar's Start window, then to where Windows puts it by default. Cached per taskbar place."""
    if not IS_WINDOWS:
        return None, "not Windows"
    tray = user32.FindWindowW("Shell_TrayWnd", None)
    bar = _frame(tray) if tray else None
    if not bar:
        return None, "no taskbar"
    if bar in _start_cache:
        return _start_cache[bar]
    found = None
    try:
        import subprocess
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _START_PS % int(tray)],
                             capture_output=True, timeout=20, creationflags=0x08000000).stdout
        nums = [int(n) for n in out.decode("ascii", "replace").split()[:4]]
        if len(nums) == 4 and nums[2] > nums[0] and nums[3] > nums[1]:
            found = (tuple(nums), "ui automation")
    except Exception:
        pass
    if found is None:
        h = user32.FindWindowExW(tray, None, "Start", None)
        r = _frame(h) if h and user32.IsWindowVisible(h) else None
        if r and r[2] - r[0] > 8 and bar[0] <= r[0] and r[2] <= bar[2]:
            found = (r, "start window")
    if found is None:
        h = bar[3] - bar[1]
        if sys.getwindowsversion().build >= 22000 and _taskbar_centered():
            cx = (bar[0] + bar[2]) // 2 - 4 * h        # a guess: the first of the centred icons
        else:
            cx = bar[0] + h // 2
        found = ((cx - h // 2, bar[1], cx + h // 2, bar[3]), "guess")
    _start_cache[bar] = found
    return found


def _taskbar_centered():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced") as k:
            return winreg.QueryValueEx(k, "TaskbarAl")[0] != 0
    except OSError:
        return True            # Windows 11 centres the taskbar unless it's been changed


def browser_windows():
    """Open browser windows, front-most first."""
    return [w for w in list_windows() if w.process in BROWSERS]


def default_browser():
    """(name to type in Start, program file) of the default web browser, or None."""
    if not IS_WINDOWS:
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations"
                                                      r"\UrlAssociations\https\UserChoice") as k:
            prog = winreg.QueryValueEx(k, "ProgId")[0].lower()
    except OSError:
        return "Microsoft Edge", "msedge.exe"
    for key, exe in (("chrome", "chrome.exe"), ("msedge", "msedge.exe"), ("firefox", "firefox.exe"),
                     ("brave", "brave.exe"), ("opera", "opera.exe"), ("vivaldi", "vivaldi.exe"),
                     ("yandex", "browser.exe"), ("librewolf", "librewolf.exe"), ("waterfox", "waterfox.exe"),
                     ("zen", "zen.exe"), ("floorp", "floorp.exe"), ("arc", "arc.exe")):
        if key in prog:
            return BROWSERS[exe], exe
    return None


def close_window(hwnd):
    if IS_WINDOWS and hwnd:
        user32.PostMessageW(wt.HWND(hwnd), 0x0010, 0, 0)
