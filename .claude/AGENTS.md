# Agent Templates — Rules for Modification

These rules apply ONLY when modifying agent templates in this repository. An "agent template" is any top-level directory with the `agent-` prefix, excluding TypeScript/JavaScript templates (e.g., `agent-langchain-ts`).

## CRITICAL: Sync After Modifying Shared Sources

Shared files are copied from source-of-truth directories into each template. **Never manually edit synced copies** (e.g. `{template}/quickstart.py`, `{template}/start_app.py`, `{template}/evaluate_agent.py`) — always edit the source file in `.scripts/source/` or `.claude/skills/` first, then run the sync command to propagate changes to all templates.

| Source directory | Sync command | What it syncs |
|---|---|---|
| `.scripts/source/` | `uv run python .scripts/sync-scripts.py` | `quickstart.py`, `start_app.py`, `evaluate_agent.py`, `grant_lakebase_permissions.py`, `preflight.py`, plus `.github/workflows/deploy.yml` for templates with `has_actions: True` (with `{{BUNDLE_NAME}}` substitution) |
| `.claude/skills/` | `uv run python .scripts/sync-skills.py` | All skill directories under `{template}/.claude/skills/` |

After modifying any source file, run the corresponding sync command and commit the synced copies.

## Template Registry

`.scripts/templates.py` is the canonical registry — see `TEMPLATES` dict for the full list of templates, their SDKs, and bundle names. All sync scripts and e2e tests import from it.

To add a new template: add its entry to `TEMPLATES` in `.scripts/templates.py`, create the directory, then run both sync commands.

## Template Conventions

### Handler naming

All handlers live in `agent_server/agent.py`. Use `@invoke()` and `@stream()` decorators from `mlflow.genai.agent_server`:

```python
@invoke()
async def invoke_handler(request: ResponsesAgentRequest) -> ResponsesAgentResponse: ...

@stream()
async def stream_handler(request: ResponsesAgentRequest) -> AsyncGenerator[ResponsesAgentStreamEvent, None]: ...
```

LangGraph `invoke_handler` delegates to `stream_handler`. OpenAI SDK `invoke_handler` calls `Runner.run()` independently. ADK `invoke_handler` delegates to `stream_handler` (collecting `response.output_item.done` items).

### MLflow autologging

- LangGraph templates: `mlflow.langchain.autolog()`
- OpenAI SDK templates: `mlflow.openai.autolog()` + `set_trace_processors([])`
- ADK templates: `mlflow.litellm.autolog()` (ADK calls the model through LiteLLM, so LiteLLM autolog captures the model spans)

All handlers tag traces with: `mlflow.update_current_trace(metadata={"mlflow.trace.session": session_id})`

### MCP server initialization

- **LangGraph**: `DatabricksMultiServerMCPClient` wrapping `DatabricksMCPServer` objects. Tools fetched once at agent init via `.get_tools()`.
- **OpenAI SDK**: `McpServer` used as async context manager per-request: `async with await init_mcp_server() as mcp_server:`
- **ADK**: `MCPToolset` (with `StreamableHTTPConnectionParams`, `Authorization: Bearer` header) added to the agent's `tools` list. Needs the `mcp` extra, which `agent-adk` installs by default (`google-adk[mcp]>=2.11.0`). That extra also satisfies litellm 1.106+, which imports `mcp>=2.2` on every tool-calling completion. `litellm` is capped below 1.106.3 to match google-adk's own extras, because 1.107.0 was a compromised release.

### Session/memory patterns

| Pattern | SDK | Class | ID field |
|---|---|---|---|
| Short-term memory | LangGraph | `AsyncCheckpointSaver` | `thread_id` via `config["configurable"]` |
| Long-term memory | LangGraph | `AsyncDatabricksStore` | `user_id` via `config["configurable"]` |
| Short-term memory | OpenAI | `AsyncDatabricksSession` | `session_id` passed to `Runner.run(..., session=)` |
| Short-term memory | ADK | `DatabaseSessionService` (Lakebase) — *not shipped; base `agent-adk` is stateless* | `session_id` passed to `runner.run_async(..., session_id=)` |

All memory templates return the ID in `custom_outputs` so clients can reuse it.

The base `agent-adk` template is stateless: it replays client-carried history into a fresh
`InMemorySessionService` each request via `agent_server.utils.seed_session_history`, and adapts ADK
`Event`s to `ResponsesAgentStreamEvent`s via `process_adk_events`. The model is reached through
`LiteLlm(model="openai/<endpoint>", api_base="{host}/serving-endpoints", api_key=<token>)`; the
per-request bearer token comes from `get_bearer_token()` (the SDK credential chain).
Client `system` / `developer` items are not replayed as events. `build_instruction()` appends
them to the agent's `INSTRUCTION` for that turn, passed through `instruction_provider()` so ADK
doesn't treat `{braces}` in client text as session-state placeholders.

### `databricks.yml` conventions

- `bundle.name` uses underscores: `agent_langgraph`
- App `name` uses hyphens: `agent-langgraph`
- App command: `["uv", "run", "start-app"]`
- Lakebase resources use `permission: 'CAN_CONNECT_AND_CREATE'`
- Lakebase templates use `<your-lakebase-instance-name>` as placeholder — quickstart replaces it
- Templates do not define a DAB-managed experiment resource (`resources.experiments`); instead, the app resource references an experiment by ID (initially empty), and quickstart fills in the literal experiment ID
- Agent templates declare a `serving_endpoint` app resource named `llm-endpoint` (permission `CAN_QUERY`) whose `name` is the agent's model. `databricks.yml` and `app.yaml` set `LLM_MODEL` from it (`value_from` / `valueFrom: "llm-endpoint"`), and `agent_server/agent.py` reads `LLM_MODEL`, falling back to the same model name for local runs. This grants the app's service principal query access to the model on deploy (and, via the matching `manifest.yaml` `serving_endpoint_spec`, on UI-based creation) without a manual grant. To change the model, change this resource's `name` (and the fallback in `agent.py`).

### `app.yaml` files

The base conversational templates (`agent-langgraph`, `agent-adk`, `agent-openai-agents-sdk`) and `agent-non-conversational` have `app.yaml` files for UI-based template creation in the Databricks UI. These are separate from `databricks.yml` and use `valueFrom` (camelCase) for resource references. Multiagent variants do not need separate `app.yaml` files.

### Per-template AGENTS.md

Each template has its own `{template}/AGENTS.md` (loaded via `{template}/CLAUDE.md`). These are maintained individually and are **not synced** — they contain template-specific guidance for end users.

## Tests

### Quickstart unit tests

The quickstart unit tests (`test_quickstart.py`) live in `.scripts/source/` but have no `pyproject.toml` of their own. Run them from `.scripts/agent-integration-tests/` which has pytest installed:

```bash
cd .scripts/agent-integration-tests && uv run pytest ../source/test_quickstart.py -v
```

### E2E integration tests

Tests live in `.scripts/agent-integration-tests/`. Run from that directory.

**Default runs both local and deploy.** Only add `--skip-deploy` or `--skip-local` when the user explicitly asks.

**CRITICAL: Never pipe test output through `head`, `tail`, or other truncating commands.** This sends SIGPIPE to pytest, killing it before cleanup and leaving template files dirty. Always run pytest directly and use `run_in_background` to check on it later.

```bash
# DEFAULT: All templates in parallel (local + deploy)
uv run pytest test_e2e.py -v -n 8

# Single template (still runs both local + deploy)
uv run pytest test_e2e.py -v --template agent-langgraph

# Sequential with live output (for debugging)
uv run pytest test_e2e.py -v -n0 -s --template agent-langgraph
```

Template test configs are in `.scripts/agent-integration-tests/template_config.py`.

### Deploy validation & functional e2e (all templates)

Beyond the agent `test_e2e.py` suite, `.scripts/agent-integration-tests/` also has
two broader, serial (`-p no:xdist`) suites that run against ONE shared Databricks
App (`template-e2e-test`): `validate_templates.py` (deploys each template's source
and browser-verifies it serves — config in `validation-config.yaml`) and
`functional_test.py` (drives each exemplar's real UI/protocol). A template with no
`app.yaml` (bundle-only) gets one synthesized from its `databricks.yml` app config for
the deploy copy. Both need the shared app's resource bindings + an SSO storageState (`auth_setup.py`). **Use the
`validate-templates` skill** (`.claude/skills/validate-templates/` — repo-dev only,
not synced into templates) for prerequisites, commands, and how to read the reports.

## Security Scanning (semgrep)

Databricks Apps runs semgrep against each deployment's source and records the result on the deployment, so every template must scan cleanly. The deploy validation (`validate_templates.py`) checks it: after the serve checks it reads the deployment's scan from the Apps API, puts it in the report's Scan column, and fails the template on any ERROR finding, or when it reports findings that can't be read (`--val-scan strict` also fails when the platform produced no scan result; `--val-scan off` skips it). Keep it clean when editing:

- Prefer real fixes. If a false positive comes from how the code is written rather than what it does (e.g. a ruamel.yaml instance named `yaml`, so `yaml.load(...)` matches a PyYAML rule), rewording it is better than a suppression. Otherwise, when a finding is a false positive (e.g. `subprocess` with a script-built argument list, calls to Databricks endpoints flagged by OpenAI-platform rules), suppress it inline with a `noscan` comment that cites the rule ID(s) plus a short justification, for example `// noscan: databricks.js.sql-injection.template-literal -- values are $n parameters` (`#` in Python). The `js` and `ts` variants of a rule often fire on the same line, so cite both. Put the comment on the line above the flagged line; a trailing comment on the first line of a multi-line template literal would land inside the string.
- Agent `pyproject.toml` files set `exclude-newer = "7 days"` under `[tool.uv]` (dependency cooldown; needs uv >= 0.9.17). npm `package.json` dependencies use exact versions.
- Pin GitHub Actions to commit SHAs (with the tag in a trailing comment).

## Editing Workflow Summary

1. **Changing a shared script** (`quickstart.py`, `start_app.py`, `evaluate_agent.py`) — edit in `.scripts/source/`, run `uv run python .scripts/sync-scripts.py`
2. **Changing a skill** — edit in `.claude/skills/`, run `uv run python .scripts/sync-skills.py`
3. **Changing template-specific agent code** — edit directly in `{template}/agent_server/`
4. **Adding a new template** — add to `.scripts/templates.py`, create directory, run both sync commands
5. **Changing `databricks.yml`** — edit directly in the template (not synced)
6. **After any change** — run e2e tests: `cd .scripts/agent-integration-tests && uv run pytest test_e2e.py -v -n 8 --skip-deploy`
7. **After any change** — review this file (`.claude/AGENTS.md`) and each affected template's `AGENTS.md` for inaccuracies, then update them to reflect the new state
