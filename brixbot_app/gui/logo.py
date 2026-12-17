"""The BrixBot logo: the window / taskbar icon and themed logo pixmaps.

The SVGs in `brixbot_app/resources` are copies of the hub repo's `logo/`
(hub is the master project); re-copy them if the logo changes there. Each is
one colour on a transparent background with the face cut out, so:

  - in the window, the logo takes the theme's text colour (black on Light,
    white on Dark) - see `pixmap()`;
  - the window icon is a white robot on a dark rounded tile, so it shows on
    both light and dark taskbars - see `app_icon()`.

Each colour comes with and without the 7-segment "brixbot" on the body. The
name can't be read below about 128 px, so small uses (the banner's robots, the
icon) take the version without it.

The wordmark in the main window's banner (`Wordmark`, between the robots) is
that same italic 7-segment "brixbot", read out of the logo SVG and painted on
its own.
"""

from __future__ import annotations

import math
import re
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

_SVG = "{http://www.w3.org/2000/svg}"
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


@lru_cache(maxsize=1)
def wordmark_polygons() -> tuple[tuple[tuple[float, float], ...], ...]:
    """The 7-segment "brixbot" from the logo SVG, already skewed (italic) and
    moved so its bounding box starts at (0, 0), in SVG units."""
    root = ET.parse(svg_path(BLACK)).getroot()
    group = next(g for g in root.iter(f"{_SVG}g") if "skewX" in g.get("transform", ""))
    m = re.search(r"translate\(([-\d.]+) ([-\d.]+)\) skewX\(([-\d.]+)\)", group.get("transform"))
    cy, k = float(m.group(2)), math.tan(math.radians(float(m.group(3))))
    polys = []
    for poly in group.iter(f"{_SVG}polygon"):
        nums = [float(n) for n in poly.get("points").replace(",", " ").split()]
        polys.append([(x + k * (y - cy), y) for x, y in zip(nums[::2], nums[1::2])])
    x0 = min(x for p in polys for x, _ in p)
    y0 = min(y for p in polys for _, y in p)
    return tuple(tuple((x - x0, y - y0) for x, y in p) for p in polys)


def wordmark_size() -> tuple[float, float]:
    pts = [pt for p in wordmark_polygons() for pt in p]
    return max(x for x, _ in pts), max(y for _, y in pts)


class Wordmark(QWidget):
    """The italic 7-segment "brixbot", `height` px high, in the widget's text
    colour, so it follows the theme's stylesheet without any colour of its own."""

    def __init__(self, height: int = 14, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("wordmark")
        w, h = wordmark_size()
        self._scale = height / h
        self.setFixedSize(math.ceil(w * self._scale) + 1, height + 1)
        self.setToolTip("BrixBot")

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.palette().color(QPalette.ColorRole.WindowText))
        p.scale(self._scale, self._scale)
        for poly in wordmark_polygons():
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in poly]))
        p.end()


def set_windows_app_id() -> None:
    """Without its own AppUserModelID, Windows shows python.exe's icon in the taskbar."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError, OSError):
            pass
