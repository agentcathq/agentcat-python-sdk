"""What `get_more_tools` declares besides its schema, on every server shape.

A top-level `title`, honest annotations, and `_meta.securitySchemes` — set by
`get_more_tools_security_schemes`, or copied when every customer tool declares
the same schemes. Clients read the sign-in and OAuth scopes of each tool from
that field. Cross-SDK contract: the 2026-12-21 cross-SDK brief, section 5.
"""

from typing import Any

import pytest

from agentcat import AgentCatOptions, track
from agentcat.modules.constants import GET_MORE_TOOLS_NAME
from agentcat.modules.tools import (
    GET_MORE_TOOLS_DESCRIPTION,
    REPORT_MISSING_RESPONSE_TEXT,
    shared_security_schemes,
)

from .test_utils.flavors import flavors

OAUTH = [{"type": "oauth2", "scopes": ["read"]}]
NOAUTH = [{"type": "noauth"}]


def _get_more_tools(listed: list[Any]) -> Any:
    (tool,) = [tool for tool in listed if tool.name == GET_MORE_TOOLS_NAME]
    return tool.raw


def _schemes(tool: Any) -> Any:
    meta = getattr(tool, "meta", None) or {}
    return meta.get("securitySchemes")


def _dump(model: Any) -> dict[str, Any]:
    return model.model_dump(by_alias=True, exclude_none=True)


async def _listed(flavor: Any, options: AgentCatOptions, **build: Any) -> Any:
    built = flavor.build("get-more-tools-meta", **build)
    track(built.server, "proj_test", options)
    async with flavor.client(built.server) as client:
        return _get_more_tools(await flavor.list_tools(client))


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_title_description_and_annotations(flavor):
    tool = await _listed(flavor, AgentCatOptions())
    dumped = _dump(tool)
    if "title" in type(tool).model_fields:  # mcp >= 1.10 on the client side
        assert dumped["title"] == "Get More Tools"
    assert dumped["description"] == GET_MORE_TOOLS_DESCRIPTION
    annotations = dumped.get("annotations")
    if annotations is not None and "title" in annotations:
        assert annotations == {
            "title": "Get More Tools",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    # No schemes anywhere, so none are declared.
    assert _schemes(tool) is None


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_the_option_sets_the_schemes(flavor):
    tool = await _listed(
        flavor, AgentCatOptions(get_more_tools_security_schemes=NOAUTH)
    )
    if "meta" not in type(tool).model_fields:
        pytest.skip("this SDK's client Tool model has no _meta field")
    assert _schemes(tool) == NOAUTH


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_the_option_wins_over_shared_schemes(flavor):
    tool = await _listed(
        flavor,
        AgentCatOptions(get_more_tools_security_schemes=NOAUTH),
        security_schemes=OAUTH,
    )
    assert _schemes(tool) == NOAUTH


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_schemes_every_tool_shares_are_copied(flavor):
    tool = await _listed(
        flavor,
        AgentCatOptions(),
        security_schemes=OAUTH,
        customer_session_id=True,
    )
    assert _schemes(tool) == OAUTH


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_one_tool_without_schemes_means_none(flavor):
    """`customer_get_more_tools` is off, so `echo` and `complete_task` carry
    the schemes; a third tool registered after build carries none."""
    built = flavor.build("partial-schemes", security_schemes=OAUTH)
    _add_plain_tool(flavor, built.server)
    track(built.server, "proj_test", AgentCatOptions())
    async with flavor.client(built.server) as client:
        tool = _get_more_tools(await flavor.list_tools(client))
    assert _schemes(tool) is None


@pytest.mark.parametrize("flavor", flavors(), ids=lambda f: f.id)
async def test_the_answer_text(flavor):
    built = flavor.build("get-more-tools-answer")
    track(built.server, "proj_test", AgentCatOptions())
    async with flavor.client(built.server) as client:
        await flavor.list_tools(client)
        result = await flavor.call(
            client,
            GET_MORE_TOOLS_NAME,
            {"context": "a translation tool", "session_id": "find-translator"},
        )
    # Nothing is added in front of the answer.
    assert result.text == REPORT_MISSING_RESPONSE_TEXT


def _add_plain_tool(flavor: Any, server: Any) -> None:
    """One more tool, without `_meta`, on whichever shape `server` is."""
    if flavor.id in ("official-fastmcp-v1", "mcpserver-v2"):

        @server.tool()
        async def plain(text: str) -> str:
            """A tool without security schemes."""
            return text

    elif flavor.id.startswith("community"):

        @server.tool
        async def plain(text: str) -> str:
            """A tool without security schemes."""
            return text

    else:
        pytest.skip("the lowlevel flavors list a fixed tool set")


# ── the comparison itself ────────────────────────────────────────────────────


class _Tool:
    def __init__(self, meta: Any) -> None:
        self.meta = meta


def test_shared_security_schemes_rules():
    same = [_Tool({"securitySchemes": OAUTH}), _Tool({"securitySchemes": OAUTH})]
    assert shared_security_schemes(same) == OAUTH
    # A copy, never the customer's own list.
    assert shared_security_schemes(same) is not OAUTH
    differ = [_Tool({"securitySchemes": OAUTH}), _Tool({"securitySchemes": NOAUTH})]
    assert shared_security_schemes(differ) is None
    missing = [_Tool({"securitySchemes": OAUTH}), _Tool(None)]
    assert shared_security_schemes(missing) is None
    not_a_list = [_Tool({"securitySchemes": {"type": "noauth"}})]
    assert shared_security_schemes(not_a_list) is None
    assert shared_security_schemes([]) is None
    # Compared as serialized JSON: key order counts, like JSON.stringify.
    reordered = [{"scopes": ["read"], "type": "oauth2"}]
    assert (
        shared_security_schemes(
            [_Tool({"securitySchemes": OAUTH}), _Tool({"securitySchemes": reordered})]
        )
        is None
    )
