"""Code mode in the window: the Code box, the code editor dock, and the program run.

CodeController(window) owns:
  - the "Code" group box at the top: Generate code, Edit, Open in IDE, and
    below them how Generate code writes hub handlers ("shared handlers",
    default on; "events by socket.write", default off; saved in QSettings),
    shown only in Code mode;
  - a dock with a plain text editor for the program (Save writes the file);
  - a file watcher: when the program changes on disk (this editor or an
    outside IDE), it is declared again and what it declares replaces the
    project's generated items (modes.code.set_declared, through doc.apply);
  - Add in the columns (add_component): appends a declaration to the file;
  - the run: prepare() declares before Run, load() runs the program for the
    rebuilt app side, begin() / stop() / tick() follow it (code_runtime.CodeRun).

The program file is the project's "codeFile", relative to the project file
(default: <project name>.py beside it), so the project must be saved first.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox, QDockWidget, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..code_runtime import CodeRun
from ..engine.runtime import Program
from ..modes import code as C
from ..modes import mode_of
from . import theme


SHARED_KEY = "code/sharedHandlers"     # QSettings (theme._settings()): the "shared handlers" tick box
WRITE_KEY = "code/writeEvents"         # ... and "events by socket.write"


class CodeController:
    def __init__(self, window):
        self.w = window
        self.run: CodeRun | None = None

        self.box = QGroupBox("Code")
        box_l = QVBoxLayout(self.box)
        bl = QHBoxLayout()
        checks = QHBoxLayout()
        box_l.addLayout(bl)
        box_l.addLayout(checks)
        self.btn_generate = QPushButton("Generate code")
        self.btn_generate.setToolTip("write the program file from the components on screen, "
                                     "or add the ones it does not declare yet")
        self.btn_edit = QPushButton("Edit")
        self.btn_ide = QPushButton("Open in IDE")
        self.btn_generate.clicked.connect(self.generate)
        self.btn_edit.clicked.connect(self.edit)
        self.btn_ide.clicked.connect(self.open_in_ide)
        self.chk_shared = QCheckBox("shared handlers")
        self.chk_shared.setToolTip("Generate code: hub components of one socket share one handler per schema "
                                   "(an if / elif on id), so each schema uses one hub function")
        self.chk_shared.setChecked(theme._settings().value(SHARED_KEY, True, type=bool))
        self.chk_shared.toggled.connect(lambda on: theme._settings().setValue(SHARED_KEY, on))
        self.chk_write = QCheckBox("events by socket.write")
        self.chk_write.setToolTip("Generate code: a shared event handler is one socket.write(...) "
                                  "instead of an if / elif of comp.send<Event>(...) - shorter in the hub config")
        self.chk_write.setChecked(theme._settings().value(WRITE_KEY, False, type=bool))
        self.chk_write.toggled.connect(lambda on: theme._settings().setValue(WRITE_KEY, on))
        self.chk_write.setEnabled(self.chk_shared.isChecked())
        self.chk_shared.toggled.connect(self.chk_write.setEnabled)
        for b in (self.btn_generate, self.btn_edit, self.btn_ide):
            bl.addWidget(b)
        checks.addWidget(self.chk_shared)
        checks.addWidget(self.chk_write)
        checks.addStretch(1)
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
        name = C.code_file(self.w.doc.data) or f"{Path(proj).stem}.py"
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
        """Write the program (or add the components it does not declare) and record its file name."""
        p = self._need_path()
        if p is None or not self.w._can_edit():
            return
        if self.editor.document().isModified():
            self.save()
        try:
            old = p.read_text(encoding="utf-8") if p.exists() else None
            declared = C.declare(p, self.w.doc.data) if old is not None else None
            if declared is not None and declared.failed:
                backup = self._backup_name(p)
                r = self.w.ask("Generate code", f"{p.name} does not run:\n{declared.problems[0]}\n\n"
                               f"Write a new program declaring the components on screen? "
                               f"The old file is kept as {backup.name}.",
                               QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                               QMessageBox.StandardButton.Cancel)
                if r != QMessageBox.StandardButton.Ok:
                    self.w.log(f"cannot add to {p.name} until it runs: {declared.problems[0]}", "error")
                    return
                p.replace(backup)
                self.w.log(f"kept the old program as {backup.name}")
                old, declared = None, None
                text = C.stub(self.w.doc.data, None, None, generated=True, **self._style())
            else:
                text = C.stub(self.w.doc.data, old, declared, **self._style())
        except OSError as exc:
            self.w.log(f"cannot generate code: {exc}", "error")
            return
        if text != old:
            p.write_text(text, encoding="utf-8")
            self.w.log(f"{'updated' if old else 'wrote'} {p}", "ok")
        else:
            self.w.log(f"{p.name}: it declares every component already")
        name = os.path.relpath(p, Path(self.w.project.path).parent)
        self.w.doc.apply("code file", lambda d: C.set_code_file(d, name))
        self.declare()
        self._load_editor(force=True)
        self.edit()

    def _style(self) -> dict:
        """How Generate code writes hub handlers: the Code box's tick boxes."""
        return {"shared": self.chk_shared.isChecked(), "write_events": self.chk_write.isChecked()}

    @staticmethod
    def _backup_name(p: Path) -> Path:
        """robot.py -> robot.old.py (robot.old2.py ... when that exists)."""
        n = 1
        while True:
            q = p.with_name(f"{p.stem}.old{n if n > 1 else ''}{p.suffix}")
            if not q.exists():
                return q
            n += 1

    def add_socket(self) -> None:
        """Add > Socket in Code mode: append a socket skeleton to the program (then declare it)."""
        p = self.path
        if p is None or not p.exists():
            self.w.log("Code mode: sockets are declared in the program - use Generate code first", "warn")
            return
        if self.editor.document().isModified():
            self.save()
        declared = C.declare(p, self.w.doc.data)
        if declared.failed:
            self.w.log(f"cannot add to {p.name} until it runs: {declared.problems[0]}", "error")
            return
        p.write_text(C.add_socket_declaration(p.read_text(encoding="utf-8"), declared, self.w.doc.data),
                     encoding="utf-8")
        self.w.log(f"{p.name}: added a socket - fill it in (Edit)", "ok")
        self.declare()
        self._load_editor(force=True)
        self.edit()

    def add_component(self, side: str, ctype: str, slot) -> bool:
        """Add in Code mode: append the component's declaration to the program (then
        declare it). False when there is no program yet (the caller adds an ordinary
        component, which Generate code takes into the file later)."""
        p = self.path
        if p is None or not p.exists():
            return False
        if self.editor.document().isModified():
            self.save()
        source = p.read_text(encoding="utf-8")
        declared = C.declare(p, self.w.doc.data)
        if declared.failed:
            self.w.log(f"cannot add to {p.name} until it runs: {declared.problems[0]}", "error")
            return True
        text = C.add_declaration(source, declared, side, ctype, self.w.doc.data, slot)
        p.write_text(text, encoding="utf-8")
        self.w.log(f"{p.name}: added a {side} {ctype}", "ok")
        self.declare()
        self._load_editor(force=True)
        return True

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
        self.declare()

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

    # ---------------------------------------------------------------- declare
    def declare(self) -> bool:
        """Run the program to learn what it declares, and put that into the project
        (one undo step, only if it changed). False when the file is missing."""
        p = self.path
        if p is None or not p.exists():
            return False
        declared = C.declare(p, self.w.doc.data)
        self.w.doc.apply("code changed", lambda d: C.set_declared(d, declared))
        for problem in declared.problems:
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
            self.declare()
            if not self.editor.document().isModified():
                self._load_editor(force=True)

    # ---------------------------------------------------------------- run
    def prepare(self) -> bool:
        """Before Run: declare the program again. False (reported) if it cannot run."""
        self.run = None
        p = self.path
        if p is None or not p.exists():
            self.w.log("Code mode: no program yet - use Generate code", "error")
            return False
        if self.editor.document().isModified():
            self.save()
        self.declare()
        problems = C.description(self.w.doc.data).get("problems")
        if problems:
            self.w.log(f"{p.name} {problems[0]}", "error")
            return False
        return True

    def load(self, app_program: Program) -> bool:
        """Load the program for this app side (before anything starts)."""
        p = self.path
        run = CodeRun(app_program, p, lambda m: self.w.log(m), lambda m: self.w.log(m, "error"))
        try:
            run.load()
        except (Exception, SystemExit) as exc:      # the user's code (sys.exit() too)
            self.w.log(f"{p.name} {C.describe(exc, p)}", "error")
            return False
        self.run = run
        return True

    def begin(self, now_ms: int) -> None:
        """The app side is running: hook it and call the setOnStart callbacks."""
        if self.run is not None:
            self.run.start(now_ms)

    def stop(self) -> None:
        if self.run is not None:
            self.run.stop()
            self.run = None

    def tick(self, now_ms: int) -> None:
        if self.run is not None:
            self.run.tick(now_ms)
