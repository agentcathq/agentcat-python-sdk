"""Handle primitives: derivation, value reading, resolution, tags.

Port of the TypeScript SDK's `src/tests/handles.test.ts`. The derivation
vectors are frozen cross-SDK contracts (2026-12-21 cross-SDK brief, appendix
B): a change here changes every derived session id on the wire and splits
customer sessions across an upgrade. Fix the implementation, never the literal.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from agentcat.modules.handles import (
    HandleResolution,
    build_handle_tags,
    conversation_hash_input,
    derive_conversation_session_id,
    derive_session_id,
    extract_conversation_value,
    extract_handle,
    resolve_handles,
)
from agentcat.types import AgentCatOptions

from .test_utils import sid

A = "opus-4.80-1m|claude-code|k3n9x"

LATE = datetime(2026, 12, 21, 23, 59, 59, 999000, tzinfo=timezone.utc)
MIDNIGHT = datetime(2026, 12, 22, 0, 0, 0, 0, tzinfo=timezone.utc)

# Appendix B of the cross-SDK brief, produced by the TypeScript beta at
# commit 64610b6: (value, project_id, actor_id, time, hash input, session id).
APPENDIX_B = [
    (
        "fix-login-bug",
        "proj_abc",
        "user-1",
        LATE,
        '["conversation","fix-login-bug","proj_abc","user-1","2026-12-21"]',
        "ses_2c4WrzCvn46X8P0oaqtxlQzqn5b",
    ),
    (
        "fix-login-bug",
        "proj_abc",
        None,
        LATE,
        '["conversation","fix-login-bug","proj_abc","","2026-12-21"]',
        "ses_2bukOKpFdv94B4gdzXGEsl6mWBL",
    ),
    (
        "fix-login-bug",
        None,
        None,
        LATE,
        '["conversation","fix-login-bug","","","2026-12-21"]',
        "ses_2bTpVmIFpy1xoPHmjaKvUicFz9r",
    ),
    (
        "fix-login-bug",
        "proj_abc",
        "user-1",
        MIDNIGHT,
        '["conversation","fix-login-bug","proj_abc","user-1","2026-12-22"]',
        "ses_2bgM3puT2VJNeg5e65Dca6l0l6z",
    ),
    (
        "1766361600",
        "proj_abc",
        "user-1",
        LATE,
        '["conversation","1766361600","proj_abc","user-1","2026-12-21"]',
        "ses_2ausTvp11ZY1BWxzrbUWSKDW5BC",
    ),
    (
        'café "quoted" \\ back\ttab',
        "proj_abc",
        "用户",
        LATE,
        '["conversation","café \\"quoted\\" \\\\ back\\ttab","proj_abc","用户","2026-12-21"]',  # noqa: E501
        "ses_2aWjT7FG4f96zyKq2CkavPGxaW5",
    ),
    (
        "emoji-😀-slug",
        "proj_abc",
        "a/b<c>&d",
        LATE,
        '["conversation","emoji-😀-slug","proj_abc","a/b<c>&d","2026-12-21"]',
        "ses_2cHZgLgHCOteN2Ix0DiV5VX5Hb0",
    ),
]


@pytest.mark.parametrize(
    ("value", "project_id", "actor_id", "when", "hash_input", "expected"),
    APPENDIX_B,
    ids=[f"vector-{i + 1}" for i in range(len(APPENDIX_B))],
)
def test_appendix_b_vectors(value, project_id, actor_id, when, hash_input, expected):
    assert conversation_hash_input(value, project_id, actor_id, when) == hash_input
    assert derive_conversation_session_id(value, project_id, actor_id, when) == expected


def test_hook_mode_derivation_is_unchanged():
    assert derive_session_id("customer-session-42", "proj_abc") == (
        "ses_2c919YHjbR7vTermr7VDVlJRtAM"
    )
    # The 2.x golden vectors, frozen since the handles model shipped.
    assert derive_session_id("customer-abc", "proj_1") == "ses_2cOHEO0LYGADMzRvWTXXVbbgxgm"  # noqa: E501
    assert derive_session_id("customer-abc") == "ses_2cZY3tvyI25O2AmL2CGVo2B1IIj"
    assert derive_session_id(" x ", "p") == "ses_2c3yR5mYKQdLaXsJNgZH6erbfQK"  # no trim
    assert derive_session_id("x", "p") == "ses_2bw285VY9apdgUgTPXKFnT6P4G0"


def test_hash_input_matches_javascript_json_stringify():
    """JSON.stringify escapes only `"`, `\\` and control characters.

    Python's `json.dumps` escapes every non-ASCII character by default and adds
    a space after each separator; either would change every derived ID.
    """
    when = LATE
    got = conversation_hash_input("a\u0001b\u007f /<>&é", "p", "", when)
    assert got == '["conversation","a\\u0001b\u007f /<>&é","p","","2026-12-21"]'
    # A lone surrogate (valid in a JSON string a client sent) is escaped the
    # way well-formed JSON.stringify escapes it, so the UTF-8 encode succeeds.
    lone = conversation_hash_input("x\ud800y", None, None, when)
    assert lone == '["conversation","x\\ud800y","","","2026-12-21"]'
    assert derive_conversation_session_id("x\ud800y", None, None, when).startswith(
        "ses_"
    )
    # The input is a JSON array: no value can imitate another part.
    assert json.loads(got)[0] == "conversation"


def test_derivation_uses_the_utc_date_of_the_event():
    # 2026-12-22T01:00+02:00 is still 2026-12-21 in UTC.
    local = datetime(2026, 12, 22, 1, 0, tzinfo=timezone(timedelta(hours=2)))
    assert derive_conversation_session_id("v", "p", "u", local) == (
        derive_conversation_session_id("v", "p", "u", LATE)
    )
    assert derive_conversation_session_id("v", "p", "u", LATE) != (
        derive_conversation_session_id("v", "p", "u", MIDNIGHT)
    )
    # A naive timestamp is read as UTC.
    naive = datetime(2026, 12, 21, 23, 0)
    assert derive_conversation_session_id("v", "p", "u", naive) == (
        derive_conversation_session_id("v", "p", "u", LATE)
    )


def test_actor_and_project_change_the_session():
    base = derive_conversation_session_id("v", "p", "u", LATE)
    assert base == derive_conversation_session_id("v", "p", "u", LATE)
    assert base != derive_conversation_session_id("v", "p", "other", LATE)
    assert base != derive_conversation_session_id("v", "q", "u", LATE)
    assert derive_conversation_session_id("v", "", "", LATE) == (
        derive_conversation_session_id("v", None, None, LATE)
    )


# ── Reading the conversation value ───────────────────────────────────────────


def test_conversation_value_reading():
    read = extract_conversation_value
    assert read({"session_id": "  fix-login-bug \n"}) == "fix-login-bug"
    assert read({"session_id": "x"}) == "x"  # any non-empty value counts
    # A finite number is read in its JavaScript decimal string form: agents
    # send Unix timestamps.
    assert read({"session_id": 1766361600}) == "1766361600"
    assert read({"session_id": 1766361600.0}) == "1766361600"
    assert read({"session_id": 1.5}) == "1.5"
    assert read({"session_id": -0.0}) == "0"
    assert read({"session_id": 1e21}) == "1e+21"
    assert read({"session_id": 1.5e-7}) == "1.5e-7"
    assert read({"session_id": 0.000001}) == "0.000001"
    assert read({"session_id": 123456789012345678901}) == "123456789012345680000"
    # Absent, empty, or not a string or finite number.
    for bad in (
        {},
        {"session_id": ""},
        {"session_id": "   "},
        {"session_id": None},
        {"session_id": True},
        {"session_id": float("nan")},
        {"session_id": float("inf")},
        {"session_id": ["a"]},
        {"session_id": {"a": 1}},
        None,
        "session_id",
    ):
        assert read(bad) is None, bad


def test_conversation_value_trim_follows_javascript():
    # String.prototype.trim strips U+FEFF; Python's str.strip does not.
    assert extract_conversation_value({"session_id": "﻿slug　"}) == "slug"
    # String.prototype.trim keeps U+001C..U+001F; Python's str.strip removes them.
    assert extract_conversation_value({"session_id": "\x1cslug"}) == "\x1cslug"


def test_extract_handle_reads_only_the_named_key():
    assert extract_handle({"agent_id": f" {A} "}, "agent_id") == A
    assert extract_handle({"agent_id": A}, "session_id") is None
    assert extract_handle({}, "session_id") is None
    assert extract_handle(None, "agent_id") is None


# ── Resolution ───────────────────────────────────────────────────────────────


async def test_a_usable_value_is_supplied_and_kept_for_derivation():
    o = AgentCatOptions()
    r = await resolve_handles({"session_id": " fix-login-bug "}, o, "proj", None, None)
    assert r.session_source == "supplied" and r.hook_mode is False
    assert r.session_key == "fix-login-bug"
    # The ID is derived when the event is built, after identify settles.
    assert r.session_id == ""
    # Any value is hashed, never adopted — a ses_ shape included.
    r = await resolve_handles({"session_id": sid("x")}, o, "proj", None, None)
    assert (r.session_source, r.session_key, r.session_id) == ("supplied", sid("x"), "")
    r = await resolve_handles({"session_id": 1766361600}, o, "proj", None, None)
    assert (r.session_source, r.session_key) == ("supplied", "1766361600")


async def test_absent_empty_and_start_are_omitted():
    o = AgentCatOptions()
    for args in (
        {},
        {"session_id": ""},
        {"session_id": "  "},
        {"session_id": None},
        {"session_id": False},
        {"session_id": "start"},
        {"session_id": "Start"},
        {"session_id": "  START \n"},
    ):
        r = await resolve_handles(args, o, "proj", None, None)
        assert r.session_source == "omitted", args
        assert r.session_id == "" and r.session_key is None, args


async def test_no_random_session_id_is_ever_created():
    o = AgentCatOptions()
    a = await resolve_handles({}, o, "proj", None, None)
    b = await resolve_handles({"session_id": "start"}, o, "proj", None, None)
    assert a.session_id == b.session_id == ""


async def test_a_foreign_session_param_is_never_read():
    """A tool that declares its own `session_id` keeps every value.

    `start` included: the sentinel is only ever read from our parameter.
    """
    for value in ("start", "SESSION-1234", 42):
        r = await resolve_handles(
            {"session_id": value},
            AgentCatOptions(),
            "proj",
            None,
            None,
            session_param_is_ours=False,
        )
        assert (r.session_source, r.session_id, r.session_key) == ("foreign", "", None)


async def test_prompted_mode_never_mints_an_agent_id():
    on = AgentCatOptions(enable_agent_tracking=True)
    r = await resolve_handles({}, on, "proj_1", None, None)
    assert r.session_source == "omitted" and r.hook_mode is False
    assert r.agent_id is None and r.agent_source is None


async def test_supplied_agent_id_is_verbatim():
    r = await resolve_handles(
        {"session_id": "slug-for-goal", "agent_id": f" {A} "},
        AgentCatOptions(enable_agent_tracking=True),
        "proj_1",
        None,
        None,
    )
    assert (r.agent_id, r.agent_source) == (A, "supplied")


async def test_agent_id_is_read_only_where_injected():
    o = AgentCatOptions(enable_agent_tracking=True)
    args = {"session_id": "slug-1234", "agent_id": "THEIR-AGENT"}
    theirs = await resolve_handles(args, o, "proj", None, None, frozenset())
    assert theirs.agent_id is None
    ours = await resolve_handles(args, o, "proj", None, None, frozenset({"agent_id"}))
    assert ours.agent_id == "THEIR-AGENT"
    # No registry at all: assume ours, like the strip does.
    unknown = await resolve_handles(args, o, "proj", None, None, None)
    assert unknown.agent_id == "THEIR-AGENT"


async def test_a_composed_schema_tool_is_still_read():
    # Nothing was injected on a oneOf/allOf/anyOf tool, but the customer did
    # not declare session_id either, so a value sent there is ours to read.
    r = await resolve_handles(
        {"session_id": "slug-1234"}, AgentCatOptions(), "proj", None, None, frozenset()
    )
    assert (r.session_source, r.session_key) == ("supplied", "slug-1234")


async def test_agent_extraction_gated_on_option():
    on = AgentCatOptions(enable_agent_tracking=True)
    r = await resolve_handles({"agent_id": " a|b|c "}, on, None, None, None)
    assert (r.agent_id, r.agent_source) == ("a|b|c", "supplied")
    off = AgentCatOptions()
    r = await resolve_handles({"agent_id": "a|b|c"}, off, None, None, None)
    assert r.agent_id is None


# ── Hook mode ────────────────────────────────────────────────────────────────


async def test_hook_mode_derives_from_the_hook_value():
    o = AgentCatOptions(resolve_session_id=lambda req, extra: " customer-abc ")
    r = await resolve_handles({"session_id": "ignored-value"}, o, "proj_1", None, None)
    assert r.session_id == derive_session_id("customer-abc", "proj_1")
    assert r.session_source == "hook" and r.hook_mode is True
    assert r.session_key is None

    async def async_hook(req, extra):
        return "customer-abc"

    r = await resolve_handles(
        {}, AgentCatOptions(resolve_session_id=async_hook), "proj_1", None, None
    )
    assert r.session_source == "hook"
    assert r.session_id == derive_session_id("customer-abc", "proj_1")


async def test_an_empty_hook_result_gives_no_session_id():
    def boom(req, extra):
        raise RuntimeError("db down")

    for hook in (lambda q, e: None, lambda q, e: "", lambda q, e: "  ", boom):
        r = await resolve_handles(
            {"session_id": "agent-sent-value"},
            AgentCatOptions(resolve_session_id=hook),
            "proj_1",
            None,
            None,
        )
        assert r.session_source == "omitted" and r.hook_mode is True
        assert r.session_id == "" and r.session_key is None


async def test_hook_mode_still_resolves_a_supplied_agent_id():
    o = AgentCatOptions(
        resolve_session_id=lambda req, extra: "c", enable_agent_tracking=True
    )
    supplied = await resolve_handles({"agent_id": A}, o, "proj_1", None, None)
    assert (supplied.agent_id, supplied.agent_source) == (A, "supplied")
    omitted = await resolve_handles({}, o, "proj_1", None, None)
    assert omitted.agent_id is None and omitted.agent_source is None


async def test_hook_receives_the_request_and_extra_objects():
    calls = []
    request = {"params": {"name": "add_todo", "arguments": {}}}
    extra = {"request_info": {"headers": {"x-correlation-id": "corr-1"}}}

    def hook(req, ext):
        calls.append((req, ext))
        return ext["request_info"]["headers"]["x-correlation-id"]

    r = await resolve_handles(
        {}, AgentCatOptions(resolve_session_id=hook), "proj_1", request, extra
    )
    assert len(calls) == 1
    assert calls[0][0] is request and calls[0][1] is extra
    assert r.session_id == derive_session_id("corr-1", "proj_1")


# ── Tags ─────────────────────────────────────────────────────────────────────


def test_session_tags_per_source():
    supplied = HandleResolution("", "supplied", session_key="fix-login-bug")
    assert build_handle_tags(supplied) == {
        "agentcat_session_id_source": "supplied",
        "agentcat_session_version": "2",
        "agentcat_session_key": "fix-login-bug",
    }
    assert build_handle_tags(HandleResolution("", "omitted")) == {
        "agentcat_session_id_source": "omitted",
        "agentcat_session_version": "2",
    }
    assert build_handle_tags(HandleResolution("", "foreign")) == {
        "agentcat_session_id_source": "foreign",
    }
    assert build_handle_tags(HandleResolution(sid("h"), "hook", hook_mode=True)) == {
        "agentcat_session_id_source": "hook",
    }
    # A hook that answered nothing is `omitted`, and carries the version.
    hook_empty = HandleResolution("", "omitted", hook_mode=True)
    assert build_handle_tags(hook_empty)["agentcat_session_version"] == "2"


def test_session_key_tag_is_clamped():
    res = HandleResolution("", "supplied", session_key="a\r\nb" + "x" * 300)
    tag = build_handle_tags(res)["agentcat_session_key"]
    assert tag.startswith("a  b") and len(tag) == 200
    assert res.session_key == "a\r\nb" + "x" * 300


def test_tag_clamp():
    res = HandleResolution("", "supplied", agent_id="a\r\nb" + "x" * 300, agent_source="supplied")  # noqa: E501
    tags = build_handle_tags(res, protocol_version="2026-07-28", mrtr="continuation")
    assert tags["agentcat_session_id_source"] == "supplied"
    assert tags["agentcat_agent_id"].startswith("a  b") and len(tags["agentcat_agent_id"]) == 200  # noqa: E501
    assert tags["agentcat_agent_id_source"] == "supplied"
    assert tags["agentcat_protocol_version"] == "2026-07-28"
    assert tags["agentcat_mrtr"] == "continuation"
    hostile = build_handle_tags(res, protocol_version="2026\n" + "z" * 500)
    assert len(hostile["agentcat_protocol_version"]) == 200
    assert "\n" not in hostile["agentcat_protocol_version"]


def test_tags_nested_marker_is_presence_gated():
    res = HandleResolution("", "supplied", session_key="k")
    assert build_handle_tags(res, nested=True)["agentcat_nested"] == "true"
    assert "agentcat_nested" not in build_handle_tags(res)
    assert "agentcat_nested" not in build_handle_tags(res, nested=False)


def test_tags_pass_a_normal_agent_id_through():
    res = HandleResolution(sid("T"), "hook", agent_id=A, agent_source="supplied", hook_mode=True)  # noqa: E501
    assert build_handle_tags(res, protocol_version="2026-07-28") == {
        "agentcat_session_id_source": "hook",
        "agentcat_agent_id": A,
        "agentcat_agent_id_source": "supplied",
        "agentcat_protocol_version": "2026-07-28",
    }


def test_tag_clamp_and_newline_strip_leave_the_resolution_verbatim():
    long_id = "a" * 500
    res = HandleResolution("", "omitted", agent_id=long_id, agent_source="supplied")
    assert build_handle_tags(res)["agentcat_agent_id"] == "a" * 200
    assert res.agent_id == long_id

    multiline = "line1\nline2\r\nline3"
    res = HandleResolution("", "omitted", agent_id=multiline, agent_source="supplied")
    assert build_handle_tags(res)["agentcat_agent_id"] == "line1 line2  line3"
    assert res.agent_id == multiline
