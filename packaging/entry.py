"""Entry point for the packaged app (Windows: RedtoothApp.exe and redtooth.exe; Linux AppImage; Redtooth.app on macOS).

RedtoothApp.exe (no console): no arguments opens the app; with arguments it runs that command quietly.
redtooth.exe (console): the normal command line, for the terminal and the first-run setup window.
"""
import multiprocessing
import os
import sys
from pathlib import Path

if sys.platform == "darwin":
    # Redtooth.app carries blueutil and SwitchAudioSource next to its own executables. Apps opened from Finder
    # get a bare PATH, so add that folder (and Homebrew's, for anything installed there).
    here = str(Path(sys.executable).parent)
    os.environ["PATH"] = os.pathsep.join([here, "/opt/homebrew/bin", "/usr/local/bin", os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")])
    sys.argv = [a for a in sys.argv if not a.startswith("-psn_")]  # older macOS adds a process serial number

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from redtooth.cli import app_main, main

    if Path(sys.executable).stem.lower() == "redtoothapp":
        app_main()
    else:
        main()
