"""Tests for exact CSRF origin trust and token enforcement."""

from django.core.exceptions import ImproperlyConfigured
from django.test import Client, RequestFactory, SimpleTestCase, TestCase

from todos.models import Todo

from .test_security_settings import load_settings


APP_ORIGIN = "https://todo-app.databricksapps.com"
WORKSPACE_ORIGIN = "https://workspace.cloud.databricks.com"


class CsrfSettingsTests(SimpleTestCase):
    def test_trusts_only_the_app_url_by_default(self):
        settings = load_settings(
            DEBUG="true",
            DATABRICKS_APP_URL=APP_ORIGIN,
            DATABRICKS_HOST=WORKSPACE_ORIGIN,
        )
        self.assertEqual(settings["CSRF_TRUSTED_ORIGINS"], [APP_ORIGIN])

    def test_no_app_url_does_not_add_default_origins(self):
        settings = load_settings(DEBUG="true", DATABRICKS_HOST=WORKSPACE_ORIGIN)
        self.assertEqual(settings["CSRF_TRUSTED_ORIGINS"], [])

    def test_explicit_origins_are_trimmed_and_deduplicated(self):
        settings = load_settings(
            DEBUG="true",
            DATABRICKS_APP_URL=f" {APP_ORIGIN}/ ",
            DJANGO_CSRF_TRUSTED_ORIGINS=(
                f"{APP_ORIGIN}, https://custom.example.com/, , "
                "https://custom.example.com"
            ),
        )
        self.assertEqual(
            settings["CSRF_TRUSTED_ORIGINS"],
            [APP_ORIGIN, "https://custom.example.com"],
        )

    def test_wildcards_are_not_allowed_even_when_explicitly_configured(self):
        for variable in ("DATABRICKS_APP_URL", "DJANGO_CSRF_TRUSTED_ORIGINS"):
            with self.subTest(variable=variable):
                with self.assertRaisesMessage(ImproperlyConfigured, "wildcards"):
                    load_settings(
                        DEBUG="true", **{variable: "https://*.databricksapps.com"}
                    )

    def test_proxy_ssl_header_is_enabled_only_with_an_app_url(self):
        for app_url in ("", " ", APP_ORIGIN):
            with self.subTest(app_url=app_url):
                settings = load_settings(DEBUG="true", DATABRICKS_APP_URL=app_url)
                expected = (
                    ("HTTP_X_FORWARDED_PROTO", "https") if app_url.strip() else None
                )
                self.assertEqual(settings["SECURE_PROXY_SSL_HEADER"], expected)


class ProxySchemeTests(SimpleTestCase):
    def test_forwarded_https_is_recognized_in_an_app(self):
        settings = load_settings(DEBUG="true", DATABRICKS_APP_URL=APP_ORIGIN)
        with self.settings(SECURE_PROXY_SSL_HEADER=settings["SECURE_PROXY_SSL_HEADER"]):
            request = RequestFactory().get("/", HTTP_X_FORWARDED_PROTO="https")
            self.assertTrue(request.is_secure())

    def test_missing_or_http_protocol_is_not_classified_as_https(self):
        settings = load_settings(DEBUG="true", DATABRICKS_APP_URL=APP_ORIGIN)
        with self.settings(SECURE_PROXY_SSL_HEADER=settings["SECURE_PROXY_SSL_HEADER"]):
            for headers in ({}, {"HTTP_X_FORWARDED_PROTO": "http"}):
                with self.subTest(headers=headers):
                    request = RequestFactory().get("/", **headers)
                    self.assertFalse(request.is_secure())

    def test_forwarded_https_is_not_trusted_outside_an_app(self):
        settings = load_settings(DEBUG="true")
        with self.settings(SECURE_PROXY_SSL_HEADER=settings["SECURE_PROXY_SSL_HEADER"]):
            request = RequestFactory().get("/", HTTP_X_FORWARDED_PROTO="https")
            self.assertFalse(request.is_secure())


class CsrfRequestTests(TestCase):
    def setUp(self):
        settings = load_settings(
            DEBUG="true",
            DATABRICKS_APP_URL=APP_ORIGIN,
            DATABRICKS_HOST=WORKSPACE_ORIGIN,
        )
        override = self.settings(
            DEBUG=False,
            CSRF_TRUSTED_ORIGINS=settings["CSRF_TRUSTED_ORIGINS"],
            SECURE_PROXY_SSL_HEADER=settings["SECURE_PROXY_SSL_HEADER"],
        )
        override.enable()
        self.addCleanup(override.disable)
        self.client = Client(enforce_csrf_checks=True)
        response = self.client.get("/", HTTP_HOST="todo-app.databricksapps.com")
        self.assertEqual(response.status_code, 200)
        self.csrf_token = self.client.cookies["csrftoken"].value

    def post_todo(self, origin, forwarded_proto="https"):
        return self.client.post(
            "/add/",
            {"task": "A task", "csrfmiddlewaretoken": self.csrf_token},
            HTTP_HOST="todo-app.databricksapps.com",
            HTTP_ORIGIN=origin,
            HTTP_X_FORWARDED_PROTO=forwarded_proto,
        )

    def test_same_app_origin_is_accepted_with_proxy_https_detection(self):
        response = self.post_todo(APP_ORIGIN)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.wsgi_request.is_secure())
        self.assertEqual(Todo.objects.count(), 1)

    def test_same_app_origin_is_accepted_without_proxy_https_detection(self):
        response = self.post_todo(APP_ORIGIN, forwarded_proto="http")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(response.wsgi_request.is_secure())
        self.assertEqual(Todo.objects.count(), 1)

    def test_other_databricks_apps_are_rejected_with_a_valid_token(self):
        for origin in (
            "https://other-app.databricksapps.com",
            "https://other-app.cloud.databricksapps.com",
        ):
            with self.subTest(origin=origin):
                response = self.post_todo(origin)
                self.assertEqual(response.status_code, 403)
        self.assertEqual(Todo.objects.count(), 0)

    def test_workspace_origin_is_rejected(self):
        response = self.post_todo(WORKSPACE_ORIGIN)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Todo.objects.count(), 0)

    def test_null_origin_is_rejected(self):
        response = self.post_todo("null")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Todo.objects.count(), 0)

    def test_same_app_origin_still_requires_a_csrf_token(self):
        response = self.client.post(
            "/add/",
            {"task": "A task"},
            HTTP_HOST="todo-app.databricksapps.com",
            HTTP_ORIGIN=APP_ORIGIN,
            HTTP_X_FORWARDED_PROTO="https",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Todo.objects.count(), 0)

    def test_https_without_origin_accepts_the_app_referer(self):
        response = self.client.post(
            "/add/",
            {"task": "A task", "csrfmiddlewaretoken": self.csrf_token},
            HTTP_HOST="todo-app.databricksapps.com",
            HTTP_X_FORWARDED_PROTO="https",
            HTTP_REFERER=f"{APP_ORIGIN}/",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Todo.objects.count(), 1)

    def test_https_without_origin_rejects_an_untrusted_referer(self):
        for origin in ("https://other-app.databricksapps.com", WORKSPACE_ORIGIN):
            with self.subTest(origin=origin):
                response = self.client.post(
                    "/add/",
                    {"task": "A task", "csrfmiddlewaretoken": self.csrf_token},
                    HTTP_HOST="todo-app.databricksapps.com",
                    HTTP_X_FORWARDED_PROTO="https",
                    HTTP_REFERER=f"{origin}/",
                )
                self.assertEqual(response.status_code, 403)
        self.assertEqual(Todo.objects.count(), 0)

    def test_https_without_origin_or_referer_is_rejected(self):
        response = self.client.post(
            "/add/",
            {"task": "A task", "csrfmiddlewaretoken": self.csrf_token},
            HTTP_HOST="todo-app.databricksapps.com",
            HTTP_X_FORWARDED_PROTO="https",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Todo.objects.count(), 0)

    def test_local_http_same_origin_needs_no_trusted_origins(self):
        with self.settings(DEBUG=True, CSRF_TRUSTED_ORIGINS=[]):
            response = self.client.post(
                "/add/",
                {"task": "A local task", "csrfmiddlewaretoken": self.csrf_token},
                HTTP_ORIGIN="http://testserver",
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Todo.objects.count(), 1)
