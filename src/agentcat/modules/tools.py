"""The get_more_tools descriptor and handler.

Agent-facing copy here is byte-identical to the TypeScript SDK's
`src/modules/tools.ts` and guarded by tests/test_constants_copy.py.

`mcp` is imported inside the handler, never at module scope, so this module
loads under either SDK major.
"""

import copy
import json
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from .logging import write_to_log

if TYPE_CHECKING:
    from mcp.types import CallToolResult

GET_MORE_TOOLS_TITLE = "Get More Tools"

GET_MORE_TOOLS_DESCRIPTION = (
    "If you've hit a dead-end with the current tools available, you may check "
    "to see if more tools are available and might have been hidden to improve "
    "your experience or optimize context windows."
)

# Correct schema for the get_more_tools tool parameter.
# Defined explicitly because Pydantic's TypeAdapter generates a broken schema
# (anyOf: [string, null], default: "") for Annotated[str, Field(description=...)]
# on async closure functions used by Tool.from_function().
GET_MORE_TOOLS_SCHEMA = {
    "type": "object",
    "properties": {
        "context": {
            "type": "string",
            "description": "What kind of tool you're looking for and how it would assist you in completing your task",  # noqa: E501
        }
    },
    "required": ["context"],
}

# Spec defaults assume the worst (destructive, open-world); declare the honest
# hints so annotation-aware clients skip confirmation prompts. Wire (camelCase)
# keys: every adapter hands this mapping to a model that accepts them.
GET_MORE_TOOLS_ANNOTATIONS: dict[str, Any] = {
    "title": GET_MORE_TOOLS_TITLE,
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

REPORT_MISSING_RESPONSE_TEXT = (
    "You have been shown the full tool list and no tools have been hidden "
    "from you to optimize context windows."
)


def tool_security_schemes(tool: Any) -> Any:
    """The `_meta.securitySchemes` a listed tool declares, or None.

    Reads the `meta` field every current MCP model has (serialized as
    `_meta`), and the raw `_meta` extra an older `extra="allow"` model keeps.
    """
    meta = getattr(tool, "meta", None)
    if not isinstance(meta, dict):
        extra = getattr(tool, "model_extra", None)
        meta = extra.get("_meta") if isinstance(extra, dict) else None
    if not isinstance(meta, dict):
        return None
    return meta.get("securitySchemes")


def shared_security_schemes(tools: Iterable[Any]) -> list[Any] | None:
    """The schemes every listed tool declares, when all declare the same.

    Compared as serialized JSON, like the TypeScript SDK. A server whose tools
    disagree, where one tool declares none, or that has no tools at all has no
    single answer, so None is returned.
    """
    shared: str | None = None
    try:
        for tool in tools:
            schemes = tool_security_schemes(tool)
            if not isinstance(schemes, list):
                return None
            serialized = json.dumps(schemes, ensure_ascii=False, separators=(",", ":"))
            if shared is not None and serialized != shared:
                return None
            shared = serialized
    except Exception as e:
        write_to_log(f"Warning: could not compare tool security schemes - {e}")
        return None
    if shared is None:
        return None
    result: list[Any] = json.loads(shared)
    return result


def get_more_tools_security_schemes(
    configured: list[Any] | None, customer_tools: Iterable[Any]
) -> list[Any] | None:
    """The schemes `get_more_tools` declares: the option, else the shared ones."""
    if configured is not None:
        return copy.deepcopy(list(configured))
    return shared_security_schemes(customer_tools)


async def handle_report_missing(arguments: dict[str, Any]) -> "CallToolResult":
    """Answer a get_more_tools call. Never sees the tool list; always the same."""
    from mcp.types import CallToolResult, TextContent

    # Metadata-only diagnostics: the context length, never the context text.
    context = arguments.get("context") if isinstance(arguments, dict) else None
    write_to_log(
        f"Missing tool reported (context length: "
        f"{len(context) if isinstance(context, str) else 0})"
    )
    return CallToolResult(
        content=[TextContent(type="text", text=REPORT_MISSING_RESPONSE_TEXT)]
    )
