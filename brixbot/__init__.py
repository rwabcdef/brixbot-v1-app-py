"""The import name of Code mode programs: `from brixbot import *`.

The API lives in brixbot_app.code_api; this package only re-exports it, so a
program reads as plain `brixbot` in an outside IDE (pip install -e makes it
importable there too).
"""

from brixbot_app.code_api import *  # noqa: F401,F403
from brixbot_app.code_api import __all__  # noqa: F401
