"""25 simultaneous tool calls, each carrying its own handle, on every flavor.

Handles are per REQUEST in v2 — resolved from that call's own arguments, and
never held anywhere between the resolve and the publish that reads it. This
module is the cross-flavor proof, and it is written so that it cannot pass
against an implementation that keeps the resolution anywhere shared.

**Why the barrier is the whole test.** A concurrency test whose calls do not
actually overlap inside the window under test proves nothing: each call
resolves and publishes before the next one starts, so a
last-write-wins store looks exactly like per-request state. So every tool body
blocks until all 25 have arrived, which puts all 25 calls provably between
their own `resolve_call` and their own publish at the same moment — and
`peak_concurrency` is asserted, so a transport that could not interleave fails
the test instead of quietly weakening it.

Each call supplies a DISTINCT `session_id`, so what every event must carry is
knowable exactly rather than merely "different from the others".
"""

import asyncio

import pytest

from agentcat import AgentCatOptions, UserIdentity, track
from agentcat.modules.constants import (
    AGENTCAT_TAG_SESSION_KEY,
    AGENTCAT_TAG_SESSION_SOURCE,
    SESSION_ID_PARAM,
)
from agentcat.modules.handles import derive_conversation_session_id

from .test_utils import NEEDS_CONCURRENT_DISPATCH
from .test_utils.flavors import flavors

# Every test here asserts `barrier.peak == TOTAL`, which is unsatisfiable on an
# SDK that handles messages serially. See `NEEDS_CONCURRENT_DISPATCH`.
pytestmark = NEEDS_CONCURRENT_DISPATCH

TOTAL = 25


@pytest.fixture(autouse=True)
def capture(monkeypatch):
    """Collect every event the queue is handed, without touching the network."""
    events: list = []
    from agentcat.modules import event_queue

    monkeypatch.setattr(event_queue.event_queue, "add", events.append)
    return events


class Barrier:
    """Holds every concurrent tool body until all of them have arrived.

    `peak` is the largest number of bodies that were inside at once. The tests
    assert it reaches `total`, which is what makes them real: it is the
    difference between "25 calls happened" and "25 calls were simultaneously
    between their own resolve and their own publish".
    """

    def __init__(self, total: int) -> None:
        self.total = total
        self.in_flight = 0
        self.peak = 0
        self.open = asyncio.Event()

    async def wait(self) -> None:
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        if self.in_flight >= self.total:
            self.open.set()
        try:
            await self.open.wait()
        finally:
            self.in_flight -= 1


def _session_id(index: int) -> str:
    # Fixed width, so no value is a prefix of another.
    return f"conversation-{index:02d}"


def _call_events(capture) -> list:
    return [e for e in capture if e.event_type == "mcp:tools/call"]


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_simultaneous_calls_never_cross_attribute_a_handle(flavor, capture):
    """25 calls, all inside their own window at once, each with its own value.

    Two independent things must hold, and a shared resolution breaks both: the
    event AgentCat publishes for a call is derived from that call's value, and
    the result the agent is handed back is that call's own, untouched.
    """
    barrier = Barrier(TOTAL)
    built = flavor.build("concurrency", hook=barrier.wait)
    track(built.server, "proj_test", AgentCatOptions())

    async with flavor.client(built.server) as client:
        listed = await flavor.list_tools(client)
        echo = next(tool for tool in listed if tool.name == "echo")
        assert SESSION_ID_PARAM in echo.input_schema["properties"]

        results = await asyncio.wait_for(
            asyncio.gather(
                *(
                    flavor.call(
                        client,
                        "echo",
                        {"text": f"t{index:02d}", SESSION_ID_PARAM: _session_id(index)},
                    )
                    for index in range(TOTAL)
                )
            ),
            timeout=60,
        )

    assert barrier.peak == TOTAL, (
        f"only {barrier.peak} of {TOTAL} calls were ever inside the window at "
        "once; this transport cannot prove anything about concurrency"
    )

    # ── what the agent was handed: its own result, nothing added ─────────────
    for index, result in enumerate(results):
        assert result.text == f"echo:t{index:02d}"
        if result.structured is not None:
            assert result.structured == {"result": f"echo:t{index:02d}"}

    # ── what AgentCat published ──────────────────────────────────────────────
    events = _call_events(capture)
    assert len(events) == TOTAL
    for event in events:
        index = int(event.parameters["arguments"]["text"][1:])
        mine = _session_id(index)
        assert event.session_id == derive_conversation_session_id(
            mine, "proj_test", None, event.timestamp
        )
        assert event.parameters["arguments"][SESSION_ID_PARAM] == mine
        assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "supplied"
        assert event.tags[AGENTCAT_TAG_SESSION_KEY] == mine
    assert len({event.session_id for event in events}) == TOTAL


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_simultaneous_calls_derive_with_their_own_actor(flavor, capture):
    """The same window with ONE conversation value and 25 distinct actors.

    The actor is part of the hash and `identify` settles per call, so a
    resolution or an identity that leaked between calls would put two calls
    in one session. Every event must be derived from its own actor.
    """
    barrier = Barrier(TOTAL)
    built = flavor.build("concurrency-actor", hook=barrier.wait)

    def identify(request, extra):
        return UserIdentity(
            user_id=f"user-{request.arguments['text']}",
            user_name=None,
            user_data=None,
        )

    track(built.server, "proj_test", AgentCatOptions(identify=identify))

    async with flavor.client(built.server) as client:
        await flavor.list_tools(client)
        await asyncio.wait_for(
            asyncio.gather(
                *(
                    flavor.call(
                        client,
                        "echo",
                        {"text": f"t{index:02d}", SESSION_ID_PARAM: "shared-goal"},
                    )
                    for index in range(TOTAL)
                )
            ),
            timeout=60,
        )

    assert barrier.peak == TOTAL
    events = _call_events(capture)
    assert len(events) == TOTAL
    for event in events:
        text = event.parameters["arguments"]["text"]
        assert event.identify_actor_given_id == f"user-{text}"
        assert event.session_id == derive_conversation_session_id(
            "shared-goal", "proj_test", f"user-{text}", event.timestamp
        )
    assert len({event.session_id for event in events}) == TOTAL
