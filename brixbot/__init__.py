"""The import name of Code mode programs: `from brixbot import Program`.

The API lives in brixbot_app.code_api; this package only re-exports it, so a
program reads as plain `brixbot` in an outside IDE (pip install -e makes it
importable there too).
"""

from brixbot_app.code_api import CodeError, Components, Program

__all__ = ["CodeError", "Components", "Program"]
