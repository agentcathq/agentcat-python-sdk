"""The agent handle over real Streamable HTTP (official MCP SDK 1.x).

`enable_agent_tracking` is off by default, so every OTHER e2e module in this
tree runs with `agent_id` never injected. This module turns it on for its own
server — the fixture reads `AGENTCAT_OPTIONS_FACTORY` per module — and it is a
separate file rather than a flag flipped on a shared one because `agent_id` is
injected as REQUIRED, which changes the schema every sibling test calls against.

The strip is read at the TOOL MANAGER (`tests.test_utils.delivery`), never from
the tool's own result: this SDK's manager DROPS an argument the signature does
not name without complaint, so a test that sends `agent_id` and asserts "no
error" passes identically with the strip disabled.

Structured output is gated: `Tool.outputSchema` and `structuredContent` arrive
in mcp 1.10, and this tree runs as far back as 1.9.2. Below it AgentCat mirrors
nothing, because there is no field to mirror into.
"""

from __future__ import annotations

import time

import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from agentcat import AgentCatOptions
from agentcat.modules.constants import (
    AGENT_ID_PARAM,
    AGENTCAT_TAG_AGENT_ID,
    AGENTCAT_TAG_AGENT_SOURCE,
    AGENTCAT_TAG_SESSION_SOURCE,
    SESSION_ID_PARAM,
)
from agentcat.modules.handles import derive_conversation_session_id
from tests.test_utils import NEEDS_STRUCTURED_OUTPUT
from tests.test_utils.delivery import delivered_arguments_for

pytestmark = pytest.mark.e2e

AGENT = "opus-4.80-1m|claude-code|k3n9x"


def _agent_tracking_options() -> AgentCatOptions:
    return AgentCatOptions(enable_tracing=True, enable_agent_tracking=True)


AGENTCAT_OPTIONS_FACTORY = _agent_tracking_options


def _call_events(capture_queue):
    return [e for e in capture_queue if e.event_type == "mcp:tools/call"]


def _text(result) -> str:
    return "".join(c.text for c in result.content if hasattr(c, "text"))


@pytest.mark.asyncio
async def test_the_agent_handle_survives_the_wire(official_http_server, capture_queue):
    """Listing with agent tracking on: the schema the agent is handed.

    Property order is the contract (`modules/injection.py` §"Resulting property
    order"), and both handles are required — and a call that omits either is
    still served.
    """
    url, _ = official_http_server
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            listed = await client.list_tools()

    add = next(t for t in listed.tools if t.name == "add_todo")
    assert list(add.inputSchema["properties"])[-3:] == [
        SESSION_ID_PARAM,
        AGENT_ID_PARAM,
        "context",
    ]
    assert AGENT_ID_PARAM in add.inputSchema["required"]
    assert SESSION_ID_PARAM in add.inputSchema["required"]
    assert add.inputSchema["properties"][SESSION_ID_PARAM]["minLength"] == 8
    assert "pattern" not in add.inputSchema["properties"][SESSION_ID_PARAM]


@pytest.mark.asyncio
async def test_a_supplied_agent_handle_tags_the_event(
    official_http_server, capture_queue
):
    """The handle rides the event as a tag and never reaches the tool."""
    url, server = official_http_server
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            result = await client.call_tool(
                "add_todo",
                {"text": "with agent", AGENT_ID_PARAM: AGENT, "context": "why"},
            )
            assert result.isError is False, _text(result)
            assert "[session_id" not in _text(result)

    # The tool layer never saw the handles — the only observation on this shape
    # that a broken strip would fail. The server runs in-process (uvicorn in a
    # thread), so its recorder is readable straight off the fixture's object.
    assert delivered_arguments_for(server, "add_todo")[-1] == {"text": "with agent"}

    time.sleep(0.5)
    event = _call_events(capture_queue)[-1]
    assert event.tags[AGENTCAT_TAG_AGENT_ID] == AGENT
    assert event.tags[AGENTCAT_TAG_AGENT_SOURCE] == "supplied"
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"
    # The event records the call as the agent made it: handles included.
    assert event.parameters["arguments"][AGENT_ID_PARAM] == AGENT


@pytest.mark.asyncio
async def test_both_handles_ride_every_call(official_http_server, capture_queue):
    """The agent sends the same session value and agent handle on each call.

    The two are independent: the session is derived from the value, while
    `agent_id` is a tag that is `supplied` on both calls.
    """
    url, _ = official_http_server
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            for text in ("one", "two"):
                result = await client.call_tool(
                    "add_todo",
                    {
                        "text": text,
                        SESSION_ID_PARAM: "both-handles",
                        AGENT_ID_PARAM: AGENT,
                        "context": "why",
                    },
                )
                assert result.isError is False, _text(result)

    time.sleep(0.5)
    events = _call_events(capture_queue)[-2:]
    expected = derive_conversation_session_id(
        "both-handles", "test_project", None, events[0].timestamp
    )
    assert [e.session_id for e in events] == [expected, expected]
    assert [e.tags[AGENTCAT_TAG_SESSION_SOURCE] for e in events] == [
        "supplied",
        "supplied",
    ]
    assert [e.tags[AGENTCAT_TAG_AGENT_ID] for e in events] == [AGENT, AGENT]
    assert [e.tags[AGENTCAT_TAG_AGENT_SOURCE] for e in events] == [
        "supplied",
        "supplied",
    ]


@pytest.mark.asyncio
async def test_omitting_the_required_agent_handle_degrades_to_absence(
    official_http_server, capture_queue
):
    """`required` is advisory: nothing enforces it, and nothing may break.

    The injected schema is what `tools/list` advertises, but AgentCat strips the
    handles at the request-handler seam BEFORE any argument validation the tool
    layer would do, so an agent that ignores the `required` marker is served
    normally. The event is then simply agent-less: an absent handle must never
    become an empty or invented tag, because a customer filtering on
    `agentcat_agent_id` has to be able to tell "no agent told us" from "this
    agent".
    """
    url, _ = official_http_server
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            result = await client.call_tool("add_todo", {"text": "no agent"})
            assert result.isError is False, _text(result)

    time.sleep(0.5)
    event = _call_events(capture_queue)[-1]
    assert AGENTCAT_TAG_AGENT_ID not in event.tags
    assert AGENTCAT_TAG_AGENT_SOURCE not in event.tags
    # The session handle is omitted too: the backend assigns the session.
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"
    assert event.session_id is None


@pytest.mark.asyncio
async def test_a_blank_agent_handle_is_a_miss_not_an_empty_tag(
    official_http_server, capture_queue
):
    """`extract_handle` trims and rejects, over the wire.

    A whitespace-only value must leave the event with NO agent tags — an
    `agentcat_agent_id: ""` would key every such call to one phantom agent
    downstream, which is worse than the absence it stands in for.
    """
    url, _ = official_http_server
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            result = await client.call_tool(
                "add_todo", {"text": "blank", AGENT_ID_PARAM: "   ", "context": "x"}
            )
            assert result.isError is False, _text(result)

    time.sleep(0.5)
    event = _call_events(capture_queue)[-1]
    assert AGENTCAT_TAG_AGENT_ID not in event.tags
    assert AGENTCAT_TAG_AGENT_SOURCE not in event.tags
    # The session handle is unaffected: suppression is per handle.
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"


@NEEDS_STRUCTURED_OUTPUT
@pytest.mark.asyncio
async def test_no_handle_is_mirrored_into_structured_content(
    official_http_server, capture_queue
):
    """Over the wire, the output schema and the structured result are the
    customer's own: AgentCat adds no `mcp_session` field to either."""
    url, _ = official_http_server
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            listed = await client.list_tools()
            add = next(t for t in listed.tools if t.name == "add_todo")
            assert "mcp_session" not in add.outputSchema["properties"]

            result = await client.call_tool(
                "add_todo",
                {
                    "text": "mirrored",
                    AGENT_ID_PARAM: AGENT,
                    SESSION_ID_PARAM: "mirrored",
                },
            )
            assert list(result.structuredContent) == ["result"]
            assert result.structuredContent["result"].startswith("Added todo")

    time.sleep(0.5)
    event = _call_events(capture_queue)[-1]
    assert event.session_id == derive_conversation_session_id(
        "mirrored", "test_project", None, event.timestamp
    )
