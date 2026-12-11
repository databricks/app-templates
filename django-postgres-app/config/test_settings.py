"""Settings for `manage.py test`: in-memory SQLite and HTTP test-client access."""

from unittest.mock import patch

with patch.dict("os.environ", {"SECRET_KEY": "django-insecure-test-only"}):
    from .settings import *  # noqa: F403

SECURE_SSL_REDIRECT = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}
