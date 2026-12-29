"""Portable entry point for Codex, Antigravity and a normal Python terminal."""

import sys

sys.dont_write_bytecode = True
if sys.version_info < (3, 10):
    raise SystemExit("JingXu requires Python 3.10+")
from jx.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
