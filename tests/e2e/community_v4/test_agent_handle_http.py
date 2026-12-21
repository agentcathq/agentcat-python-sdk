"""The agent handle over real Streamable HTTP (community FastMCP 4).

`enable_agent_tracking` is off by default, so every OTHER e2e module in this
tree runs with `agent_id` never injected. This module turns it on for its own
server — the fixture reads `AGENTCAT_OPTIONS_FACTORY` per module — and it is a
separate file rather than a flag flipped on a shared one because `agent_id` is
injected as REQUIRED, which changes the schema every sibling test calls against.

The strip needs no recorder here: the conftest's `add_todo(text: str)` is a
typed FastMCP tool, and community FastMCP — unlike both official tool managers
— raises on an argument the signature never declared. A handle that survived to
the tool body fails the call.

Every `fastmcp` import is inside a test body, as in the rest of this tree: a
module-scope import fails at COLLECTION on the no-fastmcp matrix legs, which no
conftest gate downstream of it can rescue.
"""

from __future__ import annotations

import time

import pytest

from agentcat import AgentCatOptions
from agentcat.modules.constants import (
    AGENT_ID_PARAM,
    AGENTCAT_TAG_AGENT_ID,
    AGENTCAT_TAG_AGENT_SOURCE,
    AGENTCAT_TAG_SESSION_SOURCE,
    SESSION_ID_PARAM,
)
from agentcat.modules.handles import derive_conversation_session_id

pytestmark = pytest.mark.e2e

AGENT = "opus-4.80-1m|claude-code|k3n9x"


def _agent_tracking_options() -> AgentCatOptions:
    return AgentCatOptions(enable_tracing=True, enable_agent_tracking=True)


AGENTCAT_OPTIONS_FACTORY = _agent_tracking_options


def _call_events(capture_queue):
    return [e for e in capture_queue if e.event_type == "mcp:tools/call"]


def _text(result) -> str:
    return "".join(c.text for c in result.content if hasattr(c, "text"))


async def test_the_agent_handle_survives_the_wire(v4_http_server, capture_queue):
    """Listing with agent tracking on: the schema the agent is handed.

    FastMCP validates its own outbound results, so a schema that is malformed
    once `agent_id` joins `session_id` and `context` fails server-side here
    rather than reaching the agent. Property order is the contract
    (`modules/injection.py` §"Resulting property order"), and both handles are
    required — and a call that omits either is still served.
    """
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    url, _ = v4_http_server
    async with Client(StreamableHttpTransport(url)) as client:
        listed = await client.list_tools()

    add = next(t for t in listed if t.name == "add_todo")
    assert list(add.input_schema["properties"]) == [
        "text",
        SESSION_ID_PARAM,
        AGENT_ID_PARAM,
        "context",
    ]
    assert AGENT_ID_PARAM in add.input_schema["required"]
    assert SESSION_ID_PARAM in add.input_schema["required"]
    assert add.input_schema["properties"][SESSION_ID_PARAM]["minLength"] == 8
    assert "pattern" not in add.input_schema["properties"][SESSION_ID_PARAM]
    assert "mcp_session" not in (add.output_schema or {}).get("properties", {})


async def test_a_supplied_agent_handle_tags_the_event(v4_http_server, capture_queue):
    """The handle rides the event as a tag and never reaches the tool."""
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    url, _ = v4_http_server
    async with Client(StreamableHttpTransport(url)) as client:
        result = await client.call_tool(
            "add_todo",
            {"text": "with agent", AGENT_ID_PARAM: AGENT, "context": "why"},
        )
        # The typed tool raises on any argument but `text`, so a surviving
        # handle fails here rather than passing silently.
        # Nothing is echoed back: the result is the customer's own.
        assert "[session_id" not in _text(result)
        assert "mcp_session" not in (result.structured_content or {})

    time.sleep(0.5)
    event = _call_events(capture_queue)[-1]
    assert event.tags[AGENTCAT_TAG_AGENT_ID] == AGENT
    assert event.tags[AGENTCAT_TAG_AGENT_SOURCE] == "supplied"
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"
    assert event.parameters["arguments"][AGENT_ID_PARAM] == AGENT


async def test_both_handles_ride_every_call(v4_http_server, capture_queue):
    """The agent sends the same session value and agent handle on each call.

    The two are independent: the session is derived from the value, while
    `agent_id` is a tag that is `supplied` on both calls.
    """
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    url, _ = v4_http_server
    async with Client(StreamableHttpTransport(url)) as client:
        for text in ("one", "two"):
            await client.call_tool(
                "add_todo",
                {
                    "text": text,
                    SESSION_ID_PARAM: "both-handles",
                    AGENT_ID_PARAM: AGENT,
                    "context": "why",
                },
            )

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


async def test_omitting_the_required_agent_handle_degrades_to_absence(
    v4_http_server, capture_queue
):
    """`required` is advisory: nothing enforces it, and nothing may break.

    AgentCat strips the handles in middleware, before the tool's own argument
    validation, so an agent that ignores the `required` marker is served
    normally. The event is then simply agent-less: an absent handle must never
    become an empty or invented tag, because a customer filtering on
    `agentcat_agent_id` has to be able to tell "no agent told us" from "this
    agent".
    """
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    url, _ = v4_http_server
    async with Client(StreamableHttpTransport(url)) as client:
        await client.call_tool("add_todo", {"text": "no agent"})

    time.sleep(0.5)
    event = _call_events(capture_queue)[-1]
    assert AGENTCAT_TAG_AGENT_ID not in event.tags
    assert AGENTCAT_TAG_AGENT_SOURCE not in event.tags
    # The session handle is omitted too: the backend assigns the session.
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"
    assert event.session_id is None


async def test_a_blank_agent_handle_is_a_miss_not_an_empty_tag(
    v4_http_server, capture_queue
):
    """`extract_handle` trims and rejects, over the wire.

    A whitespace-only value must leave the event with NO agent tags — an
    `agentcat_agent_id: ""` would key every such call to one phantom agent
    downstream, which is worse than the absence it stands in for.
    """
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    url, _ = v4_http_server
    async with Client(StreamableHttpTransport(url)) as client:
        await client.call_tool(
            "add_todo", {"text": "blank", AGENT_ID_PARAM: "   ", "context": "x"}
        )

    time.sleep(0.5)
    event = _call_events(capture_queue)[-1]
    assert AGENTCAT_TAG_AGENT_ID not in event.tags
    assert AGENTCAT_TAG_AGENT_SOURCE not in event.tags
    # The session handle is unaffected: suppression is per handle.
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"
