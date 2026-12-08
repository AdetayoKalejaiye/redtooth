"""Desktop integration: the tray icon, the compact panel window, starting at sign-in, running without a console.

Windows is the main target (tray in the notification area, Edge app window docked above it, a Run key
for sign-in). macOS and Linux get the same tray menu through pystray where a tray is available.
"""
from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("redtooth.desktop")

APP_NAME = "Redtooth"
PANEL_W, PANEL_H = 400, 700


# ----------------------------------------------------------------- how to launch ourselves
FROZEN = bool(getattr(sys, "frozen", False))  # running from the installed app (PyInstaller), not from Python


def launcher(windowed: bool = True) -> list[str]:
    """The command that runs Redtooth's CLI: the installed app's own exe, or this Python with -m."""
    if FROZEN:
        d = Path(sys.executable).parent
        if sys.platform.startswith("win"):
            return [str(d / ("RedtoothApp.exe" if windowed else "redtooth.exe"))]
        # Inside an AppImage the files live in a temporary mount; the .AppImage file itself is the lasting path.
        if os.environ.get("APPIMAGE"):
            return [os.environ["APPIMAGE"]]
        exe = d / ("RedtoothApp" if windowed else "redtooth")  # Redtooth.app/Contents/MacOS holds both
        return [str(exe)] if exe.exists() else [sys.executable]
    exe = sys.executable
    if windowed and sys.platform.startswith("win"):
        w = Path(exe).with_name("pythonw.exe")
        if w.exists():
            exe = str(w)
    return [exe, "-m", "redtooth.cli"]


def background_command(extra: tuple[str, ...] = ()) -> list[str]:
    """Run Redtooth with no console window (pythonw on Windows, RedtoothApp.exe when installed)."""
    return [*launcher(windowed=True), "serve", "--background", *extra]


def start_detached(cmd: list[str], log_path: Optional[Path] = None) -> subprocess.Popen:
    """Start without a console window. Output goes to the log file, never nowhere."""
    out = open(log_path, "a", encoding="utf-8") if log_path else subprocess.DEVNULL
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT if log_path else subprocess.DEVNULL, "close_fds": True}
    if sys.platform.startswith("win"):
        kw["creationflags"] = 0x00000200 | 0x08000000  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


def port_state(port: int) -> str:
    """'ours' (a current Redtooth answers), 'other' (something else, e.g. an older Redtooth, holds the port), or 'free'."""
    import socket

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/app", timeout=1.5) as r:
            return "ours" if r.status == 200 else "other"
    except urllib.error.HTTPError:
        return "other"
    except Exception:
        pass
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return "other"
    except OSError:
        return "free"


_instance_lock = None  # held for the life of the process


def single_instance(home: Path) -> bool:
    """True if this is the only Redtooth starting or running for this user (a file lock, released when the
    process exits, even if it crashes). Opening the app twice quickly used to start two copies that fought
    over the ports and the model download."""
    global _instance_lock
    if _instance_lock is not None:
        return True
    home.mkdir(parents=True, exist_ok=True)
    f = open(home / "instance.lock", "a+")
    try:
        if sys.platform.startswith("win"):
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _instance_lock = f
    return True


def wait_until_running(port: int, seconds: float = 240) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if port_state(port) == "ours":
            return True
        time.sleep(0.5)
    return False


def pids_on_port(port: int) -> list[tuple[int, str]]:
    try:
        import psutil

        out = []
        for c in psutil.net_connections("tcp"):
            if c.status == "LISTEN" and c.laddr and c.laddr.port == port and c.pid:
                try:
                    out.append((c.pid, " ".join(psutil.Process(c.pid).cmdline())))
                except Exception:
                    out.append((c.pid, "?"))
        return out
    except Exception:
        return []


def message_box(title: str, text: str) -> None:
    """A visible message even when there's no console (Windows, macOS, Linux desktops)."""
    print(f"{title}: {text}", file=sys.stderr)
    try:
        if sys.platform.startswith("win"):
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
        elif sys.platform == "darwin":
            esc = lambda x: x.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(["osascript", "-e", f'display dialog "{esc(text)}" with title "{esc(title)}" buttons {{"OK"}} default button 1'],
                           timeout=600, capture_output=True)
        else:
            for tool, args in (("zenity", ["--info", "--title", title, "--text", text]), ("kdialog", ["--title", title, "--msgbox", text]),
                               ("notify-send", [title, text])):
                if shutil.which(tool):
                    subprocess.run([tool, *args], timeout=600, capture_output=True)
                    break
    except Exception:
        pass


TERMINALS = (("x-terminal-emulator", ["-e"]), ("gnome-terminal", ["--"]), ("konsole", ["-e"]), ("xfce4-terminal", ["-x"]),
             ("kgx", ["--"]), ("mate-terminal", ["-x"]), ("tilix", ["-e"]), ("alacritty", ["-e"]), ("kitty", []), ("xterm", ["-e"]))


def run_in_terminal(cmd: list[str], done: Callable[[], bool], wait: float = 900) -> bool:
    """Runs a command where the person can type (first-run setup), and returns once done() is true.

    Windows gets a console window; a terminal session runs it in place; a Linux or macOS app opened from the
    desktop has no terminal, so this opens the desktop's terminal app. False if there's nowhere to run it."""
    if sys.platform.startswith("win"):
        subprocess.run(cmd, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        return done()
    if sys.stdin is not None and sys.stdin.isatty():
        subprocess.run(cmd)
        return done()
    import shlex

    line = " ".join(shlex.quote(c) for c in cmd)
    if sys.platform == "darwin":
        # A .command file opens in Terminal by itself, so this needs no permission to control Terminal.
        import tempfile

        fd, script = tempfile.mkstemp(prefix="redtooth-", suffix=".command")
        with os.fdopen(fd, "w") as f:
            f.write(f"#!/bin/sh\nclear\n{line}\n")
        os.chmod(script, 0o755)
        subprocess.Popen(["open", "-a", "Terminal", script])
    else:
        for term, flag in TERMINALS:
            if shutil.which(term):
                subprocess.Popen([term, *flag, *cmd])
                break
        else:
            return False
    end = time.time() + wait   # terminals return before the command finishes, so watch for the result
    while time.time() < end:
        if done():
            return True
        time.sleep(0.5)
    return done()


def is_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/app", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


# ----------------------------------------------------------------- start at sign-in
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_supported() -> bool:
    return sys.platform.startswith("win") or sys.platform == "darwin" or sys.platform.startswith("linux")


def _quoted(cmd: list[str]) -> str:
    return " ".join(f'"{c}"' if " " in c else c for c in cmd)


def autostart_enabled() -> bool:
    if sys.platform.startswith("win"):
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, APP_NAME)
                return True
        except OSError:
            return False
    return _autostart_file().exists()


def _autostart_file() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/LaunchAgents/app.redtooth.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart/redtooth.desktop"


def set_autostart(on: bool) -> bool:
    cmd = background_command()
    if sys.platform.startswith("win"):
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if on:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, _quoted(cmd))
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except OSError:
                    pass
        return autostart_enabled()
    f = _autostart_file()
    if not on:
        f.unlink(missing_ok=True)
        return False
    f.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        args = "".join(f"<string>{c}</string>" for c in cmd)
        f.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                     '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict><key>Label</key><string>app.redtooth</string>'
                     f"<key>ProgramArguments</key><array>{args}</array><key>RunAtLoad</key><true/></dict></plist>\n")
    else:
        f.write_text(f"[Desktop Entry]\nType=Application\nName=Redtooth\nExec={_quoted(cmd)}\nX-GNOME-Autostart-enabled=true\n")
    return True


# ----------------------------------------------------------------- the panel window
def _edge() -> Optional[str]:
    for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe")):
        if os.path.exists(p):
            return p
    return shutil.which("msedge")


def _chromium() -> Optional[str]:
    if sys.platform.startswith("win"):
        e = _edge()
        if e:
            return e
        for p in (os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
                  os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe")):
            if os.path.exists(p):
                return p
        return None
    for exe in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"):
        if os.path.exists(exe):
            return exe
    for exe in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        p = shutil.which(exe)
        if p:
            return p
    return None


def _work_area() -> tuple[int, int, int, int]:
    """Usable screen area (excludes the taskbar) on Windows; a guess elsewhere."""
    if sys.platform.startswith("win"):
        try:
            class RECT(ctypes.Structure):
                _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]

            r = RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
            scale = ctypes.windll.user32.GetDpiForSystem() / 96 if hasattr(ctypes.windll.user32, "GetDpiForSystem") else 1
            return int(r.l / scale), int(r.t / scale), int(r.r / scale), int(r.b / scale)
        except Exception:
            pass
    return 0, 0, 1440, 900


def _focus_existing() -> bool:
    """Bring an open Redtooth window to the front (Windows)."""
    if not sys.platform.startswith("win"):
        return False
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value == APP_NAME or buf.value.startswith(APP_NAME + " "):
                found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    for hwnd in found:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    return False


_window: Optional[subprocess.Popen] = None


def _navigate(url: str, view: str) -> None:
    """Tell an open panel to switch views (it listens on its event stream)."""
    import json

    try:
        req = urllib.request.Request(url.rstrip("/") + "/api/navigate", data=json.dumps({"to": view}).encode(),
                                     headers={"Content-Type": "application/json", "X-Redtooth": "1"})
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        pass


def open_panel(url: str, home: Optional[Path] = None, view: Optional[str] = None) -> None:
    """Open the panel in your browser. Set REDTOOTH_PANEL=window for a compact app window docked above the tray."""
    global _window
    if os.environ.get("REDTOOTH_PANEL", "browser") != "window":
        webbrowser.open(f"{url}#{view}" if view else url)
        return
    if _window and _window.poll() is None and _focus_existing():
        if view:
            _navigate(url, view)
        return
    if view:
        url = f"{url}#{view}"
    browser = _chromium()
    if not browser:
        webbrowser.open(url)
        return
    l, t, r, b = _work_area()
    x, y = max(l, r - PANEL_W - 12), max(t, b - PANEL_H - 12)
    args = [browser, f"--app={url}", f"--window-size={PANEL_W},{PANEL_H}", f"--window-position={x},{y}", "--no-first-run",
            "--no-default-browser-check"]
    if home:  # its own profile, so size/position apply and it doesn't open as a tab in your browser
        args.append(f"--user-data-dir={home / 'window'}")
    _window = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ----------------------------------------------------------------- the tray icon
def tray_icon_image(size: int = 64, dot: Optional[str] = None):
    """Red rounded square with the Redtooth mark (two mirrored halves facing each other); an optional status dot."""
    from PIL import Image, ImageDraw

    s = size * 4  # draw large, scale down for smooth edges
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s // 4, fill=(224, 50, 43, 255))
    w = max(4, round(s * 5.2 / 64))
    u = s / 64  # the mark is drawn on a 64-unit grid, same as the SVG
    for line_x, tip_x in ((18, 29), (46, 35)):
        pts = [(line_x * u, 51 * u), (line_x * u, 13 * u), (tip_x * u, 22.5 * u), (line_x * u, 32 * u), (tip_x * u, 41.5 * u), (line_x * u, 51 * u)]
        d.line(pts, fill="white", width=w, joint="curve")
        for x, y in pts:
            d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill="white")
    if dot:
        color = {"green": (52, 199, 89, 255), "blue": (10, 132, 255, 255), "orange": (255, 149, 0, 255)}.get(dot, (255, 255, 255, 255))
        r = s * 0.17
        d.ellipse((s - 2 * r - s * 0.02, s - 2 * r - s * 0.02, s - s * 0.02, s - s * 0.02), fill=color, outline=(255, 255, 255, 255), width=w // 2)
    return img.resize((size, size), Image.LANCZOS)


class Tray:
    """The notification-area icon. Left click opens the panel; right click shows the menu."""

    def __init__(self, url: str, home: Path, on_quit: Callable[[], None]):
        self.url, self.home, self.on_quit = url, home, on_quit
        self.icon = None
        self.status = "Starting…"

    def _menu(self):
        import pystray

        item = pystray.MenuItem
        return pystray.Menu(
            item("Open Redtooth", lambda: open_panel(self.url, self.home), default=True),
            item(lambda _: self.status, None, enabled=False),
            pystray.Menu.SEPARATOR,
            item("Pair new device…", lambda: open_panel(self.url, self.home, "scan")),
            item("Your devices…", lambda: open_panel(self.url, self.home, "settings-devices")),
            item("Contacts…", lambda: open_panel(self.url, self.home, "settings-contacts")),
            pystray.Menu.SEPARATOR,
            item("Start when I sign in", lambda: set_autostart(not autostart_enabled()), checked=lambda _: autostart_enabled(),
                 visible=autostart_supported()),
            item("Quit Redtooth", self._quit),
        )

    def _quit(self) -> None:
        if self.icon:
            self.icon.stop()
        self.on_quit()

    def set_status(self, text: str, dot: Optional[str] = None) -> None:
        self.status = text
        if self.icon:
            self.icon.title = f"Redtooth · {text}"
            try:
                self.icon.icon = tray_icon_image(64, dot)
                self.icon.update_menu()
            except Exception:
                pass

    def run(self) -> None:
        """Blocks; call on the main thread (required on macOS)."""
        import pystray

        self.icon = pystray.Icon("redtooth", tray_icon_image(64), "Redtooth", self._menu())
        self.icon.run()


def tray_available() -> bool:
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401

        return True
    except Exception:
        return False


def run_with_tray(serve: Callable[[Callable[[str, Optional[str]], None]], None], url: str, home: Path, open_at_start: bool,
                  log_path: Optional[Path] = None) -> None:
    """Run the Redtooth service on a background thread and the tray icon on this (main) thread.
    If either fails, say so out loud (message box + log) instead of disappearing."""
    tray = Tray(url, home, on_quit=lambda: os._exit(0))
    where = f"\n\nDetails are in {log_path}" if log_path else ""

    def service() -> None:
        try:
            serve(tray.set_status)
            err = "Redtooth stopped unexpectedly."
        except SystemExit as e:
            err = str(e.code) if e.code not in (None, 0) else "Redtooth stopped."
        except BaseException as e:  # noqa: BLE001 - anything, so it's never silent
            log.exception("Redtooth stopped")
            err = f"{type(e).__name__}: {e}"
        message_box("Redtooth couldn't keep running", err + where)
        os._exit(1)

    worker = threading.Thread(target=service, name="redtooth-service", daemon=True)
    worker.start()
    if open_at_start:
        port = int(url.rsplit(":", 1)[1].strip("/"))

        def first_open() -> None:
            for _ in range(240):  # the first start can take a while (search model download)
                if port_state(port) == "ours":
                    open_panel(url, home)
                    return
                time.sleep(0.5)

        threading.Thread(target=first_open, daemon=True).start()
    try:
        tray.run()
    except BaseException:  # noqa: BLE001 - no tray on this system: keep running without it
        log.exception("tray icon unavailable; Redtooth keeps running without it")
        worker.join()
