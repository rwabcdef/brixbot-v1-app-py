"""The BrixBot logo: the window / taskbar icon and themed logo pixmaps.

The SVGs in `brixbot_app/resources` are copies of the hub repo's `logo/`
(hub is the master project); re-copy them if the logo changes there. Each is
one colour on a transparent background with the face cut out, so:

  - in the window, the logo takes the theme's text colour (black on Light,
    white on Dark) - see `pixmap()`;
  - the window icon is a white robot on a dark rounded tile, so it shows on
    both light and dark taskbars - see `app_icon()`.

Each colour comes with and without the 7-segment "brixbot" on the body. The
name can't be read below about 128 px, so small uses (the toolbar logo, the
icon) take the version without it.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

RESOURCES = Path(__file__).resolve().parents[1] / "resources"
BLACK = "black"
WHITE = "white"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
ICON_TILE = "#161b22"           # the Dark theme's paper colour
APP_ID = "BrixBot.App"          # Windows taskbar grouping / icon


def svg_path(colour: str, name: bool = True) -> Path:
    return RESOURCES / f"logo-{colour}{'' if name else '-noname'}.svg"


def _render(colour: str, w: int, h: int, rect: QRectF | None = None, bg: str | None = None,
            name: bool = True) -> QPixmap:
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if bg:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(QRectF(0, 0, w, h), w * 0.2, h * 0.2)
    QSvgRenderer(str(svg_path(colour, name))).render(p, rect or QRectF(0, 0, w, h))
    p.end()
    return pm


def pixmap(height: int, colour: str = BLACK, dpr: float = 1.0, name: bool = True) -> QPixmap:
    """The logo `height` logical px high, for a screen with device pixel ratio `dpr`;
    `name` False gives the version without "brixbot" on the body."""
    vb = QSvgRenderer(str(svg_path(colour, name))).viewBoxF()
    h = max(1, round(height * dpr))
    w = max(1, round(h * vb.width() / vb.height()))
    pm = _render(colour, w, h, name=name)
    pm.setDevicePixelRatio(dpr)
    return pm


def colour_for(theme_name: str) -> str:
    return WHITE if theme_name == "dark" else BLACK


def app_icon() -> QIcon:
    """White robot (without the name) on a dark rounded square, at the usual icon sizes."""
    vb = QSvgRenderer(str(svg_path(WHITE, False))).viewBoxF()
    icon = QIcon()
    for s in ICON_SIZES:
        h = s * 0.8                                    # 10% margin top and bottom
        w = h * vb.width() / vb.height()
        icon.addPixmap(_render(WHITE, s, s, QRectF((s - w) / 2, (s - h) / 2, w, h), ICON_TILE, name=False))
    return icon


def set_windows_app_id() -> None:
    """Without its own AppUserModelID, Windows shows python.exe's icon in the taskbar."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError, OSError):
            pass
