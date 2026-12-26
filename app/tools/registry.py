"""Tool registration and execution framework.

Tools are discrete, explicitly registered callable units the LangGraph
agent may invoke. Every tool declares a Pydantic input schema; inputs
are validated before execution. Tool results and errors are logged to
the tool_execution_logs table.

Design constraints (Phase 2):
- No Home Assistant device control.
- No MQTT, serial, GPIO, shell, or unrestricted filesystem access.
- Each tool has a configurable execution timeout.
- All tool logic is synchronous Python and runs via asyncio.to_thread.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, ValidationError

log = logging.getLogger("salt.tools")


class ToolResult:
    """The outcome of one tool execution."""

    def __init__(self, tool_name: str, success: bool,
                 output: Any = None, error: str | None = None,
                 duration_ms: int = 0) -> None:
        self.tool_name = tool_name
        self.success = success
        self.output = output
        self.error = error
        self.duration_ms = duration_ms

    def to_dict(self) -> dict:
        return {
            "tool": self.tool_name,
            "success": self.success,
            "output": self.output,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


class BaseTool(ABC):
    """Interface every SALT tool must implement."""

    #: Registry name: lowercase, underscored.
    name: str = "base_tool"
    #: Short description shown in logs and future tool-use prompts.
    description: str = ""
    #: Pydantic model for the input payload.
    input_schema: type[BaseModel] = BaseModel
    #: Maximum execution time in seconds.
    timeout: float = 10.0

    @abstractmethod
    def execute(self, validated_input: BaseModel) -> Any:
        """Run the tool synchronously; called via asyncio.to_thread."""
        raise NotImplementedError


class ToolRegistry:
    """Central registry of registered tools."""

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        if tool.name in self._tools:
            log.warning("Replacing existing tool '%s'", tool.name)
        self._tools[tool.name] = tool
        log.info("Tool registered: %s", tool.name)

    def available(self) -> list[str]:
        return sorted(self._tools)

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    async def execute(
        self, name: str, raw_input: dict,
        db=None,  # Database instance for logging
    ) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                tool_name=name, success=False,
                error=f"Tool '{name}' is not registered."
            )

        try:
            validated = tool.input_schema.model_validate(raw_input)
        except ValidationError as exc:
            err = f"Input validation failed: {exc.error_count()} error(s)"
            log.warning("Tool %s validation error: %s", name, exc)
            return ToolResult(tool_name=name, success=False, error=err)

        start = time.monotonic()
        output = None
        error = None
        try:
            output = await asyncio.wait_for(
                asyncio.to_thread(tool.execute, validated),
                timeout=tool.timeout,
            )
            success = True
        except asyncio.TimeoutError:
            error = f"Tool '{name}' timed out after {tool.timeout}s."
            success = False
            log.warning(error)
        except Exception as exc:  # noqa: BLE001
            error = f"Tool '{name}' raised {exc.__class__.__name__}: {exc}"
            success = False
            log.warning(error)

        duration_ms = int((time.monotonic() - start) * 1000)

        if db is not None:
            try:
                await db.tool_logs.log(
                    tool_name=name,
                    input_json=json.dumps(raw_input, default=str),
                    output_json=json.dumps(output, default=str) if success else None,
                    error=error,
                    duration_ms=duration_ms,
                )
            except Exception:  # noqa: BLE001
                pass  # logging must never break the caller

        return ToolResult(
            tool_name=name, success=success, output=output,
            error=error, duration_ms=duration_ms,
        )
