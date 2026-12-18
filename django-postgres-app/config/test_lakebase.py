from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from databricks.sdk.service.postgres import DatabaseCredential
from django.test import SimpleTestCase
from google.protobuf.timestamp_pb2 import Timestamp

from lakebase import base


class TokenCacheTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(
            mock.patch.multiple(base, _cached_token=None, _token_expires_at=0.0)
        )
        self.client = self.enterContext(
            mock.patch.object(base, "_get_workspace_client")
        ).return_value
        self.generate_credential = self.client.postgres.generate_database_credential
        self.clock = self.enterContext(mock.patch.object(base, "time")).time
        self.clock.return_value = 1000.0

    def test_missing_expiry_returns_each_new_token_without_caching(self):
        self.generate_credential.side_effect = [
            DatabaseCredential(token="test-uncached-first"),
            DatabaseCredential(token="test-uncached-second"),
        ]

        for expected in ("test-uncached-first", "test-uncached-second"):
            self.assertEqual(base._get_token("test-endpoint"), expected)
            self.assertIsNone(base._cached_token)
            self.assertEqual(base._token_expires_at, 0.0)

        self.assertEqual(
            self.generate_credential.call_args_list,
            [mock.call(endpoint="test-endpoint"), mock.call(endpoint="test-endpoint")],
        )

    def test_known_expiry_is_cached_and_reused(self):
        self.generate_credential.return_value = DatabaseCredential(
            token="test-cached-token", expire_time=Timestamp(seconds=1600)
        )

        self.assertEqual(base._get_token("test-endpoint"), "test-cached-token")
        self.assertEqual(base._get_token("test-endpoint"), "test-cached-token")
        self.assertEqual(base._cached_token, "test-cached-token")
        self.assertEqual(base._token_expires_at, 1600.0)
        self.generate_credential.assert_called_once_with(endpoint="test-endpoint")

    def test_known_expiry_refreshes_at_the_safety_margin(self):
        self.generate_credential.side_effect = [
            DatabaseCredential(token="test-first", expire_time=Timestamp(seconds=1100)),
            DatabaseCredential(token="test-refreshed", expire_time=Timestamp(seconds=1700)),
        ]

        self.assertEqual(base._get_token("test-endpoint"), "test-first")
        self.clock.return_value = 1069.0
        self.assertEqual(base._get_token("test-endpoint"), "test-first")
        self.generate_credential.assert_called_once_with(endpoint="test-endpoint")

        self.clock.return_value = 1070.0
        self.assertEqual(base._get_token("test-endpoint"), "test-refreshed")
        self.assertEqual(self.generate_credential.call_count, 2)
        self.assertEqual(base._token_expires_at, 1700.0)

    def test_missing_expiry_does_not_reuse_stale_cache_and_caching_can_resume(self):
        base._cached_token = "test-stale"  # nosemgrep: hardcoded-secret-assignment -- fake token for a cache test
        base._token_expires_at = 900.0
        self.generate_credential.side_effect = [
            DatabaseCredential(token="test-uncached"),
            DatabaseCredential(token="test-cacheable", expire_time=Timestamp(seconds=1600)),
        ]

        self.assertEqual(base._get_token("test-endpoint"), "test-uncached")
        self.assertNotEqual(base._cached_token, "test-uncached")
        self.assertEqual(base._token_expires_at, 900.0)

        self.assertEqual(base._get_token("test-endpoint"), "test-cacheable")
        self.assertEqual(base._get_token("test-endpoint"), "test-cacheable")
        self.assertEqual(self.generate_credential.call_count, 2)
        self.assertEqual(base._cached_token, "test-cacheable")
        self.assertEqual(base._token_expires_at, 1600.0)

    def test_concurrent_requests_share_a_token_with_known_expiry(self):
        self.generate_credential.return_value = DatabaseCredential(
            token="test-shared", expire_time=Timestamp(seconds=1600)
        )

        with ThreadPoolExecutor(max_workers=4) as executor:
            tokens = list(executor.map(base._get_token, ["test-endpoint"] * 4))

        self.assertEqual(tokens, ["test-shared"] * 4)
        self.generate_credential.assert_called_once_with(endpoint="test-endpoint")

    def test_concurrent_requests_do_not_share_tokens_with_unknown_expiry(self):
        expected = {f"test-uncached-{number}" for number in range(4)}
        self.generate_credential.side_effect = [
            DatabaseCredential(token=token) for token in sorted(expected)
        ]

        with ThreadPoolExecutor(max_workers=4) as executor:
            tokens = list(executor.map(base._get_token, ["test-endpoint"] * 4))

        self.assertEqual(set(tokens), expected)
        self.assertEqual(self.generate_credential.call_count, 4)
        self.assertIsNone(base._cached_token)
        self.assertEqual(base._token_expires_at, 0.0)
