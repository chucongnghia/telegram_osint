#!/usr/bin/env python3
"""Run the packaged CLI directly from this checkout."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
sys.pycache_prefix = str(Path(__file__).resolve().parent / ".cache" / "python")
from telegram_demo.launcher import main

if __name__ == "__main__":
    sys.exit(main())
