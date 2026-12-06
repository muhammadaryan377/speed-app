import json
import os
import shutil
import sqlite3
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class MerchantWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        cls.base = f"http://127.0.0.1:{port}"
        cls.server = subprocess.Popen(
            [sys.executable, "app.py"],
            cwd=ROOT,
            env={
                **os.environ,
                "PORT": str(port),
                "APP_URL": "",
                "SPEED_DATA": cls.tmp.name,
                "SPEED_LIGHTHOUSE": "0",
            },
        )
        for _ in range(200):
            try:
                cls.api("state")
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("Server failed to start")

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait()
        cls.tmp.cleanup()

    @classmethod
    def api(cls, path, data=None):
        request = Request(
            cls.base + "/api/" + path,
            None if data is None else json.dumps(data).encode(),
            headers={"Origin": cls.base, "Content-Type": "application/json"},
        )
        with urlopen(request, timeout=120) as r:
            return json.load(r)

    def test_image_approval_restore_conflict(self):
        params = dict(asset="field-jacket", width=900, quality=80, format="webp")
        first = self.api("preview", params)
        stale = self.api("preview", params)
        self.assertGreater(first["oldBytes"], first["newBytes"])
        self.api("apply", {"id": first["id"]})
        with self.assertRaises(HTTPError):
            self.api("apply", {"id": stale["id"]})
        self.api("restore", {"id": first["id"]})
        self.assertEqual(self.api("state")["history"][0]["status"], "restored")

    def test_lighthouse_device_profiles(self):
        import scanner

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = self.base + "/fixture"
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH"), args=[f"--remote-debugging-port={port}"]
            )
            try:
                for device in ("Mobile", "Desktop"):
                    result = scanner.measured_page(
                        browser, {"url": base + "/", "device": device}, base, port
                    )
                    self.assertGreater(result["metrics"]["lcp"], 0)
                    self.assertGreaterEqual(result["metrics"]["tbt"], 0)
                    self.assertIn("Lighthouse", result["profile"])
            finally:
                browser.close()

    def test_schedule(self):
        self.api("schedule", {"hours": 24})
        self.assertEqual(self.api("state")["schedule"]["hours"], 24)
        self.api("schedule", {"hours": 0})

    def test_scan_and_navigation(self):
        with sync_playwright() as p:
            br = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
            page = br.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(self.base)
            page.get_by_role("button", name="Run storefront scan").click()
            page.wait_for_url("**/#scanner")
            for _ in range(240):
                s = self.api("state")
                if s["scans"] and s["scans"][0]["status"] in ("complete", "failed", "partial"):
                    break
                time.sleep(0.5)
            self.assertEqual(s["scans"][0]["status"], "complete", s["scans"][0])
            self.assertEqual(len(s["tasks"]), 12)
            self.assertEqual({r["device"] for r in s["tasks"]}, {"Mobile", "Desktop"})
            self.assertTrue(s["findings"])
            self.assertTrue(all(t["metrics"]["bytes"] > 0 for t in s["tasks"]))
            page.reload()
            for tab in (
                "Performance Issues",
                "Optimize Website",
                "Image Optimization",
                "Reports & Analytics",
                "History & Backups",
                "Overview",
            ):
                page.get_by_role("link", name=tab, exact=True).click()
                page.get_by_role("heading", name=tab, exact=True).wait_for()
            page.get_by_role("link", name="Performance Issues", exact=True).click()
            search = page.get_by_role("searchbox", name="Search findings")
            search.fill("nonexistent-performance-issue")
            page.get_by_text("0 matching findings").wait_for()
            search.fill("")
            page.get_by_role("button", name="Inspect").first.click()
            page.locator("dialog[open] code").first.wait_for()
            page.keyboard.press("Escape")
            page.get_by_role("link", name="Scanner", exact=True).click()
            page.get_by_role("button", name="View", exact=True).first.click()
            page.get_by_role("img", name="Captured storefront viewport").wait_for()
            page.keyboard.press("Escape")
            page.get_by_role("link", name="Reports & Analytics", exact=True).click()
            page.get_by_text("Complete a second scan to compare performance changes.").wait_for()
            page.get_by_role("button", name="Look up field data").click()
            page.get_by_text("Field data is unavailable for the local test store.").wait_for()
            page.get_by_role("link", name="Overview", exact=True).click()
            if os.getenv("SPEED_SCREENSHOT"):
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.screenshot(path=os.environ["SPEED_SCREENSHOT"])
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator("#menu").click()
            page.get_by_role("link", name="Image Optimization").click()
            page.get_by_role("button", name="Optimize image").first.click()
            page.get_by_role("button", name="Generate preview").click()
            page.get_by_role("heading", name="Review image change").wait_for()
            page.get_by_role("button", name="Approve & apply").click()
            page.locator("dialog").wait_for(state="hidden")
            page.locator("#menu").click()
            page.get_by_role("link", name="History & Backups").click()
            page.get_by_role("button", name="Restore", exact=True).first.click()
            page.get_by_role("button", name="Restore original", exact=True).click()
            page.locator("dialog").wait_for(state="hidden")
            self.assertEqual(self.api("state")["history"][0]["status"], "restored")
            self.assertFalse(errors, errors)
            br.close()

    def test_design_interactions(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
            page = browser.new_page(viewport={"width": 390, "height": 844})
            try:
                page.goto(self.base)
                page.get_by_role("heading", name="Overview", exact=True).wait_for()
                page.locator("#menu").click()
                self.assertEqual(page.locator("#menu").get_attribute("aria-expanded"), "true")
                page.keyboard.press("Escape")
                self.assertEqual(page.locator("#menu").get_attribute("aria-expanded"), "false")
                page.keyboard.press("Control+k")
                query = page.get_by_role("textbox", name="Find a screen")
                query.fill("missing screen")
                page.get_by_text("No matching screens.").wait_for()
                query.fill("image")
                query.press("Enter")
                page.get_by_role("button", name="Optimize image").first.click()
                page.locator("#width").fill("0")
                page.get_by_role("button", name="Generate preview").click()
                self.assertFalse(page.locator("#width").evaluate("input => input.validity.valid"))
                page.locator("#width").fill("830")
                page.locator("#quality").fill("74")
                page.get_by_role("button", name="Generate preview").click()
                page.get_by_role("button", name="Adjust settings").click()
                self.assertEqual(page.locator("#width").input_value(), "830")
                self.assertEqual(page.locator("#quality").input_value(), "74")
                page.keyboard.press("Escape")
                self.assertEqual(page.locator("dialog[open]").count(), 0)
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                if os.getenv("SPEED_MOBILE_SCREENSHOT"):
                    page.screenshot(path=os.environ["SPEED_MOBILE_SCREENSHOT"])
            finally:
                browser.close()

    def test_theme_workspace_ui(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
            try:
                page = browser.new_page()
                page.goto(self.base + "/#optimize")
                page.get_by_role("button", name="Select a theme").click()
                page.get_by_role("button", name="Create unpublished duplicate").click()
                page.get_by_role("button", name="Choose theme files").click()
                page.get_by_role("checkbox", name="assets/theme.css").check()
                page.get_by_role("button", name="Generate exact preview").click()
                page.get_by_role("button", name="Approve exact changes").click()
                page.get_by_role("button", name="Review rollback").click()
                page.get_by_role("button", name="Restore approved batch").click()
                page.locator("dialog .pill", has_text="restored").wait_for(timeout=10000)
            finally:
                browser.close()

    def test_unpublished_theme_journey(self):
        state = self.api("state")
        if not state["scans"] or state["scans"][0]["status"] != "complete":
            self.api("scan", {})
            for _ in range(180):
                state = self.api("state")
                if state["scans"][0]["status"] == "complete":
                    break
                time.sleep(0.5)
        run = self.api(
            "theme/duplicate",
            {"source": "gid://shopify/OnlineStoreTheme/1", "key": "full-theme-journey"},
        )
        run = self.api(
            "theme/plan", {"run": run["id"], "files": ["assets/theme.css", "assets/catalog.js"]}
        )
        run = self.api("theme/apply", {"run": run["id"], "approval": run["approval"]})
        run = self.api("theme/validate", {"run": run["id"]})
        for _ in range(700):
            run = self.api("theme/workspace?run=" + run["id"])
            if run["state"] != "validating":
                break
            time.sleep(0.5)
        self.assertEqual(run["state"], "validated", run.get("evidence"))
        self.assertEqual(run["coverage"], {"done": 24, "total": 24, "failed": 0})
        self.assertEqual(len(run["verdicts"]), 36)
        self.assertTrue(all(len(e["metrics"]["samples"]) == 3 for e in run["evidence"]))
        self.assertEqual({r["theme"] for r in run["evidence"]}, {"original", "optimized"})
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
            try:
                page = browser.new_page()
                page.goto(self.base + "/#reports")
                page.get_by_role("row").filter(has_text=run["name"]).get_by_role(
                    "button", name="View change results"
                ).click()
                dialog = page.get_by_role("dialog")
                for title in ("Before and after", "Mobile", "Desktop"):
                    dialog.get_by_role("heading", name=title, exact=True).wait_for()
                self.assertEqual(
                    dialog.get_by_role("columnheader", name="Verdict", exact=True).count(), 2
                )
            finally:
                browser.close()
        self.assertEqual(
            self.api("theme/restore", {"run": run["id"], "approval": run["approval"]})["state"],
            "restored",
        )

    def test_recovery_and_retry_buttons(self):
        run = self.api(
            "theme/duplicate",
            {"source": "gid://shopify/OnlineStoreTheme/1", "key": "recover-ui-fixture"},
        )
        self.api("theme/plan", {"run": run["id"], "files": ["assets/theme.css"]})
        with sqlite3.connect(Path(self.tmp.name) / "speed.sqlite") as c:
            c.execute("UPDATE theme_runs SET state='applying' WHERE id=?", (run["id"],))
            c.execute("UPDATE theme_files SET state='sending' WHERE run=?", (run["id"],))
            c.execute(
                "UPDATE demo_theme_assets SET body=(SELECT candidate FROM theme_files WHERE run=?) WHERE theme=? AND name='assets/theme.css'",
                (run["id"], run["target"]),
            )
            scan = c.execute("INSERT INTO scans(shop,status) VALUES('demo','partial')").lastrowid
            c.execute("INSERT INTO coverage_tracking VALUES(?)", (scan,))
            c.execute(
                "INSERT INTO tasks(scan,url,device,status,error) VALUES(?,?,'Mobile','failed','Fixture timeout')",
                (scan, self.base + "/fixture/"),
            )

        def remove_retry_fixture():
            with sqlite3.connect(Path(self.tmp.name) / "speed.sqlite") as c:
                c.execute("DELETE FROM tasks WHERE scan=?", (scan,))
                c.execute("DELETE FROM scan_limits WHERE scan=?", (scan,))
                c.execute("DELETE FROM scans WHERE id=?", (scan,))

        self.addCleanup(remove_retry_fixture)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
            try:
                page = browser.new_page()
                page.goto(self.base + "/#history")
                page.get_by_role("row").filter(has_text=run["name"]).get_by_role(
                    "button", name="Inspect recovery"
                ).click()
                page.get_by_role("button", name="Check change status").click()
                page.get_by_role("cell", name="Approved version verified", exact=True).wait_for()
                page.keyboard.press("Escape")
                page.get_by_role("link", name="Reports & Analytics", exact=True).click()
                page.get_by_text("Fixture timeout", exact=True).wait_for()
                page.get_by_role("button", name="Retry this check").click()
                for _ in range(100):
                    state = self.api("state")
                    if state["scans"][0]["status"] == "complete":
                        break
                    time.sleep(0.2)
                self.assertEqual(state["scans"][0]["status"], "complete")
                self.assertEqual(len(state["tasks"]), 1)
            finally:
                browser.close()

    def test_image_batch_preview_apply_restore(self):
        key = "batch-preview-restore-test"
        assets = ["field-jacket", "studio-cap"]
        self.api("image-batch/create", dict(key=key, assets=assets, width=900, quality=75))

        def wait_for(status):
            for _ in range(100):
                batch = self.api("image-batch?key=" + key)
                if batch["state"] == status:
                    return batch
                time.sleep(0.15)
            self.fail(str(batch))

        preview = wait_for("preview")
        self.assertEqual({i["state"] for i in preview["items"]}, {"ready"})
        self.api("image-batch/approve", dict(key=key, approval=preview["approval"]))
        complete = wait_for("complete")
        for i in complete["items"]:
            self.assertEqual(i["state"], "optimized")
            self.api("restore", {"id": i["change_id"]})

    def test_auto_validation_and_restore(self):
        for asset in ("theme.css", "catalog.js", "lazy.flag"):
            self.api("auto", {"asset": asset})
            row = self.api("state")["history"][0]
            self.assertEqual(row["status"], "applied")
            self.api("restore", {"id": row["id"]})

    def test_origin_and_field_status(self):
        with self.assertRaises(HTTPError):
            urlopen(Request(self.base + "/api/scan", b"{}"))
        self.assertIn("message", self.api("field"))


if __name__ == "__main__":
    unittest.main()
