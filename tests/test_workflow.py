import json
import os
import shutil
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
