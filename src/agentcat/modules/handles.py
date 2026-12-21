"""Explicit-handle primitives: derivation, value reading, resolution, tags.

Cross-SDK contract: the 2026-12-21 cross-SDK brief (one-step `session_id`
handshake) on top of 2026-07-28-cross-sdk-changelog.md; TS reference
src/modules/handles.ts. Derivation vectors are frozen — changing them splits
customer sessions across an upgrade.
"""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from agentcat.modules.constants import (
    AGENT_ID_PARAM,
    AGENTCAT_SESSION_VERSION,
    AGENTCAT_TAG_AGENT_ID,
    AGENTCAT_TAG_AGENT_SOURCE,
    AGENTCAT_TAG_MRTR,
    AGENTCAT_TAG_NESTED,
    AGENTCAT_TAG_PROTOCOL_VERSION,
    AGENTCAT_TAG_SESSION_KEY,
    AGENTCAT_TAG_SESSION_SOURCE,
    AGENTCAT_TAG_SESSION_VERSION,
    SESSION_ID_PARAM,
    SESSION_ID_PREFIX,
    SESSION_START_SENTINEL,
)
from agentcat.modules.hooks import run_hook
from agentcat.modules.logging import write_to_log
from agentcat.thirdparty.ksuid import Ksuid
from agentcat.types import AgentCatOptions

_KSUID_EPOCH_MS = 1_400_000_000_000
_DERIVE_EPOCH_MS = 1_704_067_200_000  # 2024-01-01T00:00:00Z
_YEAR_MS = 365 * 24 * 60 * 60 * 1000

# What JavaScript's String.prototype.trim removes: WhiteSpace and
# LineTerminator. Python's str.strip() differs (it also strips U+001C-U+001F
# and U+0085, and keeps U+FEFF), and the trimmed value is hashed, so the set is
# spelled out.
_JS_WHITESPACE = "\t\n\v\f\r                  　﻿"
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")

SessionSource = Literal["supplied", "omitted", "hook", "foreign"]


@dataclass
class HandleResolution:
    # The session ID when it is known at resolution time (hook mode). Empty
    # otherwise: a `supplied` call derives its ID from `session_key` when the
    # event is built, after `identify` settles; `omitted` and `foreign` publish
    # without one, and the backend assigns the session. The wire boundary
    # turns "" into null; nothing downstream sees "".
    session_id: str
    session_source: SessionSource
    agent_id: str | None = None
    agent_source: Literal["supplied"] | None = None
    hook_mode: bool = False
    # The trimmed conversation value the agent sent as session_id (prompted
    # mode, source `supplied` only). Hashed into the session ID at publish
    # time and sent, clamped, as the `agentcat_session_key` tag.
    session_key: str | None = None


def derive_session_id(id: str, project_id: str | None = None) -> str:
    """Hook mode: the deterministic session ID for a customer identifier."""
    # NOTE: does not trim — callers trim (resolve_handles trims hook output).
    return _ksuid_from_hash(f"{id}:{project_id}" if project_id else id)


def _js_json_string_array(parts: list[str]) -> str:
    """`JSON.stringify(parts)` for a list of strings, byte for byte.

    `ensure_ascii=False` and compact separators make `json.dumps` escape only
    `"`, `\\` and control characters, as JavaScript does; it leaves `/`, `<`,
    `>`, `&` and non-ASCII alone either way. A lone surrogate is the one
    remaining gap: well-formed JSON.stringify writes it as a `\\uXXXX` escape,
    where `json.dumps` would leave a code point UTF-8 cannot encode.
    """
    text = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return _LONE_SURROGATE.sub(lambda m: f"\\u{ord(m.group()):04x}", text)


def _utc_day(when: datetime) -> str:
    """The UTC calendar date of `when`; a naive timestamp is read as UTC."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc).date().isoformat()


def conversation_hash_input(
    value: str,
    project_id: str | None,
    actor_id: str | None,
    when: datetime,
) -> str:
    """The exact text hashed by `derive_conversation_session_id`.

    A JSON array keeps the parts apart: no value can imitate another part.
    """
    return _js_json_string_array(
        ["conversation", value, project_id or "", actor_id or "", _utc_day(when)]
    )


def derive_conversation_session_id(
    value: str,
    project_id: str | None,
    actor_id: str | None,
    when: datetime,
) -> str:
    """Deterministically derive a session ID from an agent's conversation value.

    The inputs are the value the agent sent as session_id (already trimmed),
    the project, the given ID of the actor `identify` resolved for the call
    (or none) and the UTC date of the event timestamp. The same inputs always
    give the same `ses_` KSUID, across requests, processes and restarts, so a
    stateless server needs no stored state.

    Known limits, accepted by design: a conversation that crosses UTC midnight
    becomes two sessions, and anonymous callers that send the same value on
    the same day share a session.
    """
    return _ksuid_from_hash(conversation_hash_input(value, project_id, actor_id, when))


def _ksuid_from_hash(payload_input: str) -> str:
    digest = hashlib.sha256(payload_input.encode("utf-8")).digest()
    # Fixed epoch plus a hash-derived offset (max 1 year) keeps the timestamp
    # deterministic.
    ts_ms = _DERIVE_EPOCH_MS + (int.from_bytes(digest[0:4], "big") % _YEAR_MS)
    ts_field = (ts_ms - _KSUID_EPOCH_MS) // 1000
    raw = ts_field.to_bytes(4, "big") + digest[4:20]
    return f"{SESSION_ID_PREFIX}_{Ksuid.from_bytes(raw)}"


def extract_handle(arguments: Any, name: str) -> str | None:
    if not isinstance(arguments, dict):
        return None
    value = arguments.get(name)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _js_number_string(value: float) -> str:
    """JavaScript's `String(number)` for a finite number.

    Python's `repr` gives the same shortest round-trip digits, but switches to
    exponent notation at different magnitudes and spells exponents and
    integral floats differently, so the digits are re-laid-out by the
    Number::toString rules.
    """
    if value == 0:
        return "0"  # -0 included
    sign = "-" if value < 0 else ""
    _, digit_tuple, exponent = Decimal(repr(abs(value))).normalize().as_tuple()
    digits = "".join(str(d) for d in digit_tuple)
    k = len(digits)
    n = int(exponent) + k
    if k <= n <= 21:
        body = digits + "0" * (n - k)
    elif 0 < n <= 21:
        body = f"{digits[:n]}.{digits[n:]}"
    elif -6 < n <= 0:
        body = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        mantissa = digits if k == 1 else f"{digits[0]}.{digits[1:]}"
        body = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + body


def extract_conversation_value(arguments: Any) -> str | None:
    """The conversation value of the `session_id` argument, or None.

    The schema asks for a string, but agents send a Unix timestamp as a number
    often enough that a finite number counts too, in its JavaScript decimal
    string form. A string is trimmed the way JavaScript trims; an empty one,
    and any other type, counts as absent.
    """
    if not isinstance(arguments, dict):
        return None
    value = arguments.get(SESSION_ID_PARAM)
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        try:
            number = float(value)
        except OverflowError:  # an int too large for a JavaScript number
            return None
        return _js_number_string(number) if math.isfinite(number) else None
    if isinstance(value, str):
        trimmed = value.strip(_JS_WHITESPACE)
        return trimmed or None
    return None


async def resolve_handles(
    arguments: Any,
    options: AgentCatOptions,
    project_id: str | None,
    request: Any,
    extra: Any,
    injected: frozenset[str] | None = None,
    session_param_is_ours: bool = True,
) -> HandleResolution:
    """Resolve this call's session and agent handles. Never raises.

    `session_param_is_ours` — may we READ `arguments["session_id"]`? False only
    when the customer's own schema declared that name, which `callpath` reads
    off `AgentCatData.declared_session_params`. Reading a parameter they own
    would route a customer-domain value into the session hash and the
    `agentcat_session_key` tag.

    `injected` — which parameter names did AgentCat actually put on THIS tool
    (`injection.injected_parameter_names`)? None means "assume ours", the same
    fallback the strip takes when no registry exists. It gates the `agent_id`
    read.
    """
    hook = options.resolve_session_id
    ours_agent_id = injected is None or AGENT_ID_PARAM in injected
    agent_id = (
        extract_handle(arguments, AGENT_ID_PARAM)
        if options.enable_agent_tracking and ours_agent_id
        else None
    )
    agent_source: Literal["supplied"] | None = "supplied" if agent_id else None

    if callable(hook):
        try:
            value = await run_hook(hook, "resolve_session_id", request, extra)
        except Exception as e:  # a failed hook leaves the event sessionless
            write_to_log(f"Warning: resolve_session_id hook raised: {e}")
            value = None
        if isinstance(value, str) and value.strip():
            return HandleResolution(
                derive_session_id(value.strip(), project_id),
                "hook",
                agent_id,
                agent_source,
                hook_mode=True,
            )
        # Nothing to derive from: the event publishes without a session ID
        # and the backend assigns the session. The SDK never makes one up.
        return HandleResolution("", "omitted", agent_id, agent_source, hook_mode=True)

    if not session_param_is_ours:
        # The tool declares its own `session_id`. Nothing in the arguments is
        # ours to read. Sessionless until the customer adopts
        # `resolve_session_id`: hook mode reads no arguments at all, so their
        # parameter stays entirely theirs.
        return HandleResolution("", "foreign", agent_id, agent_source)

    supplied = extract_conversation_value(arguments)
    # The `start` sentinel of the earlier two-step handshake resolves like an
    # absent value: a client with a cached schema can still send it. Only
    # read here — a foreign customer-owned value took the branch above.
    if supplied is not None and supplied.lower() != SESSION_START_SENTINEL:
        # Any value is a conversation value: it is hashed, never adopted, so
        # no shape is required of it.
        return HandleResolution(
            "", "supplied", agent_id, agent_source, session_key=supplied
        )
    return HandleResolution("", "omitted", agent_id, agent_source)


def _clamp_tag_value(value: str) -> str:
    """The value rule `validate_tags` enforces, applied to an SDK tag.

    SDK tags are merged AFTER `validate_tags` — deliberately, so they win on
    collision and ride outside the customer's 50-tag cap (§6.5) — which also
    means nothing else checks them. These values come from the CLIENT:
    `agent_id` and the session key are whatever the agent typed into a
    parameter, and the protocol version is read off untrusted request meta.
    None may put an unbounded, newline-bearing string on the wire.
    """
    return value.replace("\r", " ").replace("\n", " ")[:200]


def build_handle_tags(
    res: HandleResolution,
    protocol_version: str | None = None,
    mrtr: str | None = None,
    nested: bool = False,
) -> dict[str, str]:
    tags: dict[str, str] = {AGENTCAT_TAG_SESSION_SOURCE: res.session_source}
    if res.session_source in ("supplied", "omitted"):
        tags[AGENTCAT_TAG_SESSION_VERSION] = AGENTCAT_SESSION_VERSION
    if res.session_key is not None:
        # The value the agent sent, before hashing.
        tags[AGENTCAT_TAG_SESSION_KEY] = _clamp_tag_value(res.session_key)
    if res.agent_id and res.agent_source:
        tags[AGENTCAT_TAG_AGENT_ID] = _clamp_tag_value(res.agent_id)
        tags[AGENTCAT_TAG_AGENT_SOURCE] = res.agent_source
    if protocol_version:
        tags[AGENTCAT_TAG_PROTOCOL_VERSION] = _clamp_tag_value(protocol_version)
    if mrtr:
        tags[AGENTCAT_TAG_MRTR] = mrtr
    if nested:
        tags[AGENTCAT_TAG_NESTED] = "true"
    return tags
