"""
Django settings for the Databricks Apps + Lakebase.

The only Databricks-specific configuration here is the database ENGINE
("lakebase") which handles OAuth token injection transparently.
Everything else is standard Django.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from utils import get_search_path_option

BASE_DIR = Path(__file__).resolve().parent.parent

# Security
DEBUG = os.environ.get("DEBUG", "").lower() in ("true", "1", "yes")
SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY.strip():
    if not DEBUG:
        raise ImproperlyConfigured(
            "Set the SECRET_KEY environment variable when DEBUG is disabled."
        )
    SECRET_KEY = "django-insecure-local-development-only"  # nosemgrep: hardcoded-secret-assignment -- DEBUG-only fallback; production fails closed above

# This template accepts all hosts at the Django layer when running behind the
# Databricks Apps reverse proxy. For deployments outside Databricks Apps,
# replace "*" with your allowed hostnames to enable Django's Host header
# validation.
ALLOWED_HOSTS = ["*"]


def _csrf_trusted_origins():
    """Trust the app's public URL and explicitly configured additional origins."""
    configured = [os.environ.get("DATABRICKS_APP_URL", "")]
    configured.extend(os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(","))
    origins = []
    for value in configured:
        origin = value.strip().rstrip("/")
        if "*" in origin:
            raise ImproperlyConfigured(
                "CSRF trusted origins must be exact URLs without wildcards."
            )
        if origin and origin not in origins:
            origins.append(origin)
    return origins


CSRF_TRUSTED_ORIGINS = _csrf_trusted_origins()

SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if os.environ.get("DATABRICKS_APP_URL", "").strip()
    else None
)

SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 3600 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG

# Application definition
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "todos",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.security.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "config.auth.DatabricksAppsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

AUTHENTICATION_BACKENDS = [
    "config.auth.DatabricksAppsBackend",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# Database
# https://docs.djangoproject.com/en/5.2/ref/settings/#databases
#
# The "lakebase" engine extends Django's PostgreSQL backend to inject
# OAuth tokens via the Databricks SDK. No password is needed in settings.


DATABASES = {
    "default": {
        "ENGINE": "lakebase",
        "NAME": os.environ.get("PGDATABASE", ""),
        "USER": os.environ.get("PGUSER", ""),
        "HOST": os.environ.get("PGHOST", ""),
        "PORT": os.environ.get("PGPORT", ""),
        "OPTIONS": {
            "sslmode": os.environ.get("PGSSLMODE", "require"),
            # Identifies the app's connections in pg_stat_activity.
            "application_name": os.environ.get("PGAPPNAME", ""),
            # search_path must be quoted; see utils.get_search_path_option().
            "options": get_search_path_option(),
        },
    }
}

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Static files
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
