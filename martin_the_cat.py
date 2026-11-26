"""Starts Martin the Cat. Run:  python martin_the_cat.py   (or build the .exe with "Build EXE.bat")."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from martin.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
