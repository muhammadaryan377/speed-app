import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import db as storage
import shop


class ShopifyCredentialTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.object(storage, "DATA", Path(folder.name))
        env.start()
        self.addCleanup(env.stop)
        secret = patch.object(shop, "SECRET", "test-shopify-secret")
        secret.start()
        self.addCleanup(secret.stop)
        storage.setup()

    def test_expiring_install_and_refresh(self):
        merchant = "fieldwork-test.myshopify.com"
        responses = [
            {"access_token": "short-lived", "refresh_token": "refresh-1", "expires_in": 3600},
            {"data": {"shop": {"primaryDomain": {"host": "fieldwork.example"}}}},
            {"access_token": "rotated", "refresh_token": "refresh-2", "expires_in": 3600},
        ]
        with patch.object(shop, "post", side_effect=responses) as post:
            shop.install(merchant, "test-code")
            self.assertEqual(post.call_args_list[0].args[1]["expiring"], 1)
            self.assertEqual(shop.access_token(merchant), "short-lived")
            with storage.db() as c:
                row = c.execute("SELECT token FROM stores WHERE shop=?", (merchant,)).fetchone()
                self.assertNotIn("short-lived", row["token"])
                expired = shop.packed(
                    {"access_token": "short-lived", "refresh_token": "refresh-1", "expires_in": 0}
                )
                c.execute("UPDATE stores SET token=? WHERE shop=?", (expired, merchant))
            self.assertEqual(shop.access_token(merchant), "rotated")
            self.assertEqual(post.call_args_list[-1].args[1]["refresh_token"], "refresh-1")
            self.assertEqual(shop.access_token(merchant), "rotated")

    def test_shopify_image_source_and_errors(self):
        with patch.object(
            shop,
            "graphql",
            return_value={
                "node": {
                    "fileStatus": "READY",
                    "image": {"url": "https://example.com/resized.jpg"},
                    "originalSource": None,
                }
            },
        ):
            with self.assertRaisesRegex(ValueError, "Original source"):
                shop.live_image("a.myshopify.com", "file-1")
        with patch.object(
            shop,
            "graphql",
            return_value={"fileUpdate": {"userErrors": [{"message": "File locked"}]}},
        ):
            with self.assertRaisesRegex(ValueError, "File locked"):
                shop.replace_file("a.myshopify.com", "file-1", b"test", "image/jpeg")

    def test_domain_validation(self):
        for domain in (
            "example.com",
            "store.myshopify.com.evil.test",
            "localhost",
            "https://store.myshopify.com",
        ):
            with self.assertRaises(ValueError):
                shop.shop_domain(domain)

    def test_throttled_reads_retry_and_writes_surface_error(self):
        busy = {"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]}
        with (
            patch.object(shop, "access_token", return_value="test"),
            patch.object(shop.time, "sleep"),
            patch.object(shop, "post", side_effect=[busy, {"data": {"shop": {}}}, busy]) as calls,
        ):
            self.assertEqual(shop.graphql("a.myshopify.com", "{shop{name}}"), {"shop": {}})
            with self.assertRaisesRegex(ValueError, "Throttled"):
                shop.graphql("a.myshopify.com", "mutation Test {test}")
            self.assertEqual(calls.call_count, 3)
