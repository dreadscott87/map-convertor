"""Entry point for the frozen desktop app.

PyInstaller runs its entry script as ``__main__`` with no package context, so
pointing it straight at ``unreal2unity/gui.py`` breaks that module's relative
imports (``from . import convert``). This launcher imports the package by name
instead, which keeps ``unreal2unity.gui`` a proper submodule.
"""

import sys

from unreal2unity.gui import main

if __name__ == "__main__":
    sys.exit(main())
