"""Tool registry and execution tests — Phase 2."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel

from app.tools.registry import BaseTool, ToolRegistry, ToolResult


def run(coro):
    return asyncio.run(coro)


class _EchoInput(BaseModel):
    text: str


class EchoTool(BaseTool):
    name = "echo"
    description = "Echoes input."
    input_schema = _EchoInput
    timeout = 2.0

    def execute(self, validated_input: _EchoInput) -> dict:
        return {"echo": validated_input.text}


class _SlowInput(BaseModel):
    pass


class SlowTool(BaseTool):
    name = "slow"
    description = "Times out."
    input_schema = _SlowInput
    timeout = 0.05

    def execute(self, validated_input: _SlowInput) -> dict:
        import time
        time.sleep(10)
        return {}


def test_register_and_list():
    registry = ToolRegistry()
    registry.register(EchoTool())
    assert "echo" in registry.available()


def test_execute_valid_input():
    registry = ToolRegistry()
    registry.register(EchoTool())
    result: ToolResult = run(registry.execute("echo", {"text": "hello"}))
    assert result.success is True
    assert result.output == {"echo": "hello"}


def test_execute_invalid_input():
    registry = ToolRegistry()
    registry.register(EchoTool())
    result = run(registry.execute("echo", {"wrong_field": 42}))
    assert result.success is False
    assert "validation" in result.error.lower()


def test_execute_unknown_tool():
    registry = ToolRegistry()
    result = run(registry.execute("nonexistent", {}))
    assert result.success is False


def test_execute_timeout():
    registry = ToolRegistry()
    registry.register(SlowTool())
    result = run(registry.execute("slow", {}))
    assert result.success is False
    assert "timed out" in result.error.lower()


def test_builtin_tools_registered():
    from app.tools.builtin import register_builtin_tools
    registry = ToolRegistry()
    register_builtin_tools(registry)
    assert "get_current_time" in registry.available()
    assert "get_salt_version" in registry.available()

    r = run(registry.execute("get_current_time", {}))
    assert r.success
    assert "utc" in r.output

    r2 = run(registry.execute("get_salt_version", {}))
    assert r2.success
    assert r2.output["phase"] == "2"
