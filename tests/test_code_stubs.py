"""brixbot/__init__.pyi: the editor's view of `from brixbot import *` (brixbot_app/code_stubs.py)."""

import ast

from brixbot_app import code_api as A
from brixbot_app import code_stubs


def test_the_stub_is_up_to_date():
    assert code_stubs.STUB_PATH.read_text(encoding="utf-8") == code_stubs.render(), \
        "brixbot/__init__.pyi is out of date: run python -m brixbot_app.code_stubs"


def test_the_stub_declares_everything_a_program_imports():
    tree = ast.parse(code_stubs.render())
    names = {n.name for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef))}
    exported = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                    and n.targets[0].id == "__all__")
    assert exported == list(A.__all__) and set(A.__all__) <= names
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    for name, cls in A.COMPONENT_CLASSES.items():
        methods = {f.name for f in classes[name].body if isinstance(f, ast.FunctionDef)}
        assert {k.name for k in cls.SPEC.commands} <= methods, name
        assert {f"setOn{e.name[0].upper()}{e.name[1:]}" for e in cls.SPEC.events} <= methods, name
