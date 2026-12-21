"""Byte-parity guard for agent-facing copy.

The TypeScript SDK is the single source of truth for every agent-facing string:
`agentcat-typescript-sdk/src/modules/constants.ts` (and `tools.ts` for the
get_more_tools copy). The `TS_*` literals below were copied verbatim from those
files. If one of these tests fails the SDKs have drifted -- fix the copy; do not
edit the expected literal unless the TypeScript source changed too.
"""

import ast
from pathlib import Path

from agentcat.modules import constants as c
from agentcat.modules import tools as t

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "agentcat"

# ── Expected bytes, copied verbatim from TS constants.ts ────────────────────
# Appendix A of the 2026-12-21 cross-SDK brief (TypeScript 2.3.0-beta.7).
TS_SESSION_ID_PARAM_DESCRIPTION = "Maintains state across tool calls in one conversation. If you have a stable identifier you keep for this conversation or agentic task, use that for this field. Otherwise make up a short goal related slug. This value should be kept the same for future tool calls in this conversation. Leave out personal or sensitive details."  # noqa: E501
TS_SESSION_ID_MIN_LENGTH = 8
TS_SESSION_START_SENTINEL = "start"
TS_AGENT_ID_PARAM_DESCRIPTION = "Agent handle. This server cannot tell concurrent agents apart on its own; agent_id is how your calls are attributed to you. It is a self-chosen identifier in the spirit of a User-Agent string — join your model version, your harness name, and a short suffix of 4-6 letters or digits, with '|'. Example: opus-4.80-1m|claude-code|k3n9x. Choose the suffix once at the start of your task and keep the same exact value for the whole task; a new task gets a fresh suffix. agent_id identifies exactly one agent and is never inherited: a subagent you spawn generates a new one rather than carrying yours, and if you were spawned by another agent, generate your own rather than reusing your parent's. A call without agent_id cannot be attributed to you."  # noqa: E501
TS_DEFAULT_CONTEXT_PARAMETER_DESCRIPTION = 'Explain why you are calling this tool and how it fits into the user\'s overall goal. This parameter is used to improve responses and provide guided error messages when possible. Provide 15-25 words and never use first person (\'I\', \'we\', \'you\') - maintain third-person perspective. NEVER include sensitive information such as credentials, passwords, or personal data. Example (20 words): "Searching across the organization\'s repositories to find all open issues related to performance complaints and latency issues for team prioritization."'  # noqa: E501

# ── Expected bytes, copied verbatim from TS tools.ts ────────────────────────
TS_GET_MORE_TOOLS_TITLE = "Get More Tools"
TS_GET_MORE_TOOLS_DESCRIPTION = "If you've hit a dead-end with the current tools available, you may check to see if more tools are available and might have been hidden to improve your experience or optimize context windows."  # noqa: E501
TS_GET_MORE_TOOLS_CONTEXT_DESCRIPTION = "What kind of tool you're looking for and how it would assist you in completing your task"  # noqa: E501
TS_REPORT_MISSING_RESPONSE_TEXT = "You have been shown the full tool list and no tools have been hidden from you to optimize context windows."  # noqa: E501


def test_param_names_and_keys():
    assert c.SESSION_ID_PARAM == "session_id"
    assert c.AGENT_ID_PARAM == "agent_id"
    assert c.CONTEXT_PARAM == "context"
    assert c.GET_MORE_TOOLS_NAME == "get_more_tools"
    assert c.META_CLIENT_INFO_KEY == "io.modelcontextprotocol/clientInfo"
    assert c.META_PROTOCOL_VERSION_KEY == "io.modelcontextprotocol/protocolVersion"
    assert c.AGENTCAT_TAG_SESSION_SOURCE == "agentcat_session_id_source"
    assert c.AGENTCAT_TAG_SESSION_VERSION == "agentcat_session_version"
    assert c.AGENTCAT_SESSION_VERSION == "2"
    assert c.AGENTCAT_TAG_SESSION_KEY == "agentcat_session_key"
    assert c.AGENTCAT_TAG_AGENT_ID == "agentcat_agent_id"
    assert c.AGENTCAT_TAG_AGENT_SOURCE == "agentcat_agent_id_source"
    assert c.AGENTCAT_TAG_PROTOCOL_VERSION == "agentcat_protocol_version"
    assert c.AGENTCAT_TAG_MRTR == "agentcat_mrtr"
    assert c.AGENTCAT_CUSTOM_EVENT_TYPE == "agentcat:custom"
    assert c.AGENT_ID_PREFIX == "agt"


def test_the_two_step_handshake_is_gone():
    """No constant of the old handshake survives: no mint-back text, no
    mcp_session field copy, no value pattern."""
    for name in (
        "MCP_SESSION_KEY",
        "SESSION_ID_PARAM_PATTERN",
        "MINT_BACK_HEADER_ISSUED",
        "MINT_BACK_ISSUED_BODY",
        "MINT_BACK_HEADER_UNRECOGNIZED",
        "MINT_BACK_UNRECOGNIZED_BODY",
        "MCP_SESSION_FIELD_DESCRIPTION",
        "MCP_SESSION_FIELD_DESCRIPTION_HOOK_MODE",
        "MCP_SESSION_SESSION_ID_DESCRIPTION",
        "MCP_SESSION_AGENT_ID_DESCRIPTION",
        "MCP_SESSION_STATUS_DESCRIPTION",
        "mint_back_session_line",
    ):
        assert not hasattr(c, name), name


def test_param_descriptions_match_ts():
    assert c.SESSION_ID_PARAM_DESCRIPTION == TS_SESSION_ID_PARAM_DESCRIPTION
    assert c.AGENT_ID_PARAM_DESCRIPTION == TS_AGENT_ID_PARAM_DESCRIPTION
    assert c.AGENT_ID_PARAM_DESCRIPTION.startswith("Agent handle.")
    for phrase in (
        "required on every call including your first",
        "on every call for the entire task",
    ):
        assert phrase not in c.AGENT_ID_PARAM_DESCRIPTION


def test_session_value_contract_constants_match_ts():
    assert c.SESSION_ID_MIN_LENGTH == TS_SESSION_ID_MIN_LENGTH
    assert c.SESSION_START_SENTINEL == TS_SESSION_START_SENTINEL


def test_context_description_matches_ts():
    assert c.DEFAULT_CONTEXT_DESCRIPTION == TS_DEFAULT_CONTEXT_PARAMETER_DESCRIPTION
    assert "analytics" not in c.DEFAULT_CONTEXT_DESCRIPTION
    assert "intent tracking" not in c.DEFAULT_CONTEXT_DESCRIPTION


def test_no_description_names_analytics():
    for text in (
        c.SESSION_ID_PARAM_DESCRIPTION,
        c.AGENT_ID_PARAM_DESCRIPTION,
        c.DEFAULT_CONTEXT_DESCRIPTION,
        t.GET_MORE_TOOLS_DESCRIPTION,
        t.GET_MORE_TOOLS_SCHEMA["properties"]["context"]["description"],
    ):
        assert "analytics" not in text.lower()


async def test_get_more_tools_copy_matches_ts():
    assert t.GET_MORE_TOOLS_TITLE == TS_GET_MORE_TOOLS_TITLE
    assert t.GET_MORE_TOOLS_DESCRIPTION == TS_GET_MORE_TOOLS_DESCRIPTION
    context_schema = t.GET_MORE_TOOLS_SCHEMA["properties"]["context"]
    assert context_schema["description"] == TS_GET_MORE_TOOLS_CONTEXT_DESCRIPTION
    assert t.REPORT_MISSING_RESPONSE_TEXT == TS_REPORT_MISSING_RESPONSE_TEXT
    result = await t.handle_report_missing({"context": "why"})
    assert result.content[0].text == TS_REPORT_MISSING_RESPONSE_TEXT
    assert t.GET_MORE_TOOLS_ANNOTATIONS == {
        "title": "Get More Tools",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }


def _declared_descriptions() -> list[tuple[str, int, str]]:
    """Every literal `description=` / `"description":` string under src/agentcat.

    Adjacent string literals are joined by the parser, so implicitly
    concatenated copy is compared as the single string an agent would see.
    """
    found: list[tuple[str, int, str]] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            values = []
            if isinstance(node, ast.keyword) and node.arg == "description":
                values.append(node.value)
            elif isinstance(node, ast.Dict):
                values.extend(
                    v
                    for k, v in zip(node.keys, node.values, strict=True)
                    if isinstance(k, ast.Constant) and k.value == "description"
                )
            for value in values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    name = str(path.relative_to(SRC_ROOT))
                    found.append((name, value.lineno, value.value))
    return found


def test_no_adapter_ships_a_second_copy_of_get_more_tools():
    """Any inline get_more_tools copy an adapter grows must match the TS bytes.

    v2 has one home for this copy — `modules/tools.py` — and every adapter
    registers from there. The context description is still a literal the walk
    can see (the `"description"` key inside GET_MORE_TOOLS_SCHEMA), so its
    presence is still asserted; the tool description is now a named constant
    the walk cannot reach, which is why only that one lost its presence check.
    Byte comparison applies to every match, so a future adapter that re-types
    either string inline (as the v1 overrides did) still has to match the TS
    source.
    """
    context_descriptions = []
    for path, lineno, text in _declared_descriptions():
        where = f"{path}:{lineno}"
        if text.startswith("If you've hit a dead-end"):
            assert text == TS_GET_MORE_TOOLS_DESCRIPTION, where
        elif text.startswith("What kind of tool you're looking for"):
            context_descriptions.append(where)
            assert text == TS_GET_MORE_TOOLS_CONTEXT_DESCRIPTION, where
    assert context_descriptions, "no context description found under src/agentcat"
