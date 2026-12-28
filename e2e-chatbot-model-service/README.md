<a href="https://docs.databricks.com/aws/en/ai-gateway/query-model-services">
  <h1 align="center">Databricks Model Service Chat Template</h1>
</a>

<p align="center">
    A chat application template for interacting with a Unity Catalog model service via the Databricks Unity Gateway, built with ExpressJS, React, Vercel AI SDK, Databricks authentication, and optional Lakebase (database) integration.
</p>

<p align="center">
  <a href="#features"><strong>Features</strong></a> ·
  <a href="#running-locally"><strong>Running Locally</strong></a> ·
  <a href="#deployment"><strong>Deployment</strong></a> ·
  <a href="#optional-chat-ui-features"><strong>Optional Features</strong></a>
</p>
<br/>

This template provides a fully functional chat app for Unity Catalog model services (queried via the Databricks Unity Gateway) deployed on Databricks,
but has some [known limitations](#known-limitations) for other use cases. Work is in progress on addressing these limitations.

## Features

- **Databricks Model Service Integration**: Direct connection to a Unity Catalog model service via the Unity Gateway's OpenAI-compatible `/ai-gateway/mlflow/v1/chat/completions` endpoint
- **Databricks Authentication**: Uses Databricks authentication to identify end users of the chat app and securely manage their conversations.
- **Persistent Chat History (Optional)**: Leverages Databricks Lakebase (Postgres) for storing conversations, with governance and tight lakehouse integration. Can also run in ephemeral mode without database.
- **User Feedback Collection (Optional)**: Thumbs up/down feedback on assistant messages, stored as MLflow assessments on the underlying traces. Requires an MLflow experiment resource to be configured.

## Prerequisites

1. **Databricks model service**: you need access to a Databricks workspace containing a Unity Catalog model service to chat with (a 3-part UC name, e.g. `system.ai.claude-sonnet-4-5`).
2. **Set up Databricks authentication**
   - Install the latest version of the [Databricks CLI](https://docs.databricks.com/en/dev-tools/cli/install.html). On macOS, do this via:
   ```bash
   brew install databricks
   brew upgrade databricks && databricks -v
   ```
   - Run the following to configure authentication.
     In the snippet below, `DATABRICKS_CONFIG_PROFILE` is the name of the Databricks CLI profile under which to configure
     authentication. If desired, you can update this to a name of your choice, e.g. `dev_workspace`.
   ```bash
     export DATABRICKS_CONFIG_PROFILE='chatbot_template'
     databricks auth login --profile "$DATABRICKS_CONFIG_PROFILE"
   ```

## Deployment

This project includes a [Databricks Asset Bundle (DAB)](https://docs.databricks.com/aws/en/dev-tools/bundles/apps-tutorial) configuration that simplifies deployment by automatically creating and managing all required resources.

1. **Clone the repo**:
   ```bash
   git clone https://github.com/databricks/app-templates
   cd e2e-chatbot-model-service
   ```
2. **Databricks authentication**: Ensure auth is configured as described in [Prerequisites](#prerequisites).
3. **Specify the model service**: Set `model_service_name` in `databricks.yml` to the 3-part Unity Catalog name of the model service to chat with (e.g. `system.ai.claude-sonnet-4-5`).

   The optional commented-out sections in `databricks.yml` allow you to enable:
   - **Persistent chat history** — uncomment the two optional `TODO` database blocks to provision and bind a Lakebase database. See [Database Modes](#database-modes) for details. **Tip:** run `./scripts/quickstart.sh` to do this automatically.
   - **User feedback collection** — uncomment the optional `TODO` experiment block and set the experiment ID. Also requires a database (both database `TODO` blocks must be uncommented). See [Feedback Collection](#feedback-collection) for details. **Tip:** `./scripts/quickstart.sh` can provision the database for you, but the experiment ID still needs to be set manually (see [Feedback Collection](#feedback-collection)).
4. **Validate the bundle configuration**:

   ```bash
   databricks bundle validate
   ```

5. **Deploy the bundle**. The first deployment may take several minutes for provisioning resources (especially if database is enabled), but subsequent deployments are fast:

   ```bash
   databricks bundle deploy
   ```

   This creates:

   - **App resource** ready to start
   - **Lakebase database instance** (only if database resource is uncommented)

6. **Start the app**:

   ```bash
   databricks bundle run databricks_chatbot
   ```

7. **View deployment summary** (useful for debugging deployment issues):
   ```bash
   databricks bundle summary
   ```

### Deployment Targets

The bundle supports multiple environments:

- **dev** (default): Development environment
- **staging**: Staging environment for testing
- **prod**: Production environment

To deploy to a specific target:

```bash
databricks bundle deploy -t staging
```

## Running Locally

### Quick Start (Recommended)

Use our automated quickstart script for the fastest setup experience:

1. **Clone the repository**:

   ```bash
   git clone https://github.com/databricks/app-templates
   cd e2e-chatbot-model-service
   ```

2. **Run the quickstart script**:

   ```bash
   ./scripts/quickstart.sh
   ```

   > **Note:** `quickstart.sh` prompts directly for your Unity Catalog model service name (3-part UC name) and writes it to `DATABRICKS_MODEL_SERVICE` in `.env` for local development.

   The quickstart script will:
   - **Install prerequisites** - Automatically installs jq, nvm, Node.js 22, and Databricks CLI
   - **Configure authentication** - Helps you select or create a Databricks CLI profile
   - **Configure the model service** - Prompts for your model service name (see note above)
   - **Database setup (optional)** - Choose persistent chat history or ephemeral mode
   - **Deploy to Databricks (optional)** - Optionally deploys resources and provisions database
   - **Configure local environment** - Automatically creates and populates .env
   - **Run migrations** - Sets up database schema if database is enabled

   The script handles the entire setup process automatically, including waiting for database provisioning and configuring connection details.

3. **Start the application**:

   Use the convenience script:
   ```bash
   ./scripts/start-app.sh
   ```

   Or manually:
   ```bash
   npm install  # Install/update dependencies
   npm run dev  # Start development server
   ```

   The app starts on [localhost:3000](http://localhost:3000) (frontend) and [localhost:3001](http://localhost:3001) (backend)

   **Tip:** The `start-app.sh` script is useful for quickly starting the app after initial setup, as it ensures dependencies are up-to-date before starting the dev server.

### Manual Setup (Alternative)

If you prefer to configure the environment manually:

1. **Clone and install**:

   ```bash
   git clone https://github.com/databricks/app-templates
   cd e2e-chatbot-model-service
   npm install
   ```

2. **Set up environment variables**:

   ```bash
   cp .env.example .env
   ```

   Address the TODOs in `.env`, specifying your Databricks CLI profile, model service name (`DATABRICKS_MODEL_SERVICE`), and database connection details.

3. **Run the application**:

   ```bash
   npm run dev
   ```

   The app starts on [localhost:3000](http://localhost:3000)

### Optional Chat UI Features

The chat UI supports two optional features that can be enabled by updating `databricks.yml`:

### User Feedback

Users can give thumbs up/down on assistant responses. Feedback is stored as [MLflow assessments](https://docs.databricks.com/aws/en/generative-ai/agent-evaluation/assessments) on the underlying traces, making it easy to review and act on in the MLflow Experiment Tracking UI.

Feedback is **disabled by default**. See [Feedback Collection](#feedback-collection) for setup instructions.

> **Note:** If you're using one of the conversational agent templates (e.g. `agent-openai-agents-sdk`, `agent-langgraph`), their `databricks.yml` already creates and binds an MLflow experiment — feedback works automatically after `databricks bundle deploy`, with no extra configuration required.

### Persistent Chat History

By default, conversation messages are stored in memory and lost when the server restarts. To persist chat history across sessions, bind a Lakebase database in `databricks.yml`.

See [Database Modes](#database-modes) for setup instructions.

---

## Database Modes

The application supports two operating modes:

#### Persistent Mode (with Database)

This is the default mode when database environment variables are configured. In this mode:

- Chat conversations are saved to Postgres/Lakebase
- Users can access their chat history via the sidebar
- Conversations persist across sessions
- A database connection is required (POSTGRES_URL or PGDATABASE env vars)

#### Ephemeral Mode (without Database)

The application can also run without a database. In this mode:

- Chat conversations work normally but are **not saved**
- The sidebar shows "No chat history available"
- A small "Ephemeral" indicator appears in the header
- Users can still have conversations with the AI, but history is lost on page refresh

#### Selecting a Database Mode

The application will default to "Ephemeral mode" when no database environment variables are set.
To run in persistent mode, ensure your environment contains the following database variables:

```bash
# Useful for local development
POSTGRES_URL=...

# OR

# Handled for you when using Databricks Apps
PGUSER=...
LAKEBASE_INSTANCE_NAME=... # Optional explicit Provisioned instance name
PGDATABASE=...
PGHOST=...
```

For local `PG*` connections, authenticate with `databricks auth login` and set
`DATABRICKS_CONFIG_PROFILE`. The app prefers the Lakebase credentials API for the
Postgres password. `PGPASSWORD` is not used. Set `LAKEBASE_INSTANCE_NAME` to skip
discovery, which requires permission to list the instance in the workspace.

Bundle deployments set the instance name in `databricks.yml` under `config.env`,
including during build-time migrations. If binding an existing instance, set that
value to the bound instance's name. For apps created in the workspace UI, the
optional `LAKEBASE_INSTANCE_NAME` in `app.yaml` must use an explicit `value`.
`valueFrom: database` gives the host, not the instance name. The app principal
needs `CAN_CONNECT_AND_CREATE` on the database binding.

When the name cannot be discovered, existing deployments continue using workspace
OAuth as the database password and log one compatibility warning. Discovery is
retried when the cached password refreshes. An explicit name or successful lookup
uses scoped database credentials, and credential API failures remain errors.
Set the explicit instance name and redeploy to use scoped credentials without
requiring listing access.

The app will detect the absence or presence of database configuration and automatically run in the correct mode.

#### Enabling Database After Installation

If you initially installed the template without database support (ephemeral mode) and want to add persistent chat history later, you can re-run the quickstart script:

```bash
./scripts/quickstart.sh
```

When prompted about enabling persistent chat history, select "Yes". The script will:
- Uncomment the required database sections in `databricks.yml`
- Optionally deploy the Lakebase database instance
- Configure your `.env` file with database connection details
- Run database migrations if the database is provisioned
- Set up your local environment with the correct database settings

The script handles all configuration automatically, including:
- Detecting your Databricks workspace and authentication
- Calculating the correct database instance name for your target environment
- Retrieving the database host (PGHOST) after provisioning
- Updating environment variables with the correct values

**Manual Steps (Alternative):**

If you prefer to enable the database manually:

1. **Edit `databricks.yml`** - Uncomment both database sections:
   - Database instance resource (`chatbot_lakebase`) around line 18
   - Database resource binding (`- name: database`) around line 41

2. **Deploy the database**:
   ```bash
   databricks bundle deploy
   ```
   (First deployment takes several minutes for provisioning)

3. **Configure `.env`** with database variables:
   ```bash
   PGUSER=your-databricks-username
   PGHOST=your-postgres-host  # Get with: ./scripts/get-pghost.sh
   PGDATABASE=databricks_postgres
   PGPORT=5432
   ```

4. **Run database migrations**:
   ```bash
   npm run db:migrate
   ```

## Feedback Collection

The chat app supports optional thumbs up/down feedback on assistant messages. When enabled, feedback is stored as [MLflow assessments](https://docs.databricks.com/aws/en/generative-ai/agent-framework/chat-app) on the traces emitted by your model service, making it easy to review and act on in the MLflow UI.

Feedback is **disabled by default**. A "Feedback disabled" badge appears in the header when it is not configured.

> **Note:** Feedback vote persistence (restoring thumbs up/down state on page reload) requires a database. The quickstart script can provision the database in one step; the feedback experiment ID must still be set manually (see below).

### Recommended: use the quickstart script for the database

Run the interactive setup script to provision the Lakebase database needed for feedback vote persistence:

```bash
./scripts/quickstart.sh
```

The script can't auto-detect a linked MLflow experiment for a model service, so it won't uncomment the feedback `TODO` block for you. It will:
1. Prompt for your model service name and offer to enable persistent chat history, uncommenting both database `TODO` blocks in `databricks.yml`
2. Tell you to set `MLFLOW_EXPERIMENT_ID` manually, since it currently can't auto-detect an experiment for a model service

Follow the manual steps below to find your experiment ID and uncomment the feedback `TODO` block, then run `databricks bundle deploy`.

### Manual setup

If you prefer to configure manually:

**Step 1 — Find your experiment ID**

Find or create the MLflow experiment you want to link (e.g. in the MLflow Experiment Tracking UI), and note its experiment ID.

**Step 2 — Configure `databricks.yml`**

Uncomment both database `TODO` blocks (required for vote persistence) and the feedback `TODO` block, setting the experiment ID from Step 1:

```yaml
- name: experiment
  description: "MLflow experiment for collecting user feedback"
  experiment:
    experiment_id: "your-experiment-id"
    permission: CAN_EDIT
```

**Step 3 — Configure `app.yaml`**

Uncomment the `MLFLOW_EXPERIMENT_ID` environment variable:

```yaml
- name: MLFLOW_EXPERIMENT_ID
  valueFrom: experiment
```

**Step 4 — Redeploy**:

```bash
databricks bundle deploy
databricks bundle run databricks_chatbot
```

Once deployed, the "Feedback disabled" badge disappears and the thumbs up/down buttons become active on assistant messages.

### Enabling feedback for local development

Set `MLFLOW_EXPERIMENT_ID` in your `.env` file to the experiment ID from Step 1:

```bash
MLFLOW_EXPERIMENT_ID=<your-experiment-id>
```

## Testing

The project uses Playwright for end-to-end testing and supports dual-mode testing to verify behavior in both persistent and ephemeral modes.

### Test Modes

Tests run in two separate modes to ensure both database and non-database functionality work correctly:

#### With Database Mode

- Uses database environment variables (either set in .env or declared elsewhere)
- Includes full Postgres database
- Tests chat history persistence, pagination, and deletion
- Will throw a warning and stop if no database exists

#### Ephemeral Mode

- No database connection (all POSTGRES_URL and PG\* variables omitted)
- Tests chat streaming without persistence
- Ensures UI gracefully handles missing database

### Running Tests

**Run all tests (both modes sequentially)**:

```bash
npm test
```

This runs with-db tests first, then ephemeral tests. The server automatically restarts between modes with different configurations.

**Run specific mode**:

```bash
# Test with database only
npm run test:with-db

# Test ephemeral mode only
npm run test:ephemeral
```

### Continuous Integration

The GitHub Actions workflow runs both test modes in separate jobs:

- **test-with-db**: Includes Postgres service, runs migrations, executes with-db tests
- **test-ephemeral**: No Postgres, no migrations, executes ephemeral tests

Both jobs run in parallel for faster CI feedback.

## Known limitations

- No support for image or other multi-modal inputs
- The most common and officially recommended authentication methods for Databricks are supported: Databricks CLI auth for local development, and Databricks service principal auth for deployed apps. Other authentication mechanisms (PAT, Azure MSI, etc) are not currently supported.
- We create one database per app, because the app code targets a fixed `ai_chatbot` schema within the database instance. To host multiple apps out of the same instance, you can:
  - Update the database instance name in `databricks.yml`
  - Update references to `ai_chatbot` in the codebase to your new desired schema name within the existing database instance
  - Run `npm run db:generate` to regenerate database migrations
  - Deploy your app

## Troubleshooting

### "reference does not exist" errors when running databricks bundle CLI commands

If you get an error like the following (or other similar "reference does not exist" errors)
while running `databricks bundle` commands, your Databricks CLI version may be out of date.
Make sure to install the latest version of the Databricks CLI (per [Prerequisites](#prerequisites)) and try again.

```bash
$ databricks bundle deploy
Error: reference does not exist: ${workspace.current_user.domain_friendly_name}

Name: databricks-chatbot
Target: dev
Workspace:
  User: user@company.com
  Path: /Workspace/Users/user@company.com/.bundle/databricks-chatbot/dev
```

### "Resource not found" errors during databricks bundle deploy

Errors like the following one can occur when attempting to deploy the app if the state of your bundle does not match the state of resources
deployed in your workspace:

```bash
$ databricks bundle deploy
Uploading bundle files to /Workspace/Users/user@company.com/.bundle/databricks-chatbot/dev/files...
Deploying resources...
Error: terraform apply: exit status 1

Error: failed to update database_instance

  with databricks_database_instance.chatbot_lakebase,
  on bundle.tf.json line 45, in resource.databricks_database_instance.chatbot_lakebase:
  45:       }

Resource not found


Updating deployment state...
```

This can happen if resources deployed via your bundle were then manually deleted, or resources specified by your bundle
were manually created without using the `databricks bundle` CLI. To resolve this class of issue, inspect the state of the actual deployed resources
in your workspace and compare it to the bundle state using `databricks bundle summary`. If there is a mismatch,
[see docs](https://docs.databricks.com/aws/en/dev-tools/bundles/faqs#can-i-port-existing-jobs-pipelines-dashboards-and-other-databricks-objects-into-my-bundle) on how to
manually bind (if resources were manually created) or unbind (if resources were manually deleted) resources
from your current bundle state. In the above example, the `chatbot_lakebase` database instance resource
was deployed via `databricks bundle deploy`, and then manually deleted. This broke subsequent deployments of the bundle
(because bundle state indicated the resource should exist, but it did not in the workspace). Running `databricks bundle unbind chatbot_lakebase` updated bundle state to reflect the deletion of the instance,
unblocking subsequent deployment of the bundle via `databricks bundle deploy`.
