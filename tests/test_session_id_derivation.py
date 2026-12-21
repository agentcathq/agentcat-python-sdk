"""The one-step `session_id` handshake, end to end.

The agent sends one value for the whole conversation. AgentCat never adopts
that value and never issues one back: it hashes the value with the project,
the actor `identify` resolved for the call and the UTC date of the event into
the `ses_` session ID. An absent, empty or `start` value publishes the event
without a session ID, and the AgentCat backend assigns the session.

Cross-SDK contract: the 2026-12-21 cross-SDK brief, sections 2 and 8; TS
reference src/modules/handles.ts and src/modules/pendingEvent.ts.
"""

import pytest

from agentcat import AgentCatOptions, UserIdentity, track
from agentcat.modules.constants import (
    AGENTCAT_TAG_SESSION_KEY,
    AGENTCAT_TAG_SESSION_SOURCE,
    AGENTCAT_TAG_SESSION_VERSION,
    SESSION_ID_PARAM,
    SESSION_ID_PARAM_DESCRIPTION,
)
from agentcat.modules.handles import (
    derive_conversation_session_id,
    derive_session_id,
    resolve_handles,
)
from agentcat.modules.injection import ToolSpec, build_injected_schemas

from .test_utils.flavors import RESULT_OUTPUT_SCHEMA, flavors

# ── A. the decision table ────────────────────────────────────────────────────
#
# | args.session_id          | ours? | session ID            | source   |
# | usable value             | yes   | derived at publish    | supplied |
# | absent / empty / "start" | yes   | none (backend assigns) | omitted  |
# | anything                 | no    | none                  | foreign  |
# | hook returns a value     | —     | derive_session_id()   | hook     |
# | hook returns nothing     | —     | none                  | omitted  |


async def _resolve(arguments, *, ours=True, **options):
    return await resolve_handles(
        arguments,
        AgentCatOptions(**options),
        "proj_1",
        None,
        None,
        None,
        session_param_is_ours=ours,
    )


@pytest.mark.parametrize(
    "value",
    ["fix-login-bug", "x", "ses_2cOHEO0LYGADMzRvWTXXVbbgxgm", "my-app-session-42"],
)
async def test_any_value_is_a_conversation_value(value):
    r = await _resolve({SESSION_ID_PARAM: value})
    assert (r.session_source, r.session_key, r.session_id) == ("supplied", value, "")


@pytest.mark.parametrize("value", [None, "", "   ", "start", "Start", " StArT\t"])
async def test_absent_empty_and_start_are_omitted(value):
    arguments = {} if value is None else {SESSION_ID_PARAM: value}
    r = await _resolve(arguments)
    assert (r.session_source, r.session_key, r.session_id) == ("omitted", None, "")


@pytest.mark.parametrize(
    "arguments",
    [{}, {SESSION_ID_PARAM: "customer-value"}, {SESSION_ID_PARAM: "start"}],
)
async def test_a_foreign_param_is_sessionless_whatever_the_agent_sent(arguments):
    r = await _resolve(arguments, ours=False)
    assert (r.session_source, r.session_id, r.session_key) == ("foreign", "", None)


async def test_hook_mode_wins_over_foreign_and_reads_no_arguments():
    """Hook mode short-circuits before any argument is touched.

    That is what makes `resolve_session_id` the documented remedy for a
    collision: the customer's parameter stays entirely theirs while AgentCat
    derives its own session from their identifier.
    """
    r = await _resolve(
        {SESSION_ID_PARAM: "customer-value"},
        ours=False,
        resolve_session_id=lambda request, extra: "corr-7",
    )
    assert r.session_source == "hook"
    assert r.session_id == derive_session_id("corr-7", "proj_1")
    assert r.session_key is None


async def test_a_missing_registry_reads_the_value_as_ours():
    """`tools/call` before any `tools/list` on this instance.

    Nothing is in `declared_session_params` yet, so the tool counts as ours
    and the value is hashed like any conversation value.
    """
    r = await _resolve({SESSION_ID_PARAM: "TICKET-77"})
    assert (r.session_source, r.session_key) == ("supplied", "TICKET-77")


# ── B. what the customer is told ─────────────────────────────────────────────


@pytest.fixture
def log_sink():
    """Everything `write_to_log` tees to diagnostics, as the collector sees it."""
    from agentcat.modules import logging as agentcat_logging

    previous = agentcat_logging._diagnostics_sink
    lines: list[str] = []
    agentcat_logging.set_diagnostics_sink(lines.append)
    yield lines
    agentcat_logging.set_diagnostics_sink(previous)


def _colliding(name: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        input_schema={
            "type": "object",
            "properties": {SESSION_ID_PARAM: {"type": "string"}},
        },
    )


def test_the_collision_is_an_error_with_remediation(log_sink):
    build_injected_schemas([_colliding("own_session")], AgentCatOptions(), set())
    (line,) = [ln for ln in log_sink if "own_session" in ln]
    # `write_to_log` has no severity argument; the convention is a text prefix
    # on the message, which follows the timestamp bracket.
    assert line.split("] ", 1)[1].startswith("ERROR:")
    assert "WARN:" not in line
    assert "resolve_session_id" in line
    assert "without a session" in line
    assert "still reaches your handler" in line


def test_the_collision_is_reported_once_per_tool_not_once_per_listing(log_sink):
    """`build_injected_schemas` reruns on every `tools/list`.

    Undeduped, this would repeat for the life of the process — which is how a
    real signal becomes noise the customer filters out.
    """
    reported: set[str] = set()
    options = AgentCatOptions()
    for _ in range(3):
        build_injected_schemas([_colliding("own_session")], options, reported)

    assert len([ln for ln in log_sink if "own_session" in ln and "ERROR" in ln]) == 1

    # Still once per DISTINCT tool, though.
    build_injected_schemas([_colliding("other_tool")], options, reported)
    assert len([ln for ln in log_sink if "other_tool" in ln and "ERROR" in ln]) == 1


def test_ownership_is_recorded_so_the_call_path_can_read_it():
    """Per tool, not per server: the colliding tool and a normal one coexist."""
    theirs = _colliding("own_session")
    result = build_injected_schemas(
        [theirs, ToolSpec(name="echo", input_schema={})], AgentCatOptions()
    )
    assert result.declared_session_params == {"own_session"}
    # Nothing was injected over their parameter, and nothing was recorded as
    # strippable — so their handler still receives it.
    assert SESSION_ID_PARAM not in result.injected_params["own_session"]
    assert theirs.input_schema["properties"][SESSION_ID_PARAM] == {"type": "string"}
    assert SESSION_ID_PARAM in result.injected_params["echo"]


def test_a_composed_schema_declaring_session_id_is_still_the_customers():
    """Injection is skipped for oneOf/allOf/anyOf, but ownership is not.

    Only the root properties bag is visible here — a `session_id` nested
    inside a branch is unreachable, the same limitation the injection has.
    """
    composed = ToolSpec(
        name="composed_own",
        input_schema={
            "oneOf": [{"type": "object"}],
            "properties": {SESSION_ID_PARAM: {"type": "string"}},
        },
    )
    result = build_injected_schemas([composed], AgentCatOptions())
    assert result.declared_session_params == {"composed_own"}


def test_a_composed_schema_without_the_name_stays_ours():
    """The bug a naive port of the TS ownership test would introduce.

    A composed schema has an injection entry that stays EMPTY, because the
    whole pass is skipped. Reading ownership off that emptiness would call
    every such tool the customer's and publish it sessionless, when nobody
    declared the name at all.
    """
    composed = ToolSpec(
        name="composed_plain",
        input_schema={"oneOf": [{"type": "object"}], "properties": {}},
    )
    result = build_injected_schemas([composed], AgentCatOptions())
    assert result.injected_params["composed_plain"] == set()
    assert result.declared_session_params == set()


# ── E. end to end, on every server shape ─────────────────────────────────────


@pytest.fixture
def capture(monkeypatch):
    """Collect every event the queue is handed, without touching the network."""
    events: list = []
    from agentcat.modules import event_queue

    monkeypatch.setattr(event_queue.event_queue, "add", events.append)
    return events


def _echo(listed):
    (tool,) = [tool for tool in listed if tool.name == "echo"]
    return tool


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_the_listed_session_id_property(flavor):
    """`minLength: 8`, no `pattern`, the new description, still required —
    and the tool's output schema exactly as the customer declared it."""
    built = flavor.build("listed-session-id")
    track(built.server, "proj_test", AgentCatOptions())

    async with flavor.client(built.server) as client:
        echo = _echo(await flavor.list_tools(client))

    prop = echo.input_schema["properties"][SESSION_ID_PARAM]
    assert prop == {
        "type": "string",
        "minLength": 8,
        "description": SESSION_ID_PARAM_DESCRIPTION,
    }
    assert SESSION_ID_PARAM in echo.input_schema["required"]
    if echo.output_schema is not None:
        assert "mcp_session" not in echo.output_schema.get("properties", {})
        if flavor.id in ("lowlevel-v1", "lowlevel-v2"):
            assert echo.output_schema == RESULT_OUTPUT_SCHEMA


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_a_conversation_value_derives_the_session(flavor, capture):
    """The whole path, over each flavor's real client and transport: the
    result is the customer's own, and the event carries the derived ID."""
    actor = UserIdentity(user_id="user-1", user_name=None, user_data=None)
    built = flavor.build("derived-session")
    track(
        built.server,
        "proj_test",
        AgentCatOptions(identify=lambda request, extra: actor),
    )

    async with flavor.client(built.server) as client:
        await flavor.list_tools(client)
        first = await flavor.call(
            client, "echo", {"text": "hi", SESSION_ID_PARAM: " fix-login-bug "}
        )
        second = await flavor.call(
            client, "echo", {"text": "again", SESSION_ID_PARAM: "fix-login-bug"}
        )

    # Nothing is added to either result: no text block, no mcp_session.
    for result, text in ((first, "hi"), (second, "again")):
        assert result.text == f"echo:{text}"
        if result.structured is not None:
            assert result.structured == {"result": f"echo:{text}"}

    one, two = capture
    expected = derive_conversation_session_id(
        "fix-login-bug", "proj_test", "user-1", one.timestamp
    )
    assert one.session_id == expected
    assert two.session_id == one.session_id  # same conversation, same session
    assert one.tags[AGENTCAT_TAG_SESSION_SOURCE] == "supplied"
    assert one.tags[AGENTCAT_TAG_SESSION_VERSION] == "2"
    assert one.tags[AGENTCAT_TAG_SESSION_KEY] == "fix-login-bug"
    # The event still records the raw request, handle included.
    assert one.parameters["arguments"][SESSION_ID_PARAM] == " fix-login-bug "
    # The handler never saw it.
    assert all(SESSION_ID_PARAM not in args for _, args in built.seen)


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_a_number_is_a_conversation_value(flavor, capture):
    built = flavor.build("numeric-session")
    track(built.server, "proj_test", AgentCatOptions())

    async with flavor.client(built.server) as client:
        await flavor.list_tools(client)
        # The schema asks for a string; a client that does not validate can
        # still send a Unix timestamp.
        await flavor.call_unlisted(
            built.server, "echo", {"text": "hi", SESSION_ID_PARAM: 1766361600}
        )

    (event,) = [e for e in capture if e.resource_name == "echo"]
    assert event.tags[AGENTCAT_TAG_SESSION_KEY] == "1766361600"
    assert event.session_id == derive_conversation_session_id(
        "1766361600", "proj_test", None, event.timestamp
    )


@pytest.mark.parametrize(
    "arguments",
    [{"text": "b"}, {"text": "b", SESSION_ID_PARAM: "start"}],
    ids=["omits-the-parameter", "sends-start"],
)
@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_no_value_publishes_without_a_session_id(flavor, capture, arguments):
    built = flavor.build("omitted-session")
    track(built.server, "proj_test", AgentCatOptions())

    async with flavor.client(built.server) as client:
        await flavor.list_tools(client)
        result = await flavor.call_unlisted(built.server, "echo", arguments)

    assert result.text == "echo:b"
    (event,) = capture
    assert event.session_id is None
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"
    assert event.tags[AGENTCAT_TAG_SESSION_VERSION] == "2"
    assert AGENTCAT_TAG_SESSION_KEY not in event.tags


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_hook_mode_with_no_answer_publishes_without_a_session_id(flavor, capture):
    built = flavor.build("hook-none")
    track(
        built.server,
        "proj_test",
        AgentCatOptions(resolve_session_id=lambda request, extra: None),
    )

    async with flavor.client(built.server) as client:
        listed = _echo(await flavor.list_tools(client))
        await flavor.call(client, "echo", {"text": "h"})

    assert SESSION_ID_PARAM not in listed.input_schema["properties"]
    (event,) = capture
    assert event.session_id is None
    assert event.tags[AGENTCAT_TAG_SESSION_SOURCE] == "omitted"


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_the_conflict_report_is_deduped_per_server_not_per_listing(
    flavor, log_sink
):
    """The dedupe set has to reach the pipeline from `AgentCatData`.

    The unit test above proves `build_injected_schemas` honors a set it is
    handed; only a real server proves each adapter actually hands it one. Wire
    it wrong and the customer gets this error on every `tools/list` for the
    life of the process.
    """
    built = flavor.build("dedupe", customer_session_id=True)
    track(built.server, "proj_test", AgentCatOptions())

    async with flavor.client(built.server) as client:
        for _ in range(3):
            await flavor.list_tools(client)

    errors = [ln for ln in log_sink if "ERROR:" in ln and "complete_task" in ln]
    assert len(errors) == 1, f"reported {len(errors)} times across 3 listings"


def test_hook_mode_never_reports_a_collision(log_sink):
    """Nothing is injected in hook mode, so nothing can collide.

    Reporting here would tell customers who already took the documented remedy
    that they still have the problem.
    """
    build_injected_schemas(
        [_colliding("own_session")],
        AgentCatOptions(resolve_session_id=lambda request, extra: "corr-1"),
        set(),
    )
    assert not [ln for ln in log_sink if "own_session" in ln]
