"""Offline test guard for the Windows and POSIX shapes of subprocess.Popen audit events.

This check is only an extra assertion in our own tests, not an OS network sandbox.
"""

from pathlib import Path
import os
import sys


def program(args):
    # Python on Windows can pass executable=None and a quoted command string.
    exe, cmd = args[:2]
    if exe is None:
        if isinstance(cmd, (tuple, list)):
            exe = cmd[0]
        else:
            s = os.fsdecode(cmd).lstrip()
            exe = s[1:].split('"', 1)[0] if s.startswith('"') else s.split(maxsplit=1)[0]
    return Path(os.fsdecode(exe).replace("\\", "/")).stem.lower()


def offline_audit(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "urllib.Request"}:
        raise AssertionError(f"Unexpected network in offline test: {event}")
    if event == "subprocess.Popen":
        name = program(args)
        if name not in {"ffmpeg", "ffprobe", "node", Path(sys.executable).stem.lower()}:
            raise AssertionError(f"Unexpected program in offline test: {name}")
