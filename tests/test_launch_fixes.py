"""Fixes from a real Windows log: double launch, the shared model download, and odd phrasings."""
import subprocess
import sys
import textwrap

from redtooth import desktop
from redtooth.files import embed
from redtooth.intent import parse


def test_only_one_redtooth_at_a_time(tmp_path):
    code = textwrap.dedent(f"""
        import sys, time
        from pathlib import Path
        from redtooth import desktop
        print(desktop.single_instance(Path({str(tmp_path)!r})), flush=True)
        time.sleep(3)
    """)
    first = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert first.stdout.readline().strip() == "True"
    second = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert second.stdout.strip() == "False"
    first.wait(timeout=30)
    # the lock goes away with the process
    third = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert third.stdout.strip() == "True"


def test_same_process_can_ask_again(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "_instance_lock", None)
    assert desktop.single_instance(tmp_path)
    assert desktop.single_instance(tmp_path)  # launch_app then serve, in one process


def test_download_uses_a_file_someone_else_just_finished(tmp_path, monkeypatch):
    target, tmp = tmp_path / "tokenizer.json", tmp_path / "tokenizer.json.123.part"
    tmp.write_text("mine")
    target.write_text("theirs")

    def busy(a, b):
        raise PermissionError(32, "being used by another process")

    monkeypatch.setattr(embed.os, "replace", busy)
    monkeypatch.setattr(embed.time, "sleep", lambda s: None)
    embed._move_into_place(tmp, target)
    assert target.read_text() == "theirs" and not tmp.exists()


def test_contractions_are_not_names():
    assert parse("Why? can't I send it").person is None
    assert parse("send it to James' laptop").person == "james"
    assert parse("Send Nidela my resume may 2027", ["Nidela"]).person == "nidela"
