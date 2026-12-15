"""Code mode in the window: the Code box, the code editor dock, and the program run.

CodeController(window) owns:
  - the "Code" group box at the top (Generate code / Edit / Open in IDE),
    shown only in Code mode;
  - a dock with a plain text editor for the program (Save writes the file);
  - a file watcher: when the program changes on disk (this editor or an
    outside IDE), it is rescanned and what it uses of the hub goes into the
    project (modes.code.set_scan, through doc.apply), which regenerates the
    hub proxies;
  - the run: prepare() rescans before Run, load() loads the program for the
    rebuilt app side, begin() / stop() / tick() follow it (code_runtime.CodeRun).

The program file is the project's "code"."file", relative to the project file
(default: <project name>.py beside it), so the project must be saved first.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QDockWidget, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..code_runtime import CodeRun
from ..engine.runtime import Program
from ..modes import code as C
from ..modes import mode_of


class CodeController:
    def __init__(self, window):
        self.w = window
        self.run: CodeRun | None = None

        self.box = QGroupBox("Code")
        bl = QHBoxLayout(self.box)
        self.btn_generate = QPushButton("Generate code")
        self.btn_generate.setToolTip("write the program file, or add the handlers it is missing")
        self.btn_edit = QPushButton("Edit")
        self.btn_ide = QPushButton("Open in IDE")
        self.btn_generate.clicked.connect(self.generate)
        self.btn_edit.clicked.connect(self.edit)
        self.btn_ide.clicked.connect(self.open_in_ide)
        for b in (self.btn_generate, self.btn_edit, self.btn_ide):
            bl.addWidget(b)
        self.box.setVisible(False)

        self.editor = QPlainTextEdit()
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(10)
        self.editor.setFont(font)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setTabStopDistance(4 * self.editor.fontMetrics().horizontalAdvance(" "))
        self.editor.modificationChanged.connect(self._update_title)
        self.path_label = QLabel()
        self.btn_save = QPushButton("Save")
        self.btn_save.clicked.connect(self.save)
        self.btn_revert = QPushButton("Reload")
        self.btn_revert.clicked.connect(lambda: self._load_editor(force=True))
        holder = QWidget()
        vl = QVBoxLayout(holder)
        vl.setContentsMargins(4, 4, 4, 4)
        hl = QHBoxLayout()
        hl.addWidget(self.path_label, 1)
        hl.addWidget(self.btn_revert)
        hl.addWidget(self.btn_save)
        vl.addLayout(hl)
        vl.addWidget(self.editor, 1)
        self.dock = QDockWidget("Code", window)
        self.dock.setObjectName("code")
        self.dock.setWidget(holder)
        self.dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable
                              | QDockWidget.DockWidgetFeature.DockWidgetClosable
                              | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        window.tabifyDockWidget(window.dock, self.dock)
        self.dock.hide()

        self.watcher = QFileSystemWatcher()
        self.watcher.fileChanged.connect(self._file_changed)
        self._debounce = QTimer()
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(200)
        self._debounce.timeout.connect(self._outside_change)

    # ---------------------------------------------------------------- state
    @property
    def active(self) -> bool:
        return mode_of(self.w.doc.data).name == "code"

    @property
    def path(self) -> Path | None:
        """The program file, or None while the project is unsaved."""
        proj = self.w.project.path
        if proj is None:
            return None
        name = C.description(self.w.doc.data).get("file") or f"{Path(proj).stem}.py"
        return (Path(proj).parent / name).resolve()

    def refresh(self) -> None:
        """After any project change: show / hide, and watch the current file."""
        on = self.active
        self.box.setVisible(on)
        if not on:
            self.dock.hide()
            self._watch(None)
            return
        p = self.path
        self._watch(p if p is not None and p.exists() else None)
        idle = not self.w.running and not self.w.busy
        self.btn_generate.setEnabled(idle)
        self.btn_edit.setEnabled(p is not None and p.exists())
        self.btn_ide.setEnabled(p is not None and p.exists())
        self.editor.setReadOnly(self.w.running)

    def _watch(self, p: Path | None) -> None:
        files = self.watcher.files()
        if files:
            self.watcher.removePaths(files)
        if p is not None:
            self.watcher.addPath(str(p))

    # ---------------------------------------------------------------- actions
    def _need_path(self) -> Path | None:
        if self.w.project.path is None:
            self.w.ask("Code", "Save the project first: the program is kept in a file beside it.",
                       QMessageBox.StandardButton.Ok, QMessageBox.StandardButton.Ok)
            if not self.w.action_save():
                return None
        return self.path

    def generate(self) -> None:
        """Write the program (or add its missing handlers) and record its file name."""
        p = self._need_path()
        if p is None or not self.w._can_edit():
            return
        if self.editor.document().isModified():
            self.save()
        try:
            old = p.read_text(encoding="utf-8") if p.exists() else None
            text = C.stub(self.w.doc.data, old)
        except (OSError, SyntaxError, ValueError) as exc:
            self.w.log(f"cannot generate code: {exc}", "error")
            return
        if text != old:
            p.write_text(text, encoding="utf-8")
            self.w.log(f"{'updated' if old else 'wrote'} {p}", "ok")
        else:
            self.w.log(f"{p.name}: every handler is there already")
        name = os.path.relpath(p, Path(self.w.project.path).parent)
        self.w.doc.apply("code file", lambda d: d.setdefault("code", {}).__setitem__("file", name))
        self.rescan()
        self._load_editor(force=True)
        self.edit()

    def edit(self) -> None:
        p = self.path
        if p is None or not p.exists():
            self.generate()
            return
        self._load_editor()
        self.dock.show()
        self.dock.raise_()

    def open_in_ide(self) -> None:
        p = self.path
        if p is None or not p.exists():
            return
        try:
            os.startfile(str(p))                    # the file's associated editor (Windows)
        except (AttributeError, OSError) as exc:
            self.w.log(f"cannot open {p}: {exc}", "error")

    def save(self) -> None:
        p = self.path
        if p is None:
            return
        p.write_text(self.editor.toPlainText(), encoding="utf-8")
        self.editor.document().setModified(False)
        self.w.log(f"saved {p.name}", "ok")
        self.rescan()

    def _load_editor(self, force: bool = False) -> None:
        p = self.path
        if p is None or not p.exists():
            return
        if self.editor.document().isModified() and not force:
            return
        self.editor.setPlainText(p.read_text(encoding="utf-8"))
        self.editor.document().setModified(False)
        self._update_title()

    def _update_title(self, *_args) -> None:
        p = self.path
        mod = " *" if self.editor.document().isModified() else ""
        self.path_label.setText(f"{p.name if p else '(unsaved project)'}{mod}")
        self.dock.setWindowTitle(f"Code - {p.name}{mod}" if p else "Code")

    # ---------------------------------------------------------------- scan
    def rescan(self) -> bool:
        """Scan the program and store what it uses (one undo step, only if it changed).
        False when the file is missing."""
        p = self.path
        if p is None or not p.exists():
            return False
        uses = C.scan(p.read_text(encoding="utf-8"), self.w.doc.data)
        self.w.doc.apply("code changed", lambda d: C.set_scan(d, uses))
        for problem in uses.problems:
            self.w.log(f"{p.name} {problem}", "warn")
        return True

    def _file_changed(self, _path: str) -> None:
        self._debounce.start()                      # editors often write in several steps

    def _outside_change(self) -> None:
        p = self.path
        if p is not None and p.exists():
            self._watch(p)                          # some editors replace the file: watch it again
            if self.w.running:
                self.w.log(f"{p.name} changed - it takes effect on the next Run", "warn")
                return
            self.rescan()
            if not self.editor.document().isModified():
                self._load_editor(force=True)

    # ---------------------------------------------------------------- run
    def prepare(self) -> bool:
        """Before Run: rescan, then load the program. False (reported) if it cannot run."""
        self.run = None
        p = self.path
        if p is None or not p.exists():
            self.w.log("Code mode: no program yet - use Generate code", "error")
            return False
        if self.editor.document().isModified():
            self.save()
        self.rescan()
        return True

    def load(self, app_program: Program) -> bool:
        """Load the program for this app side (before anything starts)."""
        p = self.path
        run = CodeRun(self.w.doc.data, app_program, p, lambda m: self.w.log(m),
                      lambda m: self.w.log(m, "error"))
        try:
            run.load()
        except Exception as exc:                    # syntax error, import error, no Program class
            self.w.log(f"{p.name}: {type(exc).__name__}: {exc}", "error")
            return False
        self.run = run
        return True

    def begin(self, now_ms: int) -> None:
        """The app side is running: hook it and call on_start."""
        if self.run is not None:
            self.run.start(now_ms)

    def stop(self) -> None:
        if self.run is not None:
            self.run.stop()
            self.run = None

    def tick(self, now_ms: int) -> None:
        if self.run is not None:
            self.run.tick(now_ms)
