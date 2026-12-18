"""Tests for signing-key configuration without importing cached settings."""

import os
import runpy
from pathlib import Path
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase


def load_settings(**environment):
    with mock.patch.dict(os.environ, environment, clear=True):
        return runpy.run_path(str(Path(__file__).with_name("settings.py")))


class SecretKeySettingsTests(SimpleTestCase):
    def test_missing_key_fails_when_debug_is_disabled(self):
        for debug in (None, "", "false", "0", "no"):
            environment = {} if debug is None else {"DEBUG": debug}
            with self.subTest(debug=debug):
                with self.assertRaisesMessage(ImproperlyConfigured, "SECRET_KEY"):
                    load_settings(**environment)

    def test_blank_key_fails_when_debug_is_disabled(self):
        for secret_key in ("", " ", "\t\n"):
            with self.subTest(secret_key=secret_key):
                with self.assertRaisesMessage(ImproperlyConfigured, "SECRET_KEY"):
                    load_settings(DEBUG="false", SECRET_KEY=secret_key)

    def test_missing_key_has_a_development_fallback_only_with_debug(self):
        for debug in ("true", "1", "yes", "TRUE"):
            with self.subTest(debug=debug):
                settings = load_settings(DEBUG=debug)
                self.assertTrue(settings["SECRET_KEY"].startswith("django-insecure-"))

    def test_blank_key_uses_the_development_fallback_with_debug(self):
        settings = load_settings(DEBUG="true", SECRET_KEY="")
        self.assertTrue(settings["SECRET_KEY"].startswith("django-insecure-"))

    def test_explicit_key_is_preserved(self):
        for debug in ("false", "true"):
            with self.subTest(debug=debug):
                explicit_key = "explicit-signing-key-for-this-test"
                settings = load_settings(DEBUG=debug, SECRET_KEY=explicit_key)
                self.assertEqual(settings["SECRET_KEY"], explicit_key)
