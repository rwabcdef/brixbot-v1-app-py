"""The logo: packaged SVGs render, the app icon has its sizes, and the
robots (banner and button row) follow the theme (black on Light, white on Dark)."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QSettings  # noqa: E402

from brixbot_app.gui import logo, theme  # noqa: E402
from brixbot_app.gui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _ink(pm):
    """The colour of the body above its lettering (solid logo ink)."""
    img = pm.toImage()
    return img.pixelColor(img.width() // 2, round(img.height() * 127 / 232))


@pytest.mark.parametrize("colour,rgb", [(logo.BLACK, (0, 0, 0)), (logo.WHITE, (255, 255, 255))])
def test_pixmap_renders_ink_on_transparent(qapp, colour, rgb):
    pm = logo.pixmap(232, colour)
    assert pm.height() == 232 and pm.width() == 200
    c = _ink(pm)
    assert (c.red(), c.green(), c.blue(), c.alpha()) == (*rgb, 255)
    assert pm.toImage().pixelColor(1, 1).alpha() == 0            # transparent background


def test_name_and_noname_versions(qapp):
    """"brixbot" is cut out of the body only in the version with the name."""
    def holes_in_body(pm):          # transparent pixels in the body brick (x 40..160, y 118..178 of 200 x 232)
        img = pm.toImage()
        return sum(img.pixelColor(x, y).alpha() == 0
                   for x in range(45 * 2, 155 * 2, 2) for y in range(122 * 2, 174 * 2, 2))
    assert holes_in_body(logo.pixmap(464, logo.BLACK, name=True)) > 100
    assert holes_in_body(logo.pixmap(464, logo.BLACK, name=False)) == 0
    for c in (logo.BLACK, logo.WHITE):
        assert logo.svg_path(c, False).is_file()


def test_app_icon_sizes(qapp):
    sizes = {s.width() for s in logo.app_icon().availableSizes()}
    assert set(logo.ICON_SIZES) <= sizes


def test_banner_robots_follow_theme(qapp, tmp_path, monkeypatch):
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(theme, "_settings", lambda: QSettings(ini, QSettings.Format.IniFormat))
    w = MainWindow()
    try:
        robots = [*w.banner_robots, w.logo_label]
        assert len(robots) == 3 and all(_ink(r.pixmap()).red() == 0 for r in robots)
        w.set_theme(theme.DARK_NAME)
        assert all(_ink(r.pixmap()).red() == 255 for r in robots)
    finally:
        w.close()
        theme.apply(theme.LIGHT_NAME)


def test_wordmark_is_the_logo_lettering(qapp):
    polys = logo.wordmark_polygons()
    assert len(polys) == logo.svg_path(logo.BLACK).read_text().count("<polygon")   # every segment of "brixbot"
    w, h = logo.wordmark_size()
    assert 3.5 < w / h < 4.5                                                       # one line of 7 letters


def test_wordmark_follows_theme(qapp, tmp_path, monkeypatch):
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(theme, "_settings", lambda: QSettings(ini, QSettings.Format.IniFormat))
    w = MainWindow()
    try:
        def lightest():
            img = w.wordmark.grab().toImage()
            return max(img.pixelColor(x, y).lightness() for x in range(img.width()) for y in range(img.height()))
        def darkest():
            img = w.wordmark.grab().toImage()
            return min(img.pixelColor(x, y).lightness() for x in range(img.width()) for y in range(img.height()))
        assert darkest() < 60                       # dark ink on Light
        w.set_theme(theme.DARK_NAME)
        assert lightest() > 200                     # light ink on Dark
    finally:
        w.close()
        theme.apply(theme.LIGHT_NAME)
