"""A caller (MCP / a client) may name a model only within the user's choice.

`Session.call("run_task")` is the MCP/control path: it runs the caller's
provider and decider strings. They must be the configured specs, the scripted
fake, or a local loopback server; another cloud vendor is refused before a
task starts (and never silently replaced).
"""

import asyncio
import json

import pytest
from mcp.client import Client

from freefall.config import Config
from freefall.mcp import build
from freefall.server.session import Session


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append(json.loads(msg) if isinstance(msg, str) else msg)


class ReachedBrain(Exception):
    """The validation passed and Session.start reached Brain construction."""


def session(**cfg):
    return Session(Config(**cfg), ws=FakeWS())


def reached(*args, **kwargs):
    raise ReachedBrain()


def clear_local_env(monkeypatch):
    for vendor in ("OLLAMA", "LMSTUDIO", "VLLM", "OPENAI_COMPATIBLE"):
        monkeypatch.delenv(f"FREEFALL_{vendor}_BASE_URL", raising=False)


def test_mcp_run_task_cannot_switch_to_an_unconfigured_cloud_provider():
    async def run():
        s = session(provider="ollama:qwen2.5vl:7b", decider="local")
        try:
            with pytest.raises(ValueError, match="not allowed"):
                await s.call("run_task", text="hi", provider="openai:gpt-6-luna")
            assert s.job is None and s.current is None
            assert s.tasks.list() == []
        finally:
            await s.close()

    asyncio.run(run())


def test_mcp_tool_refuses_an_unconfigured_cloud_provider():
    async def run():
        s = session(provider="ollama:qwen2.5vl:7b", decider="local")
        try:
            async with Client(build(s)) as c:
                result = await c.call_tool("freefall_run_task", {"text": "hi", "provider": "openai:gpt-6-luna"})
                assert result.is_error
                assert "not allowed" in result.content[0].text
                assert s.job is None and s.tasks.list() == []
        finally:
            await s.close()

    asyncio.run(run())


def test_configured_provider_and_decider_are_accepted():
    async def run():
        s = session(provider="openai:gpt-6-luna", decider="openai:gpt-6-luna")
        s.brain = reached
        try:
            with pytest.raises(ReachedBrain):
                await s.call("run_task", text="hi", provider="openai:gpt-6-luna", decider="openai:gpt-6-luna")
            assert s.job is None
            # Vendor case and surrounding whitespace do not make it a new spec.
            with pytest.raises(ReachedBrain):
                await s.call("run_task", text="hi", provider="OpenAI: gpt-6-luna")
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "provider",
    ["ollama:qwen3-vl", "lmstudio:qwen3-vl", "vllm:qwen3-vl", "openai-compatible:qwen3-vl", "fake:anything"],
)
def test_local_and_fake_providers_are_allowed(monkeypatch, provider):
    clear_local_env(monkeypatch)

    async def run():
        s = session(provider="openai:gpt-6-luna", decider="local")
        s.brain = reached
        try:
            with pytest.raises(ReachedBrain):
                await s.call("run_task", text="hi", provider=provider)
            assert s.job is None
        finally:
            await s.close()

    asyncio.run(run())


def test_a_local_vendor_on_a_remote_address_is_not_allowed(monkeypatch):
    clear_local_env(monkeypatch)
    monkeypatch.setenv("FREEFALL_OLLAMA_BASE_URL", "https://models.example/v1")
    monkeypatch.setenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", "https://models.example/v1")

    async def run():
        s = session(provider="openai:gpt-6-luna", decider="local")
        try:
            for provider in ("ollama:qwen3-vl", "openai-compatible:qwen3-vl"):
                with pytest.raises(ValueError, match="not allowed"):
                    await s.call("run_task", text="hi", provider=provider)
            assert s.job is None
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "provider",
    ["", "   ", "ollama:", "nope:x", "openai:gpt-6-luna", "ollama:qwen\nmore", "a" * 300],
)
def test_unknown_or_malformed_provider_specs_are_refused(provider):
    async def run():
        s = session(provider="ollama:qwen3-vl", decider="local")
        try:
            with pytest.raises(ValueError):
                await s.call("run_task", text="hi", provider=provider)
            assert s.job is None
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("decider", ["fake", "local", "heuristic", "none", "structured:ollama:qwen3-vl"])
def test_local_or_fake_deciders_are_allowed(monkeypatch, decider):
    clear_local_env(monkeypatch)

    async def run():
        s = session(provider="openai:gpt-6-luna", decider="local")
        s.brain = reached
        try:
            with pytest.raises(ReachedBrain):
                await s.call("run_task", text="hi", decider=decider)
            assert s.job is None
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "decider",
    ["openai:gpt-6-luna", "jev", "structured:openai:gpt-6-luna", "structured:", "nope:x", "", "   "],
)
def test_cloud_or_malformed_deciders_are_refused(decider):
    async def run():
        s = session(provider="openai:gpt-6-luna", decider="local")
        try:
            with pytest.raises(ValueError):
                await s.call("run_task", text="hi", decider=decider)
            assert s.job is None
        finally:
            await s.close()

    asyncio.run(run())


def test_configured_cloud_decider_is_accepted():
    async def run():
        s = session(provider="ollama:qwen3-vl", decider="openai:gpt-6-luna")
        s.brain = reached
        try:
            with pytest.raises(ReachedBrain):
                await s.call("run_task", text="hi", decider="openai:gpt-6-luna")
            assert s.job is None
        finally:
            await s.close()

    asyncio.run(run())


def test_live_start_refuses_an_unconfigured_provider(monkeypatch):
    async def run():
        s = session(provider="fake:demo", decider="local", live_provider="gemini-live:gemini-4-live")
        try:
            with pytest.raises(ValueError, match="not allowed"):
                await s.live_start(provider="openai-realtime:gpt-realtime")
            assert s.live is None
            states = [e for e in s.ws.sent if e["type"] == "live.state"]
            assert states and states[-1]["data"]["on"] is False
            assert "not allowed" in states[-1]["data"]["error"]
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("provider", ["", "openai-realtime:gpt-realtime", "nope:x"])
def test_live_start_refuses_malformed_or_foreign_live_providers(provider):
    async def run():
        s = session(provider="fake:demo", decider="local", live_provider="gemini-live:gemini-4-live")
        try:
            with pytest.raises(ValueError):
                await s.live_start(provider=provider)
            assert s.live is None
        finally:
            await s.close()

    asyncio.run(run())


def test_configured_live_provider_is_accepted(monkeypatch):
    def backend(*args, **kwargs):
        raise ReachedBrain()

    monkeypatch.setattr("freefall.live.make_backend", backend)

    async def run():
        s = session(provider="fake:demo", decider="local", live_provider="fake:fixture")
        try:
            with pytest.raises(ReachedBrain):
                await s.live_start(provider="fake:fixture")
        finally:
            await s.close()

    asyncio.run(run())
