"""Code mode: compiles a hub handler - a Python function - to a hub function.

The hub can't run Python, so a hub handler (socket.addHandler for an
APP_TO_HUB schema, a hub component's setOn<Event>) is never called: its
source is read and translated to the hub's function format (see
../hub/brixbot_hub/Brix_ConfigBuilder.hpp). Only a small subset translates:

  - the body is straight statements (a "basic" function), or one
    if / elif / else chain whose branches are straight statements (a
    "conditional" function); a docstring and `pass` are allowed;
  - a condition is `a OP b` (OP one of == != < <= > >=), or several joined by
    all-`and` or all-`or` (the hub joins them left to right, without
    precedence, so mixing them is refused);
  - a statement is a hub component command, `ledA.on()` / `motorA.setPercent(p)`;
    `comp.send<Event>(values...)`, e.g. `buttonA.sendRelease(duration_mS)`, sending
    the HUB_TO_APP schema named after the event (its "id" field is the
    component's id); or `socket.write("schema", ack, values...)`;
  - a value is one of the handler's parameters, a literal, or a module-level
    constant (a name bound to a number, string or bool when declaring).

Anything else raises HubCodeError with its line. The parameters are the
values the binding passes: a schema's value fields (common args, then args)
or a hub event's values; only their number is checked, their names are the
handler's own.

No Qt.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Callable

from .. import code_api as A
from ..engine.specs import NONE, VARIADIC

OPERATORS = {ast.Eq: "equal", ast.NotEq: "notequal", ast.Gt: "greaterthan", ast.GtE: "greaterthanorequal",
             ast.Lt: "lessthan", ast.LtE: "lessthanorequal"}
_SYMBOLS = {ast.Eq: "==", ast.NotEq: "!=", ast.Gt: ">", ast.GtE: ">=", ast.Lt: "<", ast.LtE: "<="}
_STRING_METHODS = {"strip", "trim", "lstrip", "rstrip", "lower", "upper"}


class HubCodeError(A.CodeError):
    def __init__(self, line: int | None, message: str):
        super().__init__(message)
        self.line = line


@dataclass
class Compiled:
    function: dict                                  # the hub function's JSON (without id)
    commands: list = field(default_factory=list)    # (HubComponent, command name, condition text)
    messages: list = field(default_factory=list)    # (Socket, Schema)


def find_def(tree: ast.Module, fn: Callable) -> ast.FunctionDef:
    """The `def` of fn in the program's syntax tree (by its first line)."""
    code = getattr(fn, "__code__", None)
    name = getattr(fn, "__name__", "")
    if code is None or name == "<lambda>":
        raise HubCodeError(getattr(code, "co_firstlineno", None),
                           "a hub handler must be a def (a lambda can't be read back)")
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            first = min([node.lineno] + [d.lineno for d in node.decorator_list])
            if code.co_firstlineno in (first, node.lineno):
                return node
    raise HubCodeError(code.co_firstlineno, f"{name}: a hub handler must be defined in the program file")


def compile_handler(tree: ast.Module, fn: Callable, params: list[tuple[str, str]]) -> Compiled:
    """fn's hub function. params: (name, type) of each value the binding passes."""
    node = find_def(tree, fn)
    return _Compiler(node, fn, params).run()


class _Compiler:
    def __init__(self, node: ast.FunctionDef, fn: Callable, params: list[tuple[str, str]]):
        self.node, self.fn, self.params = node, fn, params
        self.globals: dict = getattr(fn, "__globals__", {})
        self.out = Compiled({})
        self.names: dict[str, int] = {}

    def error(self, node: ast.AST | None, message: str) -> HubCodeError:
        return HubCodeError(getattr(node, "lineno", None) or self.node.lineno, f"{self.node.name}: {message}")

    # ---------------------------------------------------------------- function
    def run(self) -> Compiled:
        a = self.node.args
        if a.vararg or a.kwarg or a.kwonlyargs or a.posonlyargs or a.defaults:
            raise self.error(self.node, "a hub handler takes plain parameters only")
        names = [p.arg for p in a.args]
        if len(names) != len(self.params):
            got = ", ".join(n for n, _ in self.params) or "none"
            raise self.error(self.node, f"takes {len(names)} parameter(s), but the hub passes "
                                        f"{len(self.params)} ({got})")
        self.names = {n: i for i, n in enumerate(names)}
        fn: dict = {"#name": self.node.name, "type": "basic"}
        if self.params:
            fn["args"] = [{"#name": n, "type": t} for n, t in self.params]
        body = self._body(self.node.body)
        if len(body) == 1 and isinstance(body[0], ast.If):
            fn["type"] = "conditional"
            fn["conditionBlock"] = {"conditionGroups": self._chain(body[0])}
        else:
            for st in body:
                if isinstance(st, ast.If):
                    raise self.error(st, "an if must be the handler's only statement (the hub runs "
                                         "either straight statements or one if / elif / else)")
            fn["operationBlock"] = [self._op(st, "") for st in body]
        self.out.function = fn
        return self.out

    @staticmethod
    def _body(stmts: list[ast.stmt]) -> list[ast.stmt]:
        out = []
        for i, st in enumerate(stmts):
            if isinstance(st, ast.Pass):
                continue
            if i == 0 and isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) \
                    and isinstance(st.value.value, str):
                continue                            # docstring
            out.append(st)
        return out

    def _chain(self, node: ast.If) -> list[dict]:
        groups = []
        kind = "if"
        while True:
            conds, connectors, text = self._test(node.test)
            g: dict = {"type": kind, "conditions": conds}
            if connectors:
                g["connectors"] = connectors
            g["onTrue"] = self._branch(node.body, text)
            groups.append(g)
            rest = self._body(node.orelse)
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
                node, kind = node.orelse[0], "elif"
                continue
            if rest:
                groups.append({"type": "else", "onTrue": self._branch(rest, "else")})
            return groups

    def _branch(self, stmts: list[ast.stmt], text: str) -> list[dict]:
        out = []
        for st in self._body(stmts):
            if isinstance(st, ast.If):
                raise self.error(st, "the hub can't nest an if: join the conditions with and, or use elif")
            out.append(self._op(st, text))
        return out

    # ---------------------------------------------------------------- conditions
    def _test(self, test: ast.expr) -> tuple[list[dict], list[str], str]:
        if isinstance(test, ast.BoolOp):
            joiner = "and" if isinstance(test.op, ast.And) else "or"
            conds, texts = [], []
            for v in test.values:
                if isinstance(v, ast.BoolOp):
                    raise self.error(v, "the hub joins conditions left to right: use only and, or only or, "
                                        "in one condition")
                c, t = self._compare(v)
                conds.append(c)
                texts.append(t)
            return conds, [joiner] * (len(conds) - 1), f" {joiner} ".join(texts)
        c, t = self._compare(test)
        return [c], [], t

    def _compare(self, node: ast.expr) -> tuple[dict, str]:
        if not isinstance(node, ast.Compare) or len(node.ops) != 1 or type(node.ops[0]) not in OPERATORS:
            raise self.error(node, "a hub condition compares two values: a == b, a != b, a < b, a <= b, "
                                   "a > b or a >= b")
        c: dict = {}
        texts = []
        for side, expr in (("left", node.left), ("right", node.comparators[0])):
            ref = self._value(expr)
            if "argIndex" in ref:
                c[f"{side}Var"] = ref
            else:
                c[f"{side}FixedVal"] = ref["fixedVal"]
            texts.append(ast.unparse(expr))
        if "leftVar" not in c and "rightVar" not in c:
            raise self.error(node, "a hub condition needs a parameter on one side")
        c["operator"] = OPERATORS[type(node.ops[0])]
        return c, f"{texts[0]} {_SYMBOLS[type(node.ops[0])]} {texts[1]}"

    # ---------------------------------------------------------------- values
    def _value(self, expr: ast.expr) -> dict:
        if isinstance(expr, ast.Name):
            if expr.id in self.names:
                return {"argIndex": self.names[expr.id]}
            if expr.id in self.globals:
                v = self.globals[expr.id]
                if isinstance(v, (bool, int, float, str)):
                    return {"fixedVal": v}
                raise self.error(expr, f"{expr.id} is not a value the hub can use (a parameter, a literal "
                                       "or a constant)")
            raise self.error(expr, f"{expr.id} is not defined (the hub sees the handler's parameters and "
                                   "the module's constants)")
        if isinstance(expr, ast.Constant) and isinstance(expr.value, (bool, int, float, str)):
            return {"fixedVal": expr.value}
        if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.USub) and isinstance(expr.operand, ast.Constant) \
                and isinstance(expr.operand.value, (int, float)) and not isinstance(expr.operand.value, bool):
            return {"fixedVal": -expr.operand.value}
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr in _STRING_METHODS:
            raise self.error(expr, f".{expr.func.attr}() can't run on the hub; char fields have no padding, "
                                   "so compare them as they are, e.g. id == 'A'")
        raise self.error(expr, f"{ast.unparse(expr)}: the hub takes a parameter, a literal or a constant here")

    # ---------------------------------------------------------------- statements
    def _send_event(self, call: ast.Call, owner_name: str, owner: "A.HubComponent", ev: "A.HubEvent") -> dict:
        """comp.send<Event>(values...): send the event's HUB_TO_APP schema; its "id" field is
        the component's id, the others take the values in order."""
        schema = owner.eventSchemas.get(ev.name)
        if schema is None:
            raise self.error(call, f"{owner_name}.{ev.method}(): no schema - give {owner_name} a socket with a "
                                   f"HUB_TO_APP schema {ev.name!r} (socket=...), or call "
                                   f"setSchema({ev.name!r}, <a HUB_TO_APP schema>)")
        values = iter(call.args)
        others = [f.name for f in schema.fields if f.name != "id"]
        if len(call.args) != len(others):
            raise self.error(call, f"{owner_name}.{ev.method} takes {len(others)} value(s) "
                                   f"({', '.join(others) or 'none'}), got {len(call.args)}")
        args = [{"fixedVal": owner.id} if f.name == "id" else self._value(next(values)) for f in schema.fields]
        sock = schema.socket
        self.out.messages.append((sock, schema))
        return {"type": "message", "protocol": sock.protocol, "schema": sock.schemas.index(schema), "args": args}

    def _op(self, st: ast.stmt, cond: str) -> dict:
        if not (isinstance(st, ast.Expr) and isinstance(st.value, ast.Call)
                and isinstance(st.value.func, ast.Attribute) and isinstance(st.value.func.value, ast.Name)):
            raise self.error(st, f"the hub can't run {_kind(st)}: a hub handler calls hub component commands "
                                 "(ledA.on()), comp.send<Event>(...) and socket.write(...)")
        call = st.value
        if call.keywords:
            raise self.error(call, "the hub takes positional values only")
        owner_name, attr = call.func.value.id, call.func.attr
        owner = self.globals.get(owner_name)
        if isinstance(owner, A.HubComponent) and isinstance(getattr(owner, attr, None), A.HubEvent):
            return self._send_event(call, owner_name, owner, getattr(owner, attr))
        if isinstance(owner, A.HubComponent):
            cmd = getattr(owner, attr, None)
            if not isinstance(cmd, A.HubCommand):
                sends = ", ".join(f"send{e.name[0].upper()}{e.name[1:]}" for e in owner.SPEC.events)
                hint = f" (it sends: {sends})" if sends and attr.startswith("send") else ""
                raise self.error(call, f"{owner_name} has no command {attr!r}{hint}")
            spec = cmd.spec
            if spec.ret_type != NONE:
                raise self.error(call, f"{owner_name}.{attr}() returns a value, which a hub handler can't use")
            if spec.num_in != VARIADIC and len(call.args) != spec.num_in:
                raise self.error(call, f"{owner_name}.{attr} takes {spec.num_in} value(s), got {len(call.args)}")
            op = {"type": "command", "componentType": owner.type, "componentId": owner.id, "commandId": spec.id}
            if call.args:
                op["inArgs"] = [self._value(a) for a in call.args]
            self.out.commands.append((owner, attr, cond))
            return op
        if isinstance(owner, A.Socket) and attr == "write":
            if len(call.args) < 2:
                raise self.error(call, f"{owner_name}.write takes the schema, ack and the values")
            sc_node = call.args[0]
            if isinstance(sc_node, ast.Constant) and isinstance(sc_node.value, str):
                key = sc_node.value
            elif isinstance(sc_node, ast.Name) and isinstance(self.globals.get(sc_node.id), A.Schema):
                key = self.globals[sc_node.id]
            elif (isinstance(sc_node, ast.Call) and isinstance(sc_node.func, ast.Attribute)
                  and sc_node.func.attr == "schema" and isinstance(sc_node.func.value, ast.Name)
                  and self.globals.get(sc_node.func.value.id) is owner and len(sc_node.args) == 1
                  and isinstance(sc_node.args[0], ast.Constant) and isinstance(sc_node.args[0].value, str)):
                key = sc_node.args[0].value             # sock.schema("press")
            else:
                raise self.error(sc_node, "the schema is its name, e.g. \"press\", a schema variable, "
                                          "or socket.schema(\"press\")")
            try:
                schema = owner.schema(key)
            except A.CodeError as exc:
                raise self.error(sc_node, str(exc)) from None
            if schema.direction != A.Schema.Direction.HUB_TO_APP:
                raise self.error(call, f"the hub sends HUB_TO_APP schemas; {schema.name!r} is APP_TO_HUB")
            values = call.args[2:]
            if len(values) != len(schema.fields):
                names = ", ".join(f.name for f in schema.fields) or "none"
                raise self.error(call, f"{owner.protocol} {schema.name} takes {len(schema.fields)} value(s) "
                                       f"({names}), got {len(values)}")
            self.out.messages.append((owner, schema))
            return {"type": "message", "protocol": owner.protocol, "schema": owner.schemas.index(schema),
                    "args": [self._value(v) for v in values]}
        if isinstance(owner, A.AppComponent):
            raise self.error(call, f"{owner_name} is an app component: the hub can't call it (send a "
                                   "HUB_TO_APP schema and handle it in the app)")
        raise self.error(call, f"the hub can't run {owner_name}.{attr}(): a hub handler calls hub component "
                               "commands (ledA.on()), comp.send<Event>(...) and socket.write(...)")


def _kind(st: ast.stmt) -> str:
    names = {ast.Assign: "an assignment", ast.AugAssign: "an assignment", ast.For: "a loop",
             ast.While: "a loop", ast.Return: "return", ast.Try: "try", ast.With: "with"}
    if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call):
        return f"{ast.unparse(st.value.func)}()"
    return names.get(type(st), type(st).__name__)
