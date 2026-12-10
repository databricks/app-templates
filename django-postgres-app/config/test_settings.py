"""Settings for `manage.py test`: in-memory SQLite, so no Lakebase is needed."""

from unittest.mock import patch

with patch.dict("os.environ", {"SECRET_KEY": "django-insecure-test-only"}):
    from .settings import *  # noqa: F403

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}
