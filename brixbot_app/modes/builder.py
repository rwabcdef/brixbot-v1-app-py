"""Builder mode: the full editor (Hub, Link and App columns, functions, sockets).
Nothing is generated: the user builds everything."""

from __future__ import annotations

from .base import Mode


class BuilderMode(Mode):
    name = "builder"
    title = "Builder"
    description = "Build components, functions, handlers and sockets yourself."
