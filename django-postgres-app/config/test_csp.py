from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .security import ContentSecurityPolicyMiddleware


EXPECTED_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


class ContentSecurityPolicyMiddlewareTests(SimpleTestCase):
    def test_adds_an_enforced_policy_to_all_response_statuses(self):
        for status in (200, 302, 400, 403, 404, 500):
            with self.subTest(status=status):
                response = HttpResponse(status=status)
                get_response = Mock(return_value=response)
                request = RequestFactory().get("/")
                middleware = ContentSecurityPolicyMiddleware(get_response)

                self.assertIs(middleware(request), response)
                get_response.assert_called_once_with(request)
                self.assertEqual(response["Content-Security-Policy"], EXPECTED_POLICY)
                self.assertNotIn("Content-Security-Policy-Report-Only", response)

    def test_preserves_an_explicit_response_policy(self):
        response = HttpResponse(headers={"Content-Security-Policy": "default-src 'none'"})
        middleware = ContentSecurityPolicyMiddleware(lambda request: response)
        middleware(RequestFactory().get("/"))
        self.assertEqual(response["Content-Security-Policy"], "default-src 'none'")


@override_settings(
    STORAGES={
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
)
class ContentSecurityPolicyRequestTests(TestCase):
    def test_policy_is_present_on_pages_redirects_and_errors(self):
        for path, status in (
            ("/", 200),
            ("/admin/login/", 200),
            ("/admin/", 302),
            ("/add/", 405),
            ("/does-not-exist/", 404),
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response["Content-Security-Policy"], EXPECTED_POLICY)

    def test_policy_is_present_on_csrf_rejections(self):
        response = Client(enforce_csrf_checks=True).post("/add/", {"task": "A task"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response["Content-Security-Policy"], EXPECTED_POLICY)

    def test_admin_pages_render_with_the_policy(self):
        email = "csp-admin@example.com"
        admin_user = get_user_model().objects.create_superuser(
            username=email, email=email, password=None
        )
        for url_name, arguments in (
            ("admin:index", []),
            ("admin:auth_user_changelist", []),
            ("admin:auth_user_add", []),
            ("admin:auth_user_change", [admin_user.pk]),
            ("admin:auth_user_password_change", [admin_user.pk]),
            ("admin:auth_group_add", []),
        ):
            with self.subTest(url_name=url_name):
                response = self.client.get(
                    reverse(url_name, args=arguments), HTTP_X_FORWARDED_EMAIL=email
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Security-Policy"], EXPECTED_POLICY)
                self.assertContains(response, "admin/js/theme.js")
