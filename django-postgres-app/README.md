# Django on Databricks Apps

This template deploys a Django application on [Databricks Apps](https://www.databricks.com/product/databricks-apps) with [Lakebase Autoscaling](https://docs.databricks.com/aws/en/oltp/projects/) as the PostgreSQL backend. It stays close to standard Django, adding code only where necessary to interface with Lakebase.

## Project structure

```
databricks.yml            # Databricks Asset Bundle: Lakebase project, branch, and app
app.yaml                  # Databricks Apps runtime configuration
entrypoint.sh             # Startup script: collectstatic, ensure_schema, migrate, gunicorn
config/settings.py        # Django settings (database, security, static files)
config/auth.py            # Databricks Apps user authentication (X-Forwarded-Email)
config/security.py        # Content-Security-Policy middleware
config/test_auth.py       # Tests for the authentication logic
config/test_csp.py        # Tests for the Content-Security-Policy header
config/test_csrf.py       # Tests for exact CSRF origins and token enforcement
config/test_entrypoint.py # Tests for the startup script and Gunicorn settings
config/test_https.py      # Tests for HTTPS redirects, HSTS, and debug-mode HTTP
config/test_lakebase.py   # Tests for OAuth token caching in the database backend
config/test_schema.py     # Tests for bounded schema names and consistent search_path quoting
config/test_security_settings.py  # Tests for production and development signing keys
config/test_settings.py   # Test settings: in-memory SQLite instead of Lakebase
lakebase/base.py          # Custom DB backend: injects OAuth tokens via Databricks SDK
todos/                    # Sample Django app (CRUD todo list)
```

## Note on SECRET_KEY

`DEBUG` defaults to `false`, and then the app refuses to start without `SECRET_KEY`. An insecure fallback exists only with `DEBUG=true` for local development. On deploy, `app.yaml` reads the key from the secret resource `django-secret-key` (see step 2 below). Keep it stable across deployments so sessions stay valid.

## Admin access and superusers

Set `DJANGO_SUPERUSERS` in `app.yaml` before the app's first visitor arrives:

```yaml
  - name: DJANGO_SUPERUSERS
    value: "admin@example.com,other.admin@example.com"
```

Listed emails (case-insensitive) get staff and superuser access to `/admin/` when their Django user is created. If the variable is unset, the first user to visit becomes a superuser. This check isn't atomic, so don't rely on it for deployed apps. Permissions are assigned only when a user is created; manage existing users in the admin.

## Security settings

- **CSRF:** only the app's own URL (`DATABRICKS_APP_URL`) is trusted. Add exact origins with `DJANGO_CSRF_TRUSTED_ORIGINS` (comma-separated, no wildcards).
- **HTTPS:** on Databricks Apps, Django trusts the proxy's `X-Forwarded-Proto` header (`SECURE_PROXY_SSL_HEADER`). With `DEBUG=false`, HTTP is redirected to HTTPS and responses carry `Strict-Transport-Security: max-age=3600`. Outside Databricks Apps, configure `SECURE_PROXY_SSL_HEADER` for your proxy, or the redirect can loop; see [Django's guidance](https://docs.djangoproject.com/en/5.2/ref/settings/#secure-proxy-ssl-header).
- **Content Security Policy:** `config/security.py` restricts scripts and resources to the app's origin and blocks framing. Inline styles are allowed because the todo page and Django admin use them. Update the policy if you add external resources.

## Database schema names

The app uses the schema `{PGAPPNAME}_schema_{PGUSER}` (hyphens removed). Names longer than Postgres' 63-byte limit get a short hash suffix so they stay unique.

## Deploy to Databricks

> **This bundle creates its own Lakebase database.** Unlike the other `*-postgres-app` templates, which bind an existing database, `databricks bundle deploy` creates a new Lakebase Autoscaling project (`django`) with a `development` branch; step 4 below adds the `django_app` database to it. Keep in mind:
>
> - The project ID `django` must be unique in the workspace. Change `project_id` in `databricks.yml` if it is already taken.
> - `databricks bundle destroy` deletes the project, including all of its data.
> - To use an existing database instead, remove the `postgres_projects` and `postgres_branches` resources from `databricks.yml` and point the app's `postgres` resource (`branch`, `database`) at your existing resource paths. Alternatively, create the app from the Databricks UI, where `manifest.yaml` lets you select an existing database, as with the other templates.

### 1. Authenticate

```console
databricks auth login -p <PROFILE>
```

### 2. Create the signing-key secret

Create a dedicated secret scope and generate a random signing key directly into it:

```console
databricks secrets create-scope django-postgres-app --profile <PROFILE>
python -c 'import secrets; print(secrets.token_urlsafe(64))' \
  | databricks secrets put-secret django-postgres-app django-secret-key --profile <PROFILE>
```

Do this once per app, not on every deployment. If you already have a signing-key secret, reuse it instead. Secret permissions apply to the entire scope, so use a dedicated scope containing only this app's secrets. The bundle grants the app's service principal `READ` access.

The bundle reads the key from scope `django-postgres-app`, secret `django-secret-key`. To use another scope or secret name, set `BUNDLE_VAR_secret_scope` or `BUNDLE_VAR_secret_key`. These variables contain identifiers, never the secret value. The bundle does not create or overwrite the secret itself.

### 3. Deploy the bundle

```console
databricks bundle deploy -p <PROFILE> -t dev
```

This will fail on the first run because the Lakebase database does not exist yet.

### 4. Create the Lakebase database

The bundle resource type `postgres_databases` is in Public Beta. This template conservatively keeps database creation as a manual API step rather than adopting the beta resource.

1. Look up the role for your branch:

```console
databricks api get /api/2.0/postgres/projects/django/branches/development/roles -p <PROFILE>
```

2. Note the role `name` field, which should look something like `projects/django/branches/development/roles/rol-xxxx-xxxxxxxx`. Then, create the database:

```console
databricks api post \
  '/api/2.0/postgres/projects/django/branches/development/databases?database_id=django-app' \
  -p <PROFILE> \
  --json '{"spec": {"postgres_database": "django_app", "role": "<ROLE NAME>"}}'
```

### 5. Deploy again

```console
databricks bundle deploy -p <PROFILE> -t dev
```

### 6. Start the app

```console
databricks bundle run django_app -p <PROFILE> -t dev
```

## Deploy as a git-backed app

Instead of syncing files to a workspace folder, you can deploy directly from a Git repository. The app reads code from a Git reference (branch, tag, or commit) each time you deploy. See the [Databricks docs](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/deploy) for full details.

### 1. Create the app, configure the Git repository, and attach the resources

The app needs a Lakebase database resource named `postgres` and a secret resource named `django-secret-key`: `app.yaml` reads `PGENDPOINT` and `SECRET_KEY` from them. A Git-backed app does not get the resources declared in `databricks.yml`, so attach both resources yourself. First create the signing-key secret as described in step 2 of *Deploy to Databricks*.

In the Databricks UI:

1. Go to **Compute → Apps** and click **Create app**.
2. In the **Configure Git repository** step, enter your repository URL (e.g. `https://github.com/org/repo`) and select the Git provider.
3. Add a **Database** resource with the resource key `postgres` and the permission **Can connect and create**, pointing at your Lakebase branch and database.
4. Add a **Secret** resource with the resource key `django-secret-key`, select your signing-key scope and secret, and grant **Can read** access.
5. For private repositories, click **Configure Git credential** on the app details page to give the app's service principal access. Public repositories do not require a credential.
6. Click **Create app**.

Or with the CLI:

```console
databricks apps create my-app-name \
  --git-url https://github.com/org/repo \
  --git-provider github \
  --profile <PROFILE>

databricks apps create-update my-app-name --profile <PROFILE> --json '{
  "update_mask": "resources",
  "app": {"resources": [{"name": "postgres", "postgres": {
    "branch": "projects/<PROJECT_ID>/branches/<BRANCH_ID>",
    "database": "projects/<PROJECT_ID>/branches/<BRANCH_ID>/databases/<DATABASE_ID>",
    "permission": "CAN_CONNECT_AND_CREATE"}},
    {"name": "django-secret-key", "secret": {
      "scope": "django-postgres-app",
      "key": "django-secret-key",
      "permission": "READ"}}]}
}'
```

`update_mask: resources` replaces the app's whole resource list, so include any other resources the app already has.

When creating an app from this template in the Databricks UI, `manifest.yaml` prompts for both the database and signing-key secret resources. Use the same resource keys as above.

### 2. Deploy from Git

In the Databricks UI:

1. On the app details page, click **Deploy** and select **From Git**.
2. Enter the **Git reference** (`main`, a tag like `v1.0.0`, or a commit SHA).
3. Select the **Reference type** (branch, tag, or commit).
4. (Optional) Set **Source code path** if the app lives in a subdirectory of the repo (e.g. `django-postgres-app/`).
5. Click **Deploy**.

Or with the CLI:

```console
databricks apps deploy my-app-name \
  --git-branch main \
  --git-source-code-path django-postgres-app/ \
  --profile <PROFILE>
```

Use `--git-tag` or `--git-commit` instead of `--git-branch` to deploy a tag or a specific commit. `--git-source-code-path` is the app's directory within the repository; omit it if the app is at the repository root.

### 3. Redeploy after changes

Push your changes to the Git repository, then click **Deploy** again (or re-run the CLI deploy command). Databricks pulls the latest commit from the configured reference.

> **Note:** Git-backed deployment only changes how the app source code is delivered. The Lakebase project, branch, and database must already exist (for example, created by the bundle steps above), and step 1 attaches them to the app.

## Run locally

The template targets Python 3.11, the Python version of the Databricks Apps runtime.

1. Create a virtual environment and install the dependencies:

```console
cd django-postgres-app
uv venv --python 3.11
source .venv/bin/activate
uv pip install -r requirements.txt
```

2. Look up the `host` and endpoint `name`:

```console
databricks api get /api/2.0/postgres/projects/django/branches/development/endpoints -p <PROFILE>
```

3. Start the app with `run-local`, passing connection details as environment variables.

```console
PATH=".venv/bin:$PATH" databricks apps run-local -p <PROFILE> \
  --env PGENDPOINT=<ENDPOINT NAME> \
  --env PGHOST=<HOST> \
  --env PGPORT=5432 \
  --env PGUSER=<YOUR USER> \
  --env PGDATABASE=django_app \
  --env PGSSLMODE=require \
  --env DEBUG=true \
  --env DJANGO_DEV_EMAIL=<YOUR EMAIL>
```

`DJANGO_DEV_EMAIL` supplies the local user's identity since the `X-Forwarded-Email` header is not present outside Databricks Apps. The authentication middleware falls back to this variable only when `DEBUG` is enabled and the header is missing; in a deployed app (`DEBUG` off) it is ignored. The superuser rules above still apply: if you set `DJANGO_SUPERUSERS`, include the development email when that user should have admin access. Existing users' permissions are not changed by these variables.

## Gunicorn concurrency

`entrypoint.sh` starts Gunicorn with two `gthread` worker processes and four request threads per worker by default. To tune concurrency, add `WEB_CONCURRENCY` (worker processes) and/or `GUNICORN_THREADS` (threads per worker) to the existing `env` list in `app.yaml`, using positive integer values. Treat the defaults as a starting point and size them for the app's memory and database connection limits; each request thread can open its own database connection.

Static collection, schema creation, and migrations still run once per entrypoint invocation, before Gunicorn starts its workers. Increasing the worker count does not run these startup commands in each worker.

## Run tests

With the virtual environment from *Run locally* activated:

```console
python manage.py test
```

Tests run against an in-memory SQLite database with a test-only signing key (`config/test_settings.py`), so they need no Lakebase connection, secret resource, or environment variables. HTTPS redirects are disabled for ordinary test-client requests; the dedicated HTTPS tests load production settings and exercise Django's security middleware explicitly.
