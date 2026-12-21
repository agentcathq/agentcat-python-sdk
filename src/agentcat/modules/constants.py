LOG_PATH = "agentcat.log"  # Default log file path
SESSION_ID_PREFIX = "ses"
EVENT_ID_PREFIX = "evt"
AGENTCAT_API_URL = "https://api.agentcat.com"  # Default API URL for AgentCat events
AGENTCAT_SOURCE = "agentcat"  # Source attribution for telemetry exporters
DEFAULT_CONTEXT_DESCRIPTION = "Explain why you are calling this tool and how it fits into the user's overall goal. This parameter is used to improve responses and provide guided error messages when possible. Provide 15-25 words and never use first person ('I', 'we', 'you') - maintain third-person perspective. NEVER include sensitive information such as credentials, passwords, or personal data. Example (20 words): \"Searching across the organization's repositories to find all open issues related to performance complaints and latency issues for team prioritization.\""

# Maximum number of exceptions to capture in a cause chain
MAX_EXCEPTION_CHAIN_DEPTH = 10

# Maximum number of stack frames to capture per exception
MAX_STACK_FRAMES = 50

# Internal SDK diagnostics (privacy-first, metadata-only OTLP logs)
DIAGNOSTICS_SCOPE_NAME = "agentcat-diagnostics"
DEFAULT_DIAGNOSTICS_ENDPOINT = "https://otel.agentcat.com"
# Public shared ingestion key — NOT a secret; ships in the package to deter
# drive-by traffic, paired with a server-side rate limit. Override with the
# DIAGNOSTICS_TOKEN env var. Must match the collector's bearer token (same
# literal as the TypeScript SDK).
DEFAULT_DIAGNOSTICS_TOKEN = "dgk_sdk_diag_3f9a2c7e1b8d4065af2e9c1d7b6a4f80"

# ── Explicit handles: injected parameter names & wire keys ───────────────────
SESSION_ID_PARAM = "session_id"
AGENT_ID_PARAM = "agent_id"
CONTEXT_PARAM = "context"
GET_MORE_TOOLS_NAME = "get_more_tools"
AGENT_ID_PREFIX = "agt"  # reserved; server-side agent minting was removed
META_CLIENT_INFO_KEY = "io.modelcontextprotocol/clientInfo"
META_PROTOCOL_VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
AGENTCAT_TAG_SESSION_SOURCE = "agentcat_session_id_source"
# Marks events whose session ID follows the derived (one-step) session logic,
# so the backend can tell them from the two-step handshake of 2.0-2.2.
AGENTCAT_TAG_SESSION_VERSION = "agentcat_session_version"
AGENTCAT_SESSION_VERSION = "2"
# The raw conversation value the agent sent as session_id, before hashing.
AGENTCAT_TAG_SESSION_KEY = "agentcat_session_key"
AGENTCAT_TAG_AGENT_ID = "agentcat_agent_id"
AGENTCAT_TAG_AGENT_SOURCE = "agentcat_agent_id_source"
AGENTCAT_TAG_PROTOCOL_VERSION = "agentcat_protocol_version"
AGENTCAT_TAG_MRTR = "agentcat_mrtr"
# Presence-gated: rides only on tools/call events the customer's own server
# made from inside another tracked call (a code-mode sandbox, a tool calling
# a sibling tool). Value is always "true"; absent on agent-facing calls.
AGENTCAT_TAG_NESTED = "agentcat_nested"
AGENTCAT_CUSTOM_EVENT_TYPE = "agentcat:custom"

# ── Explicit handles: agent-facing copy (byte-identical to TS constants.ts) ──
# Source of truth: agentcat-typescript-sdk/src/modules/constants.ts (and the
# copy spec it cites). Do not reword here without changing the TS SDK first;
# tests/test_constants_copy.py enforces byte parity.
SESSION_ID_PARAM_DESCRIPTION = "Maintains state across tool calls in one conversation. If you have a stable identifier you keep for this conversation or agentic task, use that for this field. Otherwise make up a short goal related slug. This value should be kept the same for future tool calls in this conversation. Leave out personal or sensitive details."
# Advertised in the schema only: a schema-validating client refuses a shorter
# value, while the SDK still accepts and hashes any non-empty value.
SESSION_ID_MIN_LENGTH = 8
# Sentinel of the earlier two-step handshake. A client with a cached schema can
# still send it, so it is compared case-insensitively after trimming and
# resolved exactly like an omitted session_id.
SESSION_START_SENTINEL = "start"
AGENT_ID_PARAM_DESCRIPTION = "Agent handle. This server cannot tell concurrent agents apart on its own; agent_id is how your calls are attributed to you. It is a self-chosen identifier in the spirit of a User-Agent string — join your model version, your harness name, and a short suffix of 4-6 letters or digits, with '|'. Example: opus-4.80-1m|claude-code|k3n9x. Choose the suffix once at the start of your task and keep the same exact value for the whole task; a new task gets a fresh suffix. agent_id identifies exactly one agent and is never inherited: a subagent you spawn generates a new one rather than carrying yours, and if you were spawned by another agent, generate your own rather than reusing your parent's. A call without agent_id cannot be attributed to you."
