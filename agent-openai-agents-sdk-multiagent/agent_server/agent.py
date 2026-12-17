"""
Multi-agent orchestrator template.

!! SUBAGENTS NOT CONFIGURED !!
The app starts with no subagents, but until you enable at least one entry in
SUBAGENTS below, every request gets a setup message instead of an answer. To
enable one, replace its placeholder values. Search for "TODO:" to find all
values that need to be set.

This agent demonstrates querying multiple backends from a single orchestrator:
  1. Another agent deployed as a Databricks App  (via DatabricksOpenAI Responses API)
  2. A Genie space                                (via built-in Databricks MCP server)
  3. A knowledge-assistant serving endpoint        (via DatabricksOpenAI Responses API)
  4. A model on a serving endpoint                 (via DatabricksOpenAI Responses API)

NOTE: The serving endpoint tools use the Responses API exclusively. Your
endpoints must be Responses API-compatible — these appear as "Agent
(Responses)" in the Task column on the Serving UI in Databricks. Endpoints
that only support the Chat Completions API ("LLM" task type) will NOT work
with this template as-is.
"""

import logging
import os
from contextlib import AsyncExitStack
from typing import AsyncGenerator
from uuid import uuid4

import mlflow
from agents import Agent, Runner, function_tool, set_default_openai_api, set_default_openai_client
from agents.tracing import set_trace_processors
from databricks_openai import AsyncDatabricksOpenAI
from databricks_openai.agents import McpServer
from mlflow.genai.agent_server import invoke, stream
from mlflow.types.responses import (
    ResponsesAgentRequest,
    ResponsesAgentResponse,
    ResponsesAgentStreamEvent,
    create_text_delta,
    create_text_output_item,
)

from agent_server.history import normalize_history_items
from agent_server.utils import (
    build_mcp_url,
    get_session_id,
    get_user_workspace_client,
    process_agent_stream_events,
)

# The model comes from the app's `llm-endpoint` serving-endpoint resource:
# databricks.yml and app.yaml set LLM_MODEL from it, so changing the endpoint
# there changes both the model and the app's permission to query it. The default
# is used when LLM_MODEL isn't set, for example in local runs.
LLM_MODEL = os.getenv("LLM_MODEL", "databricks-claude-sonnet-5-5")
print(f"Agent model: {LLM_MODEL} (from {'LLM_MODEL' if os.getenv('LLM_MODEL') else 'default'})", flush=True)

# ---------------------------------------------------------------------------
# TODO: Configure the subagents for your environment.
#   - Uncomment and configure entries in SUBAGENTS to add backends the
#     orchestrator can call.  Each entry becomes a separate tool.
#   - "type" determines how the backend is called:
#       "app"              → Responses API via apps/<endpoint>
#       "serving_endpoint" → Responses API via <endpoint> (must be task type
#                            agent/v1/responses, shown as "Agent (Responses)"
#                            on the Serving UI)
#       "genie"            → Databricks MCP server for a Genie space
#                            (requires "space_id" instead of "endpoint")
# ---------------------------------------------------------------------------

SUBAGENTS = [
    # Uncomment and configure the subagents you need. Until at least one is enabled,
    # requests get NO_SUBAGENTS_MESSAGE instead of an answer.
    #
    # {
    #     "name": "genie",
    #     "type": "genie",
    #     "space_id": "<YOUR-GENIE-SPACE-ID>",  # UUID from the Genie space URL
    #     "description": (
    #         "Query a Genie space for structured data analysis. "
    #         "Use this for questions about data, metrics, and tables."
    #     ),
    # },
    # {
    #     "name": "app_agent",
    #     "type": "app",
    #     "endpoint": "<YOUR-APP-AGENT-NAME>",  # TODO: set to your Databricks App name
    #     "description": (
    #         "Query a specialist agent deployed as a Databricks App. "
    #         "Use this for questions the specialist app agent handles."
    #     ),
    # },
    # {
    #     "name": "knowledge_assistant",
    #     "type": "serving_endpoint",
    #     "endpoint": "<YOUR-KNOWLEDGE-ASSISTANT-ENDPOINT>",  # flat name, NOT a Vector Search index
    #     "description": (
    #         "Query the knowledge-assistant endpoint on Model Serving. "
    #         "Use this for knowledge-base / documentation lookups. "
    #         "The endpoint must have task type agent/v1/responses."
    #     ),
    # },
    # {
    #     "name": "serving_endpoint",
    #     "type": "serving_endpoint",
    #     "endpoint": "<YOUR-SERVING-ENDPOINT>",
    #     "description": (
    #         "Query a model hosted on a Databricks Model Serving endpoint. "
    #         "Use this for questions best answered by the serving model. "
    #         "The endpoint must have task type agent/v1/responses."
    #     ),
    # },
]

# Returned instead of calling the model when SUBAGENTS is empty (see the handlers below).
NO_SUBAGENTS_MESSAGE = (
    "This orchestrator has no subagents configured, so it has nothing to answer your question "
    "with yet. To set one up, open `agent_server/agent.py`, uncomment an entry in the `SUBAGENTS` "
    "list (or add your own) and replace its placeholder values. Then add the same resource to "
    "`databricks.yml` so the app can access it, restart the app, and try again. "
    "See the Configuration section of README.md for details."
)

# ---------------------------------------------------------------------------
# Client setup
# ---------------------------------------------------------------------------

# NOTE: this will work for all databricks models OTHER than GPT-OSS, which uses a slightly different API
set_default_openai_client(AsyncDatabricksOpenAI())
set_default_openai_api("chat_completions")
set_trace_processors([])  # only use mlflow for trace processing
mlflow.openai.autolog()
logging.getLogger("mlflow.utils.autologging_utils").setLevel(logging.ERROR)
logger = logging.getLogger(__name__)
if not SUBAGENTS:
    logger.warning(
        "No subagents are configured in SUBAGENTS (agent_server/agent.py). The app is starting, "
        "but every request will get a setup message instead of an answer. "
        "See the Configuration section of README.md."
    )

# Async client used inside tool functions to query other agents / endpoints
_tool_client = AsyncDatabricksOpenAI()
MAX_SUBAGENT_QUESTION_CHARS = 10_000

# ---------------------------------------------------------------------------
# Subagent tools — one tool per non-genie SUBAGENTS entry
# ---------------------------------------------------------------------------


def _make_subagent_tool(subagent: dict):
    """Create a function_tool for a single subagent definition."""
    endpoint = subagent["endpoint"]
    model = f"apps/{endpoint}" if subagent["type"] == "app" else endpoint

    async def _call(question: str) -> str:
        if len(question) > MAX_SUBAGENT_QUESTION_CHARS:
            return f"Question too long (limit {MAX_SUBAGENT_QUESTION_CHARS} characters); shorten it and retry."
        # Calls a Databricks endpoint/app, not the OpenAI platform, so OpenAI-only
        # abuse-monitoring params like safety_identifier don't apply.
        response = await _tool_client.responses.create(  # nosemgrep: openai-missing-safety-identifier-python
            model=model,
            input=[{"role": "user", "content": question}],
        )
        return response.output_text

    # Give the function a unique name and docstring so the orchestrator
    # sees it as a distinct, well-described tool.
    _call.__name__ = f"query_{subagent['name']}"
    _call.__doc__ = subagent["description"]
    return function_tool(_call)


subagent_tools = [_make_subagent_tool(sa) for sa in SUBAGENTS if sa["type"] != "genie"]


# ---------------------------------------------------------------------------
# MCP server + orchestrator agent
# ---------------------------------------------------------------------------


def build_mcp_servers() -> list[McpServer]:
    """Build a Genie MCP server for each genie subagent configured (usually 0 or 1)."""
    return [
        McpServer(url=build_mcp_url(f"/api/2.0/mcp/genie/{sa['space_id']}"), name="Genie")
        for sa in SUBAGENTS
        if sa["type"] == "genie"
    ]


async def connect_healthy_mcp_servers(
    stack: AsyncExitStack, servers: list[McpServer]
) -> tuple[list[McpServer], list[str]]:
    """Connect each MCP server and verify it can actually list its tools.

    The Agents SDK lists each server's tools lazily inside ``Runner.run``, so a server that
    connects but fails at list time (e.g. an unauthorized Genie space) would otherwise crash
    the whole request — including the unrelated subagent tools. We list tools here, per
    server: healthy servers are kept; any that fails to connect OR to list is dropped and its
    name returned, so the orchestrator runs with whatever is available instead of erroring out.

    Returns (healthy_servers, unavailable_names).
    """
    healthy: list[McpServer] = []
    unavailable: list[str] = []
    for server in servers:
        name = getattr(server, "name", "MCP server")
        try:
            connected = await stack.enter_async_context(server)
            await connected.list_tools()  # forces the connectivity + authorization check now
            healthy.append(connected)
        except Exception:
            logger.warning("MCP server %r unavailable; continuing without it.", name, exc_info=True)
            unavailable.append(name)
    return healthy, unavailable


def create_orchestrator_agent(
    mcp_servers: list[McpServer], unavailable_tools: list[str] | None = None
) -> Agent:
    """Build the orchestrator agent with all tools and MCP servers."""
    # TODO: Update these instructions to match the tools you keep or add.
    # The more specific the instructions, the more accurately the agent will
    # route requests to the right tool.
    instructions = (
        "You are an orchestrator agent. Route the user's request to the "
        "most appropriate tool or data source:\n"
        "- Use the Genie MCP tools for questions about structured data.\n"
        "- Use query_app_agent for questions that the specialist app agent handles.\n"
        "- Use query_knowledge_assistant for knowledge-base / documentation lookups.\n"
        "- Use query_serving_endpoint for questions best answered by the serving model.\n"
        "If unsure, ask the user for clarification."
    )
    if unavailable_tools:
        names = ", ".join(sorted(set(unavailable_tools)))
        instructions += (
            f"\n\nThese data sources are currently UNAVAILABLE (not authorized or unreachable "
            f"right now): {names}. If answering requires one of them, briefly tell the user it "
            "isn't available right now instead of guessing, and use whatever else you have."
        )
    return Agent(
        name="Orchestrator",
        instructions=instructions,
        model=LLM_MODEL,
        mcp_servers=mcp_servers,
        tools=subagent_tools,
    )


# ---------------------------------------------------------------------------
# MLflow Responses API handlers
# ---------------------------------------------------------------------------


@invoke()
async def invoke_handler(request: ResponsesAgentRequest) -> ResponsesAgentResponse:
    if session_id := get_session_id(request):
        mlflow.update_current_trace(metadata={"mlflow.trace.session": session_id})
    if not SUBAGENTS:
        item_id = str(uuid4())
        return ResponsesAgentResponse(output=[create_text_output_item(NO_SUBAGENTS_MESSAGE, item_id)])
    # Optionally use the user's workspace client for on-behalf-of authentication
    # user_workspace_client = get_user_workspace_client()
    async with AsyncExitStack() as stack:
        servers, unavailable = await connect_healthy_mcp_servers(stack, build_mcp_servers())
        agent = create_orchestrator_agent(servers, unavailable)
        messages = normalize_history_items([i.model_dump() for i in request.input])
        result = await Runner.run(agent, messages)
        return ResponsesAgentResponse(output=[item.to_input_item() for item in result.new_items])


@stream()
async def stream_handler(request: ResponsesAgentRequest) -> AsyncGenerator[ResponsesAgentStreamEvent, None]:
    if session_id := get_session_id(request):
        mlflow.update_current_trace(metadata={"mlflow.trace.session": session_id})
    if not SUBAGENTS:
        item_id = str(uuid4())
        yield ResponsesAgentStreamEvent(**create_text_delta(NO_SUBAGENTS_MESSAGE, item_id))
        yield ResponsesAgentStreamEvent(
            type="response.output_item.done",
            item=create_text_output_item(NO_SUBAGENTS_MESSAGE, item_id),
        )
        return
    # Optionally use the user's workspace client for on-behalf-of authentication
    # user_workspace_client = get_user_workspace_client()
    async with AsyncExitStack() as stack:
        servers, unavailable = await connect_healthy_mcp_servers(stack, build_mcp_servers())
        agent = create_orchestrator_agent(servers, unavailable)
        messages = normalize_history_items([i.model_dump() for i in request.input])
        result = Runner.run_streamed(agent, input=messages)

        async for event in process_agent_stream_events(result.stream_events()):
            yield event
