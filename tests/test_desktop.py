"""Tray/desktop helpers and the panel's device API."""
import sys

import pytest
from aiohttp.test_utils import TestClient, TestServer

from redtooth import desktop
from redtooth.demo import build_demo
from redtooth.server import make_app


def test_background_command_and_icon():
    cmd = desktop.background_command()
    assert cmd[-3:] == ["redtooth.cli", "serve", "--background"]
    assert desktop.tray_icon_image(32, "green").size == (32, 32)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="checks the XDG autostart file")
def test_autostart_toggle(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert not desktop.autostart_enabled()
    assert desktop.set_autostart(True) and desktop.autostart_enabled()
    assert "serve --background" in (tmp_path / "autostart/redtooth.desktop").read_text()
    desktop.set_autostart(False)
    assert not desktop.autostart_enabled()


@pytest.mark.asyncio
async def test_panel_device_api(tmp_path):
    d = await build_demo(str(tmp_path), daniel_auto_accept=0.2, embedder="hash", radio_delay=0.01)
    client = TestClient(TestServer(make_app(d.agent, demo=d)))
    await client.start_server()
    H = {"X-Redtooth": "1"}
    try:
        found = await (await client.post("/api/scan", json={"seconds": 1}, headers=H)).json()
        assert "JBL Flip 6" in [x["name"] for x in found["devices"]]
        st = await (await client.get("/api/state")).json()
        kinds = [n["kind"] for n in st["nearby_devices"]]
        assert st["radio"] == "on" and "phone" in kinds  # a normal Bluetooth scan: phones too
        assert kinds.index("phone") > kinds.index("speaker")  # audio first
        r = await (await client.post("/api/pair", json={"device_id": "bt:jbl"}, headers=H)).json()
        assert r["ok"], r
        r = await (await client.post("/api/my-devices", json={"device_id": "bt:jbl", "mine": True, "alias": "Alex's speaker"}, headers=H)).json()
        assert r["ok"] and any(x["id"] == "bt:jbl" and x["mine"] and x["label"] == "Alex's speaker" for x in r["devices"])
        r = await (await client.post("/api/disconnect", json={"device_id": "bt:jbl"}, headers=H)).json()
        assert r["ok"] and "Disconnected" in r["text"]
        nav = await (await client.post("/api/navigate", json={"to": "settings-devices"}, headers=H)).json()
        assert nav["ok"]
    finally:
        await client.close()


def test_first_run_setup_opens_a_terminal_when_started_from_the_desktop(tmp_path, monkeypatch):
    """Opened from a Linux app menu there's no terminal: setup must open one, then carry on once it's done."""
    import io
    import stat
    import sys

    from redtooth import desktop

    if sys.platform.startswith("win") or sys.platform == "darwin":  # macOS: see the .command test below
        return
    bindir = tmp_path / "bin"; bindir.mkdir()
    marker = tmp_path / "configured"
    term = bindir / "xterm"   # a stand-in terminal: runs what it's given (after -e)
    term.write_text("#!/bin/sh\nshift\n\"$@\"\n")
    term.chmod(term.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.setattr(desktop, "TERMINALS", (("xterm", ["-e"]),))
    monkeypatch.setattr(sys, "stdin", io.StringIO())          # not a tty, like a desktop launch
    ok = desktop.run_in_terminal(["/bin/sh", "-c", f"touch {marker}"], done=marker.exists, wait=10)
    assert ok and marker.exists()
    # no terminal at all: says so instead of hanging
    monkeypatch.setattr(desktop, "TERMINALS", (("no-such-terminal", ["-e"]),))
    assert desktop.run_in_terminal(["true"], done=lambda: False, wait=1) is False


def test_appimage_launcher_uses_the_appimage_file(monkeypatch):
    from redtooth import desktop

    monkeypatch.setattr(desktop, "FROZEN", True)
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setenv("APPIMAGE", "/home/sam/Apps/Redtooth-x86_64.AppImage")
    assert desktop.launcher() == ["/home/sam/Apps/Redtooth-x86_64.AppImage"]


def test_mac_setup_opens_terminal_with_a_command_file(tmp_path, monkeypatch):
    """On macOS the setup runs from a .command file that Terminal opens: no permission to control Terminal needed."""
    import io

    from redtooth import desktop

    opened = []
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop.sys, "stdin", io.StringIO())
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda args, **kw: opened.append(args))
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    assert desktop.run_in_terminal(["/Applications/Redtooth.app/Contents/MacOS/redtooth", "setup"], done=lambda: bool(opened), wait=1)
    assert opened[0][:3] == ["open", "-a", "Terminal"] and opened[0][3].endswith(".command")
    script = open(opened[0][3]).read()
    assert "/Applications/Redtooth.app/Contents/MacOS/redtooth setup" in script


def test_mac_app_launcher_uses_the_bundled_executables(tmp_path, monkeypatch):
    from redtooth import desktop

    macos = tmp_path / "Redtooth.app/Contents/MacOS"; macos.mkdir(parents=True)
    for n in ("RedtoothApp", "redtooth"):
        (macos / n).write_text("")
    monkeypatch.setattr(desktop, "FROZEN", True)
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop.sys, "executable", str(macos / "RedtoothApp"))
    monkeypatch.delenv("APPIMAGE", raising=False)
    assert desktop.launcher(windowed=False) == [str(macos / "redtooth")]
    assert desktop.launcher(windowed=True) == [str(macos / "RedtoothApp")]
