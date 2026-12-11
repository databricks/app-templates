"""Tests for bounded schema names and consistent quoting across schema consumers."""

import hashlib
import os
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase

from utils import get_schema_name, get_search_path_option


def env(**values):
    return mock.patch.dict(os.environ, values)


class SchemaNameTests(SimpleTestCase):
    def test_short_names_preserve_the_existing_convention(self):
        for app_name, user in (
            ("MyApp", "First.Last@example.com"),
            ("django-postgres-app", "1a2b3c4d-0000-4e5f-8a9b-abcdefabcdef"),
            ("app", "\u00e9" * 26),
            ("app", 'name with "quotes" and spaces'),
        ):
            with self.subTest(app_name=app_name, user=user):
                with env(PGAPPNAME=app_name, PGUSER=user):
                    self.assertEqual(
                        get_schema_name(), f"{app_name}_schema_{user.replace('-', '')}"
                    )

    def test_default_name_is_unchanged(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(get_schema_name(), "my_app_schema_")

    def test_exactly_63_bytes_are_unchanged(self):
        user = "a" * (63 - len("app_schema_"))
        with env(PGAPPNAME="app", PGUSER=user):
            self.assertEqual(get_schema_name(), f"app_schema_{user}")

    def test_long_names_fit_within_63_utf8_bytes(self):
        for user in (
            "a" * 53,
            "a" * 100_000,
            "\u00e9" * 27,
            "\u4e2d" * 30,
            "\U0001f642" * 30,
        ):
            with self.subTest(user_prefix=user[:10], length=len(user)):
                with env(PGAPPNAME="app", PGUSER=user):
                    name = get_schema_name()
                encoded_name = name.encode("utf-8")
                self.assertLessEqual(len(encoded_name), 63)
                self.assertEqual(encoded_name.decode("utf-8"), name)
                self.assertRegex(name, r"_[0-9a-f]{16}$")
                self.assertTrue(f"app_schema_{user}".startswith(name.rsplit("_", 1)[0]))

    def test_hash_is_deterministic_and_uses_the_full_name(self):
        user = "a" * 100
        original_name = f"app_schema_{user}"
        expected_suffix = hashlib.sha256(original_name.encode("utf-8")).hexdigest()[:16]
        with env(PGAPPNAME="app", PGUSER=user):
            first = get_schema_name()
            second = get_schema_name()
        self.assertEqual(first, second)
        self.assertEqual(first, f"{original_name[:46]}_{expected_suffix}")

    def test_long_users_with_the_same_truncated_prefix_are_distinct(self):
        names = []
        for ending in ("first@example.com", "second@example.com"):
            with env(PGAPPNAME="app", PGUSER=f"{'a' * 100}{ending}"):
                names.append(get_schema_name().encode("utf-8")[:63])
        self.assertNotEqual(*names)

    def test_long_app_names_with_the_same_truncated_prefix_are_distinct(self):
        names = []
        for ending in ("first", "second"):
            with env(PGAPPNAME=f"{'a' * 100}{ending}", PGUSER="user"):
                names.append(get_schema_name().encode("utf-8")[:63])
        self.assertNotEqual(*names)

    def test_long_unicode_users_with_the_same_prefix_are_distinct(self):
        names = []
        user_prefix = "\u4e2d" * 40
        for ending in ("\u7532", "\u4e59"):
            with env(PGAPPNAME="app", PGUSER=f"{user_prefix}{ending}"):
                names.append(get_schema_name().encode("utf-8")[:63])
        self.assertNotEqual(*names)


class SearchPathOptionTests(SimpleTestCase):
    def test_mixed_case_name_is_quoted(self):
        with env(PGAPPNAME="MyApp", PGUSER="First.Last@example.com"):
            option = get_search_path_option()

        # Unquoted, Postgres would lowercase the name and miss the schema.
        self.assertEqual(option, '-c search_path="MyApp_schema_First.Last@example.com"')

    def test_service_principal_uuid_has_dashes_stripped(self):
        with env(PGAPPNAME="django-postgres-app", PGUSER="1a2b3c4d-0000-4e5f-8a9b-abcdefabcdef"):
            option = get_search_path_option()

        self.assertEqual(
            option,
            '-c search_path="django-postgres-app_schema_1a2b3c4d00004e5f8a9babcdefabcdef"',
        )


class EnsureSchemaAgreementTests(SimpleTestCase):
    def test_ensure_schema_creates_the_schema_search_path_uses(self):
        for app_name, user in (
            ("MyApp", "First.Last@example.com"),
            ("app", "a" * 100),
            ("\u4e2d" * 40, "First.Last@example.com"),
        ):
            with self.subTest(app_name=app_name, user=user):
                with env(PGAPPNAME=app_name, PGUSER=user):
                    with mock.patch(
                        "todos.management.commands.ensure_schema.connection"
                    ) as connection:
                        cursor = connection.cursor.return_value.__enter__.return_value
                        call_command("ensure_schema", stdout=mock.Mock())
                    option = get_search_path_option()

                (statement,), _ = cursor.execute.call_args
                created = statement.as_string().removeprefix("CREATE SCHEMA IF NOT EXISTS ")
                self.assertEqual(option, f"-c search_path={created}")
