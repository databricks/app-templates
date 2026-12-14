# Django on Databricks Apps

This template deploys a Django application on [Databricks Apps](https://www.databricks.com/product/databricks-apps) with [Lakebase Autoscaling](https://docs.databricks.com/aws/en/oltp/projects/) as the PostgreSQL backend. It stays close to standard Django, adding code only where necessary to interface with Lakebase.

## Project structure

```
databricks.yml            # Databricks Asset Bundle: Lakebase project, branch, and app
app.yaml                  # Databricks Apps runtime configuration
entrypoint.sh             # Startup script: collectstatic, ensure_schema, migrate, gunicorn
config/settings.py        # Django settings (database, CSRF, static files)
config/auth.py            # Databricks Apps user authentication (X-Forwarded-Email)
config/test_auth.py       # Tests for the authentication logic
config/test_csrf.py       # Tests for exact CSRF origins and token enforcement
config/test_https.py      # Tests for HTTPS redirects, HSTS, and debug-mode HTTP
config/test_schema.py     # Tests for bounded schema names and consistent search_path quoting
config/test_security_settings.py  # Tests for production and development signing keys
config/test_settings.py   # Test settings: in-memory SQLite instead of Lakebase
lakebase/base.py          # Custom DB backend: injects OAuth tokens via Databricks SDK
todos/                    # Sample Django app (CRUD todo list)
```

## Note on SECRET_KEY

`DEBUG` defaults to `false`. When it is off, the app refuses to start unless `SECRET_KEY` is set to a nonblank value. An insecure fallback is available only with `DEBUG=true` for local development.

For deployment, `app.yaml` reads `SECRET_KEY` from a secret resource named `django-secret-key`. Create a unique random key for each app as described below. Never put the secret value in source code, `app.yaml`, or bundle variables, and keep it stable across restarts and deployments so existing signed sessions remain valid.

## Admin access and superusers

**Explicitly set `DJANGO_SUPERUSERS` before the app first accepts users in a deployed environment.** Use a nonempty, comma-separated list of trusted Databricks user email addresses. Add an entry like this to the existing `env` list in `app.yaml`, keeping the `SECRET_KEY` and `PGENDPOINT` entries:

```yaml
  - name: DJANGO_SUPERUSERS
    value: "admin@example.com,other.admin@example.com"
```

Email matching is case-insensitive, and surrounding whitespace is ignored. When Django creates a user on their first authenticated visit, listed users receive both staff and superuser access to `/admin/`; other users remain regular users, even if no superuser exists yet. The variable controls Django permissions, not access to the Databricks app itself.

If `DJANGO_SUPERUSERS` is unset or blank, a newly created user becomes a superuser whenever no superuser exists. This is typically the first authenticated visitor. The check is not atomic: concurrent first visits can grant superuser access to multiple users. Do not rely on this first-visitor bootstrap for deployed apps; configure the explicit list instead.

These permissions are assigned only when a Django user is first created. Changing `DJANGO_SUPERUSERS` later does not promote or demote existing users. Review and update existing users through the Django admin or a Django management shell, including any users granted superuser access by the bootstrap rule.

## CSRF origins and HTTPS security

The app trusts its own public URL from `DATABRICKS_APP_URL` for CSRF checks. It does not automatically trust the workspace host (`DATABRICKS_HOST`) or other Databricks apps. If you need additional trusted origins, set `DJANGO_CSRF_TRUSTED_ORIGINS` to a comma-separated list of exact URLs, such as `https://custom.example.com`. Wildcards are rejected. Local HTTP development works through Django's same-origin checks without extra trusted origins. A valid CSRF token is still required for form submissions.

When `DATABRICKS_APP_URL` is set, `SECURE_PROXY_SSL_HEADER` is `("HTTP_X_FORWARDED_PROTO", "https")`, so Django recognizes HTTPS requests forwarded by the Apps proxy. The proxy must set this header itself and overwrite client-supplied values. Direct local runs without `DATABRICKS_APP_URL` leave proxy-header trust disabled.

With `DEBUG=false` (the default), `SECURE_SSL_REDIRECT` redirects HTTP requests to HTTPS, and HTTPS responses include `Strict-Transport-Security: max-age=3600`. The initial HSTS policy lasts one hour and applies only to the app's hostname: `SECURE_HSTS_INCLUDE_SUBDOMAINS` and `SECURE_HSTS_PRELOAD` are both disabled. `DEBUG=true` disables HTTPS redirects and HSTS for local development.

With these production settings, `python manage.py check --deploy` no longer reports `security.W004` (HSTS disabled) or `security.W008` (HTTPS redirects disabled). It still reports `security.W005` and `security.W021` for the deliberately disabled subdomain and preload options; these warnings are not silenced. Do not enable either option just to remove the warning: first verify HTTPS support for all affected subdomains and understand the longer-lived commitment of browser preloading.

Before increasing `SECURE_HSTS_SECONDS` in `config/settings.py`, verify that the deployed app and admin pages work over HTTPS without redirect loops, and inspect the externally visible HSTS header. Browsers retain HSTS for its advertised lifetime, even if you subsequently disable it in Django; see [Django's HSTS guidance](https://docs.djangoproject.com/en/5.2/ref/middleware/#http-strict-transport-security).

If you deploy outside Databricks Apps, provide HTTPS and, when using a reverse proxy, verify its header handling and configure `SECURE_PROXY_SSL_HEADER` for that trusted proxy; see [Django's proxy SSL guidance](https://docs.djangoproject.com/en/5.2/ref/settings/#secure-proxy-ssl-header). HTTPS redirects are enabled by default in production, so incorrect HTTPS detection can cause redirect loops. Do not enable `DEBUG` to work around a production proxy configuration problem.

## Content Security Policy

`config/security.py` adds an enforced `Content-Security-Policy` header to app and admin responses. Resources and scripts are restricted to the app's own origin; inline JavaScript and `eval()` are not allowed. The policy also blocks plugins, cross-origin form submissions, and framing by other pages.

Inline CSS is allowed by `style-src 'self' 'unsafe-inline'` because the todo page and Django admin use it. This exception applies only to styles, not scripts. If you add external resources or customize the admin, update the policy deliberately rather than allowing arbitrary origins or inline scripts.

## Database schema names

This template uses `{PGAPPNAME}_schema_{PGUSER}`, with hyphens removed from `PGUSER`. Names of at most 63 UTF-8 bytes stay unchanged. Longer names use a UTF-8-safe prefix followed by `_` and a 16-character SHA-256 suffix derived from the complete name, avoiding PostgreSQL's implicit truncation.

**Upgrading an existing deployment:** if its generated name exceeded 63 bytes, the new hashed name differs from the old truncated schema name. Before restarting with this change, back up and audit the old schema, then explicitly migrate the appropriate data to the new schema. Do not blindly rename or reuse the old schema: it may have been shared by identities whose names collided. The app does not automatically fall back to it, rename it, or migrate its data. Existing deployments with names of at most 63 bytes need no schema migration.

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

Tell the bundle which scope to use in the shell where you run the bundle commands:

```console
export BUNDLE_VAR_secret_scope=django-postgres-app
```

The secret's **name** defaults to `django-secret-key`. To use another name, also set `BUNDLE_VAR_secret_key`. These variables contain identifiers, never the secret value. The bundle does not create or overwrite the secret itself.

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
