"""Built-in read-only tools registered at startup.

Phase 2 ships two safe, information-only tools to demonstrate the
framework. No device control, no shell, no filesystem writes.
"""

from __future__ import annotations

import datetime

from pydantic import BaseModel

from .registry import BaseTool, ToolRegistry


class _EmptyInput(BaseModel):
    pass


class CurrentTimeTool(BaseTool):
    name = "get_current_time"
    description = "Returns the current date and time (UTC and local offset)."
    input_schema = _EmptyInput
    timeout = 2.0

    def execute(self, validated_input: _EmptyInput) -> dict:
        now = datetime.datetime.now(datetime.timezone.utc)
        return {
            "utc": now.isoformat(),
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M:%S"),
            "day_of_week": now.strftime("%A"),
        }


class SALTVersionTool(BaseTool):
    name = "get_salt_version"
    description = "Returns SALT AI Core version information."
    input_schema = _EmptyInput
    timeout = 2.0

    def execute(self, validated_input: _EmptyInput) -> dict:
        return {
            "app": "SALT AI Core",
            "phase": "2",
            "version": "2.0.0",
        }


def register_builtin_tools(registry: ToolRegistry) -> None:
    registry.register(CurrentTimeTool())
    registry.register(SALTVersionTool())
