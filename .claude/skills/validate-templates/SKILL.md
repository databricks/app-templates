---
name: validate-templates
description: "Deploy-validate and functionally exercise the app templates against a shared Databricks App. Use when: (1) reviewing a PR that changes templates, (2) checking which templates deploy and serve, (3) running the e2e/deploy-validation or functional-e2e suites, (4) regenerating the validation report. Repo-dev tool — NOT synced into templates."
---

# Validate Templates (deploy + functional)

Two complementary suites in `.scripts/agent-integration-tests/`, both **serial**
(one shared app) — always pass `-p no:xdist`, never `-n`:

- **Deploy validation** (`validate_templates.py`): deploys each template's source
  into ONE shared app and confirms it serves. `verify: html` loads the app in a
  real browser (SSO storageState) and asserts the per-template `expect` string(s)
  render in the hydrated DOM (so a generic 404 / error page / framework shell
  can't false-pass — `html` templates MUST declare `expect`); `spa` asserts the
  page references built JS/CSS assets (for framework-provided SPAs with no fixed
  text, e.g. the agent chat UI); `mcp`/`api` assert non-5xx and not-login; `build`
  runs `npm ci && npm run build` locally (no deploy); `obo` deploys like `html` but
  its `expect` must be a **success signal** that renders only if the forwarded
  user token's downstream call succeeded (requires the shared app to have the
  OBO scopes — see Prerequisites; obo entries without `expect` are skipped). The same run also includes
  **deployed crash-handling cases** (`test_crash_diagnostics_deployed`, verify `crash`):
  it deploys the `crash-examples/` fixtures, confirms each CRASHES on startup, and
  confirms the diagnostic traceback reaches `<app-url>/logz` — then restores the
  shared app. Writes `logs/validation-report.md`.
- **Functional e2e** (`functional_test.py`): drives each exemplar's real UI/protocol
  (Playwright etc.) `--target local` or `--target deployed`. Writes
  `logs/functional-report.md`.

See `.scripts/agent-integration-tests/AGENTS.md` for module-level detail.

## Prerequisites

1. **Databricks CLI profile** with access to the workspace (default `dogfood`).
   Pass it via `DATABRICKS_CONFIG_PROFILE=<profile>`.
2. **Shared app** `template-e2e-test` (name/profile in `validation-config.yaml`),
   with these resource KEYS bound and granted to its service principal — the keys
   must match what templates reference via `valueFrom`:
   `serving-endpoint`, `sql-warehouse`, `postgres` (Lakebase Autoscaling),
   `database` (Lakebase Provisioned), `genie-space`, `uc-volume`, `experiment`, and
   `table` (UC table `main.apps_e2e_docreview.input`, `SELECT`; see prerequisite 6).
   Resource bindings can be added to an existing app. Change just the bindings, so
   nothing else is reset: `databricks apps create-update <app> --json @body.json` with
   `{"update_mask": "resources", "app": {"name": "<app>", "resources": [...all of them...]}}`.
3. **SSO storageState** for the deploy/browser and `--target deployed` runs —
   deployed apps sit behind SSO, which can't be scripted headlessly. Create/refresh
   it (one-time human login; expires ~daily):
   ```bash
   cd .scripts/agent-integration-tests
   uv run --no-sync python auth_setup.py \
     https://template-e2e-test-<id>.<region>.databricksapps.com .auth/dogfood.json
   ```
   A row failing with **"app redirected to SSO login — storageState invalid/expired"**
   means re-run `auth_setup.py`.
4. **OBO (`verify: obo`): the shared app needs `--forward-user-access-token` and the
   union of the OBO templates' user scopes**: `sql`, `dashboards.genie`, `files.files`,
   `serving.serving-endpoints`, `catalog.connections`, `ai-gateway`,
   `unity-catalog:read`. Scopes can be added to an existing app, with the same masked
   update as the bindings (`"update_mask": "user_api_scopes"`, with the full list). A
   new scope takes about **10 minutes** to reach `X-Forwarded-Access-Token`, and only
   after the user accepts the new consent screen: wait, then re-run `auth_setup.py`
   (step 3) and accept. Check with a real OBO call that needs the new scope; the
   scope list on the app isn't proof.
5. **`mcp-server-open-api-spec` fixtures** (one-time, shared). The app loads an
   OpenAPI spec from the bound `uc-volume` and calls the API through a UC HTTP
   connection with the signed-in user's token, so the user who ran `auth_setup.py`
   needs `USE CONNECTION` on it (the owner has it):
   ```bash
   # httpbin echoes each request, so the harness can see which headers reached the API.
   # The token is a dummy; httpbin needs no auth.
   databricks connections create -p dogfood --json '{"name": "apps-e2e-httpbin",
     "connection_type": "HTTP", "options": {"host": "https://httpbin.org", "port": "443",
     "base_path": "/", "bearer_token": "e2e-dummy-not-a-secret"}}'
   databricks fs cp -p dogfood \
     .scripts/agent-integration-tests/fixtures/mcp-openapi-httpbin-spec.json \
     "dbfs:/Volumes/<uc-volume catalog>/<schema>/<volume>/mcp-openapi-e2e/httpbin-spec.json"
   ```
   `validation-config.yaml` points the template at both (`replace`) and makes three
   MCP tool calls as the user (`mcp_calls`): list the endpoints, forward `Accept`
   to httpbin, and confirm `X-HTTP-Method-Override` is refused.
6. **`appkit-document-processing-review` fixtures** (one-time, shared). The app reads
   `INPUT_TABLE` and appends approvals as the signed-in user, and it only accepts a
   plain `catalog.schema.table` name (no hyphens), so it gets its own schema,
   `main.apps_e2e_docreview`. Its page image sits in a subfolder of the shared
   `uc-volume`, the case the template's image paths have to get right. As a user
   who can create the schema:
   ```bash
   # Run fixtures/docreview/setup.sql on the shared app's SQL warehouse (one
   # statement at a time with the SQL statements API, or paste it into the SQL
   # editor), then upload the page image it cites:
   databricks fs mkdir -p dogfood \
     "dbfs:/Volumes/<uc-volume catalog>/<schema>/<volume>/docreview-e2e"
   databricks fs cp -p dogfood \
     .scripts/agent-integration-tests/fixtures/docreview/page0.png \
     "dbfs:/Volumes/<uc-volume catalog>/<schema>/<volume>/docreview-e2e/page0.png"
   ```
   `setup.sql` hard-codes the dogfood volume path in the document's `image_uri`;
   change it if the shared volume differs. The template reads `INPUT_TABLE` from
   `valueFrom: table`, so bind `main.apps_e2e_docreview.input` on the shared app
   under the key `table` (prerequisite 2). Each run appends approvals to the
   fixture's append-only log, which is expected.

## Running

```bash
cd .scripts/agent-integration-tests

# Deploy-validate ALL templates (serial; ~1 hr). Writes logs/validation-report.md
DATABRICKS_CONFIG_PROFILE=dogfood uv run --no-sync pytest validate_templates.py -p no:xdist -v

# A subset (repeatable --val-template)
DATABRICKS_CONFIG_PROFILE=dogfood uv run --no-sync pytest validate_templates.py -p no:xdist -v \
  --val-template streamlit-hello-world-app --val-template agent-langgraph

# Only ensure the shared app exists, skip deploys
... --val-setup-only

# Dependency-only changes (lockfile bumps): npm ci + npm run build for EVERY
# template with a package.json, whatever its verify mode (incl. OBO). No deploy.
... --val-force-build

# ...then prove they install + serve on the Apps runtime: deploy every selected
# template through the shared app with one verify mode (e.g. spa for build/OBO)
... --val-verify-as spa -k test_validate_template

# Changing e2e-chatbot-app-next? Its consumers (Python agents via start_app.py,
# agent-langchain-ts via setup-ui.sh) clone it from GitHub main at startup, so a
# plain deploy tests main's UI. Vendor this checkout's copy into them instead:
... --val-bundle-chatbot-ui --val-template agent-langgraph --val-template agent-langchain-ts

# Functional e2e (local apps on this machine)
DATABRICKS_CONFIG_PROFILE=dogfood uv run --no-sync pytest functional_test.py -p no:xdist -v --target local
# ...against the deployed shared app
... --target deployed
```

Run long suites with `run_in_background` and tail `logs/validate-<template>.log`.
**Never pipe pytest through `head`/`tail`** — SIGPIPE kills cleanup and leaves
templates dirty. Deploy progress is written to `logs/validate-<template>.log` (not
stdout).

## Interpreting results

**Security scan.** After a template serves, the run reads the Apps security scan of
that deployment (semgrep, run by the platform during the build) and puts it in the
report's Scan column. Any ERROR finding fails the template, with the rule and
location in the error; WARNING/INFO findings are listed but pass. A `FINDINGS`
status whose findings can't be read (the findings API keeps returning none) also
fails, since one of them could be an ERROR. No usable result
(`UNAVAILABLE` etc.) passes but is shown, since it's the platform's side; use
`--val-scan strict` to fail on that too, or `--val-scan off` to skip. If every scan
is `UNAVAILABLE`, restart the shared app's compute (`databricks apps stop`, then
`start`) after a runtime rollout, and check again.

`logs/validation-report.md` groups templates by outcome. Expected non-pass buckets
that are **not** template bugs:

- **OBO not yet wired** (`verify: obo` with no `expect`) — on-behalf-of-user
  templates are testable on the shared app (prerequisite 4), but an entry runs only
  once it declares a success-signal `expect` (plus `mcp_calls` for an MCP server);
  until then it's reported skipped. Wire it up rather than treating the skip as
  coverage.
- **Bundle-only templates** (no `app.yaml`, only `databricks.yml`) are deployed like
  any other: the harness synthesizes an `app.yaml` from `resources.apps.<key>.config`
  (`command`, and each env entry's `value` or `value_from` → `valueFrom`) in the
  deploy copy only, logs it, and labels the report's Mode column
  `deploy (app.yaml synthesized)`. The template's `replace` runs afterwards, so
  `valueFrom: llm-endpoint` → `serving-endpoint` works as for other agents. A
  `${...}` interpolation or an env entry without exactly one of `value`/`value_from`
  fails the template with a message naming the field.
- **Needs config** — e.g. a UC connection the shared app doesn't have.

A `verify: html` failure that reaches a 502 after the ~240s retry means the app
container never served (crash on startup) — check the app's build/runtime logs in
the Databricks Apps UI (CLI `apps logs` is SSO-blocked). A browser render failure
("did not render app content") means it served something that isn't the app.

## Adding / fixing coverage

- Deploy validation: edit `validation-config.yaml` (`<name>: { verify: html|spa|mcp|api|build|obo }`).
  `html` entries also need `expect:` — a substring (or list) the app renders, e.g.
  `{ verify: html, expect: "Todo List App" }`.
- Functional e2e: add a `FunctionalTemplate` to `functional_config.py`.
- Picking a verify mode: web UI → `html`; API-only (no UI at `/`) → `api`;
  MCP server → `mcp`; node/SPA you only want compiled → `build`; OBO → `obo`.
