"""Tests for production HTTPS enforcement and debug-mode HTTP access."""

from unittest.mock import Mock

from django.http import HttpResponse
from django.middleware.security import SecurityMiddleware
from django.test import RequestFactory, SimpleTestCase

from .test_security_settings import load_settings


APP_HOST = "todo-app.databricksapps.com"


class HttpsSettingsTests(SimpleTestCase):
    def test_production_enables_redirects_and_one_hour_hsts(self):
        for debug in (None, "", "false", "0", "no"):
            environment = {"SECRET_KEY": "https-test-signing-key"}
            if debug is not None:
                environment["DEBUG"] = debug
            with self.subTest(debug=debug):
                settings = load_settings(**environment)
                self.assertTrue(settings["SECURE_SSL_REDIRECT"])
                self.assertEqual(settings["SECURE_HSTS_SECONDS"], 3600)
                self.assertFalse(settings["SECURE_HSTS_INCLUDE_SUBDOMAINS"])
                self.assertFalse(settings["SECURE_HSTS_PRELOAD"])

    def test_debug_disables_redirects_and_hsts(self):
        for debug in ("true", "1", "yes", "TRUE"):
            with self.subTest(debug=debug):
                settings = load_settings(DEBUG=debug)
                self.assertFalse(settings["SECURE_SSL_REDIRECT"])
                self.assertEqual(settings["SECURE_HSTS_SECONDS"], 0)
                self.assertFalse(settings["SECURE_HSTS_INCLUDE_SUBDOMAINS"])
                self.assertFalse(settings["SECURE_HSTS_PRELOAD"])


class HttpsMiddlewareTests(SimpleTestCase):
    def setUp(self):
        settings = load_settings(
            SECRET_KEY="https-test-signing-key",
            DATABRICKS_APP_URL=f"https://{APP_HOST}",
        )
        self.enterContext(
            self.settings(
                **{
                    name: value
                    for name, value in settings.items()
                    if name.startswith("SECURE_")
                }
            )
        )
        self.factory = RequestFactory()
        self.get_response = Mock(side_effect=lambda request: HttpResponse("ok"))

    def test_http_redirects_preserve_the_host_path_and_query(self):
        for headers in ({}, {"HTTP_X_FORWARDED_PROTO": "http"}):
            with self.subTest(headers=headers):
                request = self.factory.get(
                    "/admin/login/?next=/admin/", HTTP_HOST=APP_HOST, **headers
                )
                response = SecurityMiddleware(self.get_response)(request)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(
                    response["Location"],
                    f"https://{APP_HOST}/admin/login/?next=/admin/",
                )
                self.assertNotIn("Strict-Transport-Security", response)
                self.get_response.assert_not_called()

    def test_forwarded_https_does_not_redirect_and_sets_hsts(self):
        request = self.factory.get(
            "/", HTTP_HOST=APP_HOST, HTTP_X_FORWARDED_PROTO="https"
        )
        response = SecurityMiddleware(self.get_response)(request)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Location", response)
        self.assertEqual(response["Strict-Transport-Security"], "max-age=3600")
        self.get_response.assert_called_once_with(request)

    def test_direct_https_sets_hsts_without_trusting_proxy_headers(self):
        with self.settings(SECURE_PROXY_SSL_HEADER=None):
            request = self.factory.get("/", HTTP_HOST=APP_HOST, secure=True)
            response = SecurityMiddleware(self.get_response)(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Strict-Transport-Security"], "max-age=3600")
        self.get_response.assert_called_once_with(request)

    def test_untrusted_forwarded_https_cannot_bypass_the_redirect(self):
        with self.settings(SECURE_PROXY_SSL_HEADER=None):
            request = self.factory.get(
                "/", HTTP_HOST=APP_HOST, HTTP_X_FORWARDED_PROTO="https"
            )
            response = SecurityMiddleware(self.get_response)(request)

        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], f"https://{APP_HOST}/")
        self.assertNotIn("Strict-Transport-Security", response)
        self.get_response.assert_not_called()

    def test_debug_allows_http_and_does_not_set_hsts_even_on_https(self):
        settings = load_settings(DEBUG="true")
        with self.settings(
            SECURE_PROXY_SSL_HEADER=settings["SECURE_PROXY_SSL_HEADER"],
            SECURE_SSL_REDIRECT=settings["SECURE_SSL_REDIRECT"],
            SECURE_HSTS_SECONDS=settings["SECURE_HSTS_SECONDS"],
        ):
            for secure in (False, True):
                with self.subTest(secure=secure):
                    request = self.factory.get("/", secure=secure)
                    response = SecurityMiddleware(self.get_response)(request)
                    self.assertEqual(response.status_code, 200)
                    self.assertNotIn("Location", response)
                    self.assertNotIn("Strict-Transport-Security", response)
