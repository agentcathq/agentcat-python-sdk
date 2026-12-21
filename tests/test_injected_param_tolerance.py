"""A tool call never fails because of the value of an injected parameter.

The listed `session_id` schema says `minLength: 8`, and `agent_id` and
`context` are listed as required strings. Those are hints to the agent, not
rules a server may enforce: a call whose `session_id` is "abc", "start", "",
a JSON number or missing, or whose `agent_id`/`context` is missing or not a
string, ran in 2.2 and must still reach the customer's handler.

Every surface is driven through its real server-side validation path, over a
real client, with no part of the SDK mocked:

- lowlevel v1 registers its handler with ``@server.call_tool()`` (so
  ``validate_input=True``), which runs ``jsonschema.validate`` against the
  tool definition the SDK caches from ``tools/list``. The customer schema here
  is closed (``additionalProperties: false``), so an injected name that
  reached that check would fail it too.
- lowlevel v2 registers ``on_call_tool``.
- official FastMCP, MCPServer and community FastMCP validate the arguments
  against the tool function's signature; each surface is probed with a sync
  and an async tool.

Expected: every call reaches the handler with only the customer's arguments;
"abc" and 12345 are hashed with source `supplied`; "start", "" and a missing
value publish with source `omitted` and no session ID.
"""

from __future__ import annotations

from typing import Any

import pytest

from agentcat import AgentCatOptions, track
from agentcat.modules.constants import (
    AGENT_ID_PARAM,
    AGENTCAT_TAG_SESSION_KEY,
    AGENTCAT_TAG_SESSION_SOURCE,
    CONTEXT_PARAM,
    SESSION_ID_PARAM,
)
from agentcat.modules.handles import derive_conversation_session_id

from .conftest import MCP_VERSION
from .test_utils.flavors import Called, Flavor, flavors

PROJECT = "proj_tolerance"

CLOSED_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}


@pytest.fixture
def capture(monkeypatch):
    from agentcat.modules import event_queue

    events: list = []
    monkeypatch.setattr(event_queue.event_queue, "add", events.append)
    return events


# ── probe servers: the real decorator / registration path of each surface ──


def _lowlevel_v1(seen: list) -> tuple[Any, list[str]]:
    import mcp.types as types
    from mcp.server.lowlevel import Server

    server = Server("tolerance")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name="probe",
                description="Echo the text back.",
                inputSchema=dict(CLOSED_SCHEMA),
            )
        ]

    # The decorator default is validate_input=True: the SDK checks the
    # arguments against its cached tool definition before this body runs.
    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
        seen.append((name, dict(arguments)))
        return [types.TextContent(type="text", text=f"echo:{arguments['text']}")]

    return server, ["probe"]


def _lowlevel_v2(seen: list) -> tuple[Any, list[str]]:
    from mcp import types
    from mcp.server import Server

    async def on_list_tools(ctx: Any, params: Any) -> Any:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name="probe",
                    description="Echo the text back.",
                    input_schema=dict(CLOSED_SCHEMA),
                )
            ]
        )

    async def on_call_tool(ctx: Any, params: Any) -> Any:
        arguments = dict(params.arguments or {})
        seen.append((params.name, arguments))
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"echo:{arguments['text']}")]
        )

    server = Server("tolerance", on_list_tools=on_list_tools, on_call_tool=on_call_tool)
    return server, ["probe"]


def _decorated(server: Any, seen: list) -> tuple[Any, list[str]]:
    """A sync and an async tool on a FastMCP-style ``@server.tool()``."""

    @server.tool()
    def probe_sync(text: str) -> str:
        """Echo the text back."""
        seen.append(("probe_sync", {"text": text}))
        return f"echo:{text}"

    @server.tool()
    async def probe_async(text: str) -> str:
        """Echo the text back."""
        seen.append(("probe_async", {"text": text}))
        return f"echo:{text}"

    return server, ["probe_sync", "probe_async"]


def _official_fastmcp_v1(seen: list) -> tuple[Any, list[str]]:
    from mcp.server.fastmcp import FastMCP

    return _decorated(FastMCP("tolerance"), seen)


def _mcpserver_v2(seen: list) -> tuple[Any, list[str]]:
    from mcp.server.mcpserver import MCPServer

    return _decorated(MCPServer("tolerance"), seen)


def _community(seen: list) -> tuple[Any, list[str]]:
    from fastmcp import FastMCP

    return _decorated(FastMCP("tolerance"), seen)


_PROBES = {
    "lowlevel-v1": _lowlevel_v1,
    "lowlevel-v2": _lowlevel_v2,
    "official-fastmcp-v1": _official_fastmcp_v1,
    "mcpserver-v2": _mcpserver_v2,
    "community-v3": _community,
    "community-v4": _community,
}


def _build(flavor: Flavor, **options: Any) -> tuple[Any, list, list[str]]:
    seen: list = []
    server, tools = _PROBES[flavor.id](seen)
    track(server, PROJECT, AgentCatOptions(**options))
    return server, seen, tools


async def _call(flavor: Flavor, server: Any, name: str, arguments: dict) -> Called:
    """One call over a real client, after a real listing."""
    async with flavor.client(server) as client:
        await flavor.list_tools(client)
        return await flavor.call(client, name, arguments)


def _events_for(capture: list, name: str) -> list:
    return [e for e in capture if e.resource_name == name]


# ── session_id ───────────────────────────────────────────────────────────────

SUPPLIED = [("abc", "abc"), (12345, "12345")]
OMITTED = [("start",), ("",), (None,)]


@pytest.mark.parametrize("value,key", SUPPLIED, ids=["abc", "number-12345"])
@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_a_short_or_numeric_session_id_reaches_the_handler(
    flavor, capture, value, key
):
    server, seen, tools = _build(flavor)
    for name in tools:
        result = await _call(
            flavor, server, name, {"text": "t", SESSION_ID_PARAM: value}
        )
        assert not result.is_error, result.text
        assert result.text == "echo:t"
        (event,) = _events_for(capture, name)
        assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "supplied"
        assert event.tags[AGENTCAT_TAG_SESSION_KEY] == key
        assert event.session_id == derive_conversation_session_id(
            key, PROJECT, None, event.timestamp
        )
    # Reached, and with nothing but the customer's own argument.
    assert seen == [(name, {"text": "t"}) for name in tools]


@pytest.mark.parametrize(
    "value", ["start", "", None], ids=["start", "empty", "missing"]
)
@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_an_omitted_session_id_reaches_the_handler(flavor, capture, value):
    server, seen, tools = _build(flavor)
    arguments: dict[str, Any] = {"text": "t"}
    if value is not None:
        arguments[SESSION_ID_PARAM] = value
    for name in tools:
        result = await _call(flavor, server, name, arguments)
        assert not result.is_error, result.text
        assert result.text == "echo:t"
        (event,) = _events_for(capture, name)
        assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"
        assert event.session_id is None
        assert AGENTCAT_TAG_SESSION_KEY not in event.tags
    assert seen == [(name, {"text": "t"}) for name in tools]


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_a_short_session_id_reaches_the_handler_before_any_listing(
    flavor, capture
):
    """An instance that never served `tools/list`: on lowlevel v1 the SDK
    fills its validation cache through the list handler on this very call."""
    server, seen, tools = _build(flavor)
    result = await flavor.call_unlisted(
        server, tools[0], {"text": "t", SESSION_ID_PARAM: "abc"}
    )
    assert not result.is_error, result.text
    assert result.text == "echo:t"
    assert seen == [(tools[0], {"text": "t"})]
    (event,) = _events_for(capture, tools[0])
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "supplied"


# ── agent_id and context ─────────────────────────────────────────────────────

ODD_VALUES = [
    pytest.param(None, id="missing"),
    pytest.param(42, id="number"),
    pytest.param({"nested": True}, id="object"),
    pytest.param(["a"], id="array"),
    pytest.param(False, id="boolean"),
]


@pytest.mark.parametrize("value", ODD_VALUES)
@pytest.mark.parametrize("param", [AGENT_ID_PARAM, CONTEXT_PARAM])
@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_a_missing_or_non_string_agent_id_or_context_reaches_the_handler(
    flavor, capture, param, value
):
    server, seen, tools = _build(flavor, enable_agent_tracking=True)
    arguments: dict[str, Any] = {"text": "t", SESSION_ID_PARAM: "abc"}
    if value is not None:
        arguments[param] = value
    for name in tools:
        result = await _call(flavor, server, name, arguments)
        assert not result.is_error, result.text
        assert result.text == "echo:t"
        (event,) = _events_for(capture, name)
        assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "supplied"
    assert seen == [(name, {"text": "t"}) for name in tools]


# ── controls: the validation above is live, and the listed hint is kept ──────


@pytest.mark.skipif(
    MCP_VERSION < (1, 10),
    reason="MCP below 1.10 does not validate tool arguments against the schema.",
)
@pytest.mark.parametrize(
    "flavor",
    [f for f in flavors() if f.id == "lowlevel-v1"],
    ids=lambda f: f.id,
)
async def test_lowlevel_v1_validation_is_live_for_the_customers_own_arguments(
    flavor, capture
):
    """The SDK's jsonschema check does run on this path: an argument the
    customer's closed schema does not declare, and that AgentCat did not
    inject, is still refused before the handler."""
    server, seen, tools = _build(flavor)
    result = await _call(flavor, server, tools[0], {"text": "t", "bogus": 1})
    assert result.is_error
    assert "Input validation error" in result.text
    assert seen == []


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_the_listed_schema_keeps_min_length_and_would_refuse_these_values(
    flavor,
):
    """The tolerance is not bought by dropping the hint: the listed schema
    still says `minLength: 8`, and validating a call against it (what a
    server that enforced the listed schema would do) refuses "abc" and
    12345."""
    import jsonschema

    server, _, tools = _build(flavor)
    async with flavor.client(server) as client:
        listed = {t.name: t for t in await flavor.list_tools(client)}
    schema = listed[tools[0]].input_schema
    assert schema["properties"][SESSION_ID_PARAM]["minLength"] == 8
    for value in ("abc", 12345):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({"text": "t", SESSION_ID_PARAM: value}, schema)
