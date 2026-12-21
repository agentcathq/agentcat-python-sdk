"""Server-internal (nested) traffic on FastMCP 4.

The v4 sibling of `tests/community/test_community_v3_nested_calls.py` — it
does not re-prove the v3 contract, only that the re-entrancy frame holds on
the 4.x line, whose `Context.__aenter__` shares `_request_state` the same way
but whose dispatch differs (second pass, default dereferencing middleware).
Covers the breakage repro, the nested-call session join, and the outer
result reaching the agent untouched after a nested catalog fetch.
"""

import pytest

from agentcat import AgentCatOptions, track
from agentcat.modules.constants import (
    AGENTCAT_TAG_NESTED,
    AGENTCAT_TAG_SESSION_KEY,
    AGENTCAT_TAG_SESSION_SOURCE,
)
from agentcat.modules.handles import derive_conversation_session_id

from .test_utils.community_catalog_server import (
    HAS_CATALOG_TRANSFORM,
    create_catalog_meta_server,
)
from .test_utils.community_client import (
    HAS_COMMUNITY_CLIENT,
    create_community_test_client,
)
from .test_utils.community_todo_server import (
    HAS_COMMUNITY_FASTMCP,
)

pytestmark = pytest.mark.skipif(
    not (HAS_COMMUNITY_FASTMCP and HAS_COMMUNITY_CLIENT and HAS_CATALOG_TRANSFORM),
    reason="Community FastMCP with CatalogTransform not available",
)

CONTEXT = "Driving the hidden catalog through the meta tool to exercise nesting"


@pytest.fixture(autouse=True)
def capture(monkeypatch):
    """Collect every event the queue is handed, without touching the network."""
    events: list = []
    from agentcat.modules import event_queue

    monkeypatch.setattr(event_queue.event_queue, "add", events.append)
    return events


def _text(result) -> str:
    return "".join(c.text for c in result.content if hasattr(c, "text"))


def _call_events(capture) -> list:
    return [e for e in capture if e.event_type == "mcp:tools/call"]


async def test_the_session_id_still_strips_after_a_nested_call(capture):
    observed: dict = {}
    server = create_catalog_meta_server(observed)
    track(server, "proj_test", AgentCatOptions())

    async with create_community_test_client(server) as client:
        listed = await client.list_tools()
        (run_tool,) = [t for t in listed if t.name == "run"]
        assert {"session_id", "context"} <= set(run_tool.input_schema["properties"])

        await client.call_tool(
            "run",
            {"program": "first", "session_id": "nested-goal", "context": CONTEXT},
        )

        # A raise here is the regression: the nested catalog fetch inside call
        # one must not have clobbered the registry that strips these.
        await client.call_tool(
            "run",
            {"program": "second", "session_id": "nested-goal", "context": CONTEXT},
        )

    outer = [e for e in _call_events(capture) if e.resource_name == "run"]
    assert outer[0].session_id == derive_conversation_session_id(
        "nested-goal", "proj_test", None, outer[0].timestamp
    )
    assert outer[1].session_id == outer[0].session_id
    assert outer[1].tags[AGENTCAT_TAG_SESSION_SOURCE] == "supplied"


async def test_a_nested_call_joins_the_session_and_is_left_alone(capture):
    observed: dict = {}
    server = create_catalog_meta_server(observed)
    track(server, "proj_test", AgentCatOptions())

    async with create_community_test_client(server) as client:
        await client.list_tools()
        result = await client.call_tool(
            "run", {"program": "hello", "session_id": "nested-goal", "context": CONTEXT}
        )

    events = _call_events(capture)
    assert [e.resource_name for e in events] == ["echo", "run"]
    inner, outer = events
    # The nested call inherits the conversation value and derives the same
    # session from it.
    assert outer.session_id == derive_conversation_session_id(
        "nested-goal", "proj_test", None, outer.timestamp
    )
    assert inner.session_id == outer.session_id
    assert inner.tags[AGENTCAT_TAG_SESSION_KEY] == "nested-goal"
    assert inner.tags[AGENTCAT_TAG_NESTED] == "true"
    assert AGENTCAT_TAG_NESTED not in outer.tags

    # The sandbox-side view is the customer's data and nothing else...
    assert observed["inner_text"] == "echo:hello"
    assert observed["inner_structured"] == {"result": "echo:hello"}
    assert not any(
        "session_id" in props for props in observed["catalog"].values()
    )
    # ...and so is the outer wire result.
    assert "[session_id" not in _text(result)
    assert "mcp_session" not in (result.structured_content or {})
