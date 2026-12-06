import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sqlite3
import db as storage
import themes
import fixture
import maintenance
import decisions
import scanner


class ThemeWorkspaces(unittest.TestCase):
    def setUp(self):
        permissions = patch.dict("os.environ", {"ENABLE_THEME_WRITES": "1"})
        permissions.start()
        self.addCleanup(permissions.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for module in (storage, fixture, maintenance):
            item = patch.object(module, "DATA", Path(tmp.name))
            item.start()
            self.addCleanup(item.stop)
        storage.setup()
        for name, value in fixture.FILES.items():
            (fixture.DATA / name).write_text(value)
        self.run_id = themes.duplicate("demo", themes.LIVE, "theme-workspace-test")
        self.source = (fixture.DATA / "theme.css").read_text()

    def test_review_apply_rollback(self):
        names = themes.candidates("demo", self.run_id)
        themes.plan("demo", self.run_id, names)
        snapshot = themes.snapshot("demo", self.run_id)
        with self.assertRaises(ValueError):
            themes.execute("demo", self.run_id, "obsolete-preview")
        self.assertTrue(all(f["saved"] > 0 and f["diff"] for f in snapshot["files"]))
        for _ in range(2):
            themes.execute("demo", self.run_id, snapshot["approval"])
        self.assertEqual(themes.detail("demo", self.run_id)["state"], "applied")
        self.assertEqual((fixture.DATA / "theme.css").read_text(), self.source)
        themes.execute("demo", self.run_id, snapshot["approval"], True)
        row = themes.detail("demo", self.run_id)
        self.assertEqual(themes.files("demo", row)["assets/theme.css"], self.source)
        with self.assertRaises(ValueError):
            themes.publish("demo", self.run_id, row["name"])

    def test_conflict_and_tenant_boundaries(self):
        themes.plan("demo", self.run_id, ["assets/theme.css"])
        view = themes.snapshot("demo", self.run_id)
        with self.assertRaises(ValueError):
            themes.snapshot("other.myshopify.com", self.run_id)
        themes.put("demo", view, "assets/theme.css", "/* independent edit */")
        with self.assertRaisesRegex(ValueError, "External edit"):
            themes.execute("demo", self.run_id, view["approval"])
        self.assertEqual(themes.files("demo", view)["assets/theme.css"], "/* independent edit */")

    def test_interrupted_response_after_write(self):
        themes.plan("demo", self.run_id, ["assets/theme.css"])
        v = themes.snapshot("demo", self.run_id)
        put = themes.put

        def lost_response(*args):
            put(*args)
            raise ConnectionError("interrupted")

        with patch.object(themes, "put", side_effect=lost_response):
            with self.assertRaises(ConnectionError):
                themes.execute("demo", self.run_id, v["approval"])
        with patch.object(themes, "put", side_effect=AssertionError("duplicate write")):
            result = themes.check_changes("demo", self.run_id)
            self.assertIn("Approved version verified", result["observations"].values())
        self.assertEqual(themes.snapshot("demo", self.run_id)["state"], "applied")

    def test_status_check_preserves_external_edit_and_unresolved_requests(self):
        name = "assets/theme.css"
        themes.plan("demo", self.run_id, [name])
        v = themes.snapshot("demo", self.run_id)
        with patch.object(themes, "put", side_effect=ConnectionError):
            with self.assertRaises(ConnectionError):
                themes.execute("demo", self.run_id, v["approval"])
        with self.assertRaises(ValueError):
            themes.check_changes("different-store", self.run_id)
        status = themes.check_changes("demo", self.run_id)
        self.assertIn("Original version visible", status["observations"][name])
        self.assertEqual(status["files"][0]["state"], "sending")
        themes.put("demo", v, name, "merchant edit")
        with patch.object(themes, "put", side_effect=AssertionError("unexpected write")):
            status = themes.check_changes("demo", self.run_id)
            self.assertIn("Conflict", status["observations"][name])
            self.assertEqual(status["state"], "applying")
            self.assertEqual(themes.files("demo", v)[name], "merchant edit")

    def test_status_check_finishes_interrupted_restore(self):
        name = "assets/theme.css"
        themes.plan("demo", self.run_id, [name])
        v = themes.snapshot("demo", self.run_id)
        themes.execute("demo", self.run_id, v["approval"])
        put = themes.put

        def lost(*args):
            put(*args)
            raise ConnectionError

        with patch.object(themes, "put", side_effect=lost), self.assertRaises(ConnectionError):
            themes.execute("demo", self.run_id, v["approval"], True)
        result = themes.check_changes("demo", self.run_id)
        self.assertEqual(result["state"], "restored")
        self.assertIn("Original version verified", result["observations"][name])

    def test_coverage_deduplicates_skips_and_targeted_retry_preserves_results(self):
        base = "https://shop.example"
        with storage.db() as c:
            c.execute("INSERT INTO scans(id,shop,status) VALUES(5,'demo','partial')")
            c.execute("INSERT INTO scan_limits VALUES(5,'/products')")
            urls = [
                "/products/a",
                "/products/b",
                "/collections/all",
                "/account",
                "/logo.png",
                "https://other.example/b",
            ]
            scanner.discover(c, 5, urls * 2, base)
            self.assertEqual(c.execute("SELECT count(*) FROM scan_skips").fetchone()[0], 2)
            c.execute("UPDATE tasks SET status='failed',error='Unavailable' WHERE device='Mobile'")
            c.execute("UPDATE tasks SET status='complete',result='{}' WHERE device='Desktop'")
            task = c.execute("SELECT min(id) FROM tasks WHERE status='failed'").fetchone()[0]
        with self.assertRaises(ValueError):
            scanner.retry_failed("other", 5, task)
        scanner.retry_failed("demo", 5, task)
        with storage.db() as c:
            self.assertEqual(
                c.execute("SELECT count(*) FROM tasks WHERE status='queued'").fetchone()[0], 1
            )
            self.assertEqual(
                c.execute("SELECT count(*) FROM tasks WHERE error='Unavailable'").fetchone()[0], 1
            )
            self.assertEqual(
                c.execute("SELECT count(*) FROM tasks WHERE result='{}'").fetchone()[0], 2
            )

    def test_repeated_sample_verdicts(self):
        def compare(before, after):
            data = [
                dict(
                    theme=k,
                    path="/p",
                    device="Mobile",
                    metrics={"samples": [{"lcp": n} for n in values]},
                )
                for k, values in (("original", before), ("optimized", after))
            ]
            return themes.verdicts(data)[0]["verdict"]

        self.assertEqual(compare([900, 950, 1000], [500, 550, 600]), "Improved")
        self.assertEqual(compare([500, 550, 600], [900, 950, 1000]), "Worse")
        self.assertEqual(compare([500, 700, 900], [600, 710, 730]), "Too variable to call")
        self.assertEqual(compare([500, 505, 510], [510, 515, 520]), "No material change")
        self.assertEqual(compare([500], [490]), "Insufficient evidence")

    def test_guard_blocks_promoted_duplicate(self):
        v = themes.detail("demo", self.run_id)
        with patch.object(themes.shop, "graphql", return_value={"theme": {"role": "MAIN"}}):
            with self.assertRaisesRegex(ValueError, "unpublished"):
                themes.guard("merchant.myshopify.com", v)

    def test_cleanup_preserves_recoverable_assets(self):
        with storage.db() as c:
            for status in ("applied", "applying", "preview"):
                c.execute(
                    "INSERT INTO changes(shop,status,created) VALUES('demo',?,datetime('now','-10 days'))",
                    (status,),
                )
            c.execute("INSERT INTO uploads VALUES('expired','demo',X'00','image/png',1)")
        maintenance.prune()
        with storage.db() as c:
            self.assertEqual(
                {r[0] for r in c.execute("SELECT status FROM changes")}, {"applied", "applying"}
            )
            self.assertEqual(c.execute("SELECT count(*) FROM uploads").fetchone()[0], 0)

    def test_decision_aggregation(self):
        finding = dict(
            resource="https://store.example/a.css",
            group="CSS",
            title="Blocking stylesheet",
            level="Review",
            action="Inspect",
            page="/p",
            device="Mobile",
        )
        result = decisions.recommendations(
            [finding, {**finding, "page": "/q", "device": "Desktop"}]
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["pages"], ["/p", "/q"])

    def test_publication_requires_approval_and_verification(self):
        store = "approved.myshopify.com"
        with storage.db() as c:
            c.execute(
                "UPDATE theme_runs SET shop=?,state='validated' WHERE id=?", (store, self.run_id)
            )
        row = themes.detail(store, self.run_id)
        with self.assertRaisesRegex(ValueError, "confirm"):
            themes.publish(store, self.run_id, "incorrect")
        answers = [
            {"theme": {"role": "UNPUBLISHED"}},
            {"theme": {"role": "UNPUBLISHED"}},
            {"themePublish": {"theme": {"id": row["target"], "role": "MAIN"}, "userErrors": []}},
            {"theme": {"role": "MAIN"}},
        ]
        with (
            patch.object(
                themes,
                "themes",
                return_value=[{"id": "previous", "name": "Prior theme", "role": "MAIN"}],
            ),
            patch.object(themes.shop, "graphql", side_effect=answers) as gql,
        ):
            themes.publish(store, self.run_id, row["name"])
            self.assertEqual(sum("mutation" in call.args[1] for call in gql.call_args_list), 1)
        self.assertEqual(themes.detail(store, self.run_id)["state"], "published")

    def test_large_scope_queue_and_repeated_discovery(self):
        import scanner

        with storage.db() as c:
            c.execute("INSERT INTO scan_limits VALUES(41,'/products')")
            urls = ["https://example.com/products/" + str(i) for i in range(10000)] + [
                "https://example.com/cart"
            ]
            scanner.enqueue(c, 41, urls)
            scanner.enqueue(c, 41, urls)
            self.assertEqual(
                c.execute("SELECT count(*) FROM tasks WHERE scan=41").fetchone()[0], 20000
            )

    def test_revert_checks_live_identity_and_typed_name(self):
        store = "approved.myshopify.com"
        with storage.db() as c:
            c.execute(
                "UPDATE theme_runs SET shop=?,state='published' WHERE id=?", (store, self.run_id)
            )
            c.execute(
                "INSERT INTO theme_publications VALUES(?,?,?)",
                (self.run_id, "old", "Merchant original"),
            )
        target = themes.detail(store, self.run_id)["target"]
        with self.assertRaises(ValueError):
            themes.revert_publication(store, self.run_id, "wrong")
        catalog = [{"id": "old", "role": "UNPUBLISHED"}, {"id": target, "role": "MAIN"}]
        answers = [
            {"themePublish": {"theme": {"id": "old", "role": "MAIN"}, "userErrors": []}},
            {"theme": {"role": "MAIN"}},
        ]
        with (
            patch.object(themes, "themes", return_value=catalog),
            patch.object(themes.shop, "graphql", side_effect=answers),
        ):
            themes.revert_publication(store, self.run_id, "Merchant original")
        self.assertEqual(themes.detail(store, self.run_id)["state"], "reverted")

    def test_existing_scan_is_preserved_on_upgrade(self):
        with storage.db() as c:
            scan = c.execute("INSERT INTO scans(shop,status) VALUES('demo','complete')").lastrowid
            c.execute(
                "INSERT INTO tasks(scan,url,device,status) VALUES(?,'https://store.example/','Desktop','complete')",
                (scan,),
            )
        storage.setup()
        storage.setup()
        with storage.db() as c:
            self.assertEqual(
                c.execute("SELECT count(*) FROM tasks WHERE scan=?", (scan,)).fetchone()[0], 1
            )

    def test_concurrent_scan_requests_coalesce(self):
        from concurrent.futures import ThreadPoolExecutor
        import scanner

        pool = ThreadPoolExecutor(max_workers=8)
        try:
            identifiers = list(pool.map(scanner.new_scan, ["demo"] * 24))
        finally:
            pool.shutdown()
        self.assertEqual(len(set(identifiers)), 1)
        with storage.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM scans").fetchone()[0], 1)

    def test_large_transparent_asset_preserves_alpha_and_metadata(self):
        import io
        from PIL import Image
        import optimize

        im = Image.new("RGBA", (1300, 900), (0, 0, 0, 0))
        im.paste((63, 81, 99, 255), (300, 200, 900, 600))
        meta = im.getexif()
        meta[315] = "Fixture artist"
        im.save(fixture.path("studio-cap"), "PNG", exif=meta.tobytes())
        with storage.db() as c:
            c.execute(
                "INSERT INTO assets VALUES('demo','studio-cap','Studio cap','/fixture/media/studio-cap')"
            )
        result = optimize.preview("demo", "studio-cap", 500, 80, "webp")
        with storage.db() as c:
            blob = c.execute("SELECT new FROM changes WHERE id=?", (result["id"],)).fetchone()[0]
        out = Image.open(io.BytesIO(blob))
        self.assertEqual(out.getpixel((0, 0))[3], 0)
        self.assertEqual(out.getexif()[315], "Fixture artist")
        self.assertEqual(out.width, 500)
        with self.assertRaisesRegex(ValueError, "transparency"):
            optimize.preview("demo", "studio-cap", 500, 80, "jpeg")

    def test_storefront_socket_policy_rejects_private_addresses(self):
        import socket
        import netguard

        addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with (
            patch.object(socket, "getaddrinfo", return_value=addresses),
            patch.object(socket, "socket") as dial,
        ):
            with self.assertRaisesRegex(ValueError, "Public storefront"):
                netguard.public_socket("test.example", 443)
            dial.assert_not_called()
