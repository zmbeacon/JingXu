"""No real CLI or network activity. Exercise both audit event representations."""

import sys
import unittest
from support import offline_audit


class Offline(unittest.TestCase):
    def test_program_rules_on_both_platforms(self):
        for args in [
            (None, '"C:\\Application Folder\\colab.exe" usage'),
            (None, "COLAB.EXE sessions"),
            ("colab", ["colab", "usage"]),
            (None, ["/usr/bin/curl", "--help"]),
            ("git", ["git", "version"]),
            (None, "powershell.exe -NoProfile"),
        ]:
            with self.subTest(args=args), self.assertRaises(AssertionError):
                offline_audit("subprocess.Popen", args)
        for args in [
            (None, '"C:\\Media Tools\\ffmpeg.exe" -version'),
            (None, "ffprobe.exe -version"),
            ("/usr/bin/node", ["node", "-v"]),
            (sys.executable, None),
        ]:
            offline_audit("subprocess.Popen", args)

    def test_network_event_rules(self):
        for event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "urllib.Request"):
            with self.subTest(event=event), self.assertRaises(AssertionError):
                offline_audit(event, ())
