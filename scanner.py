import hashlib
import gzip
import io
import http.client
import json
import os
import socket
import sqlite3
import time
import statistics
import subprocess
import ssl
import threading
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
from xml.etree import ElementTree
from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout
from db import db, ROOT, DATA, next_id
from netguard import start_proxy, public_socket
from fixture import PAGES

AUDIT = (ROOT / "audit.js").read_text().strip().removesuffix(";")
OBSERVER = (ROOT / "observer.js").read_text()
DEVICES = {"Mobile": (390, 844, 2), "Desktop": (1440, 900, 1)}
EVENT = threading.Event()
PORT = 0
PROXY = 0
WORKER = None


def restricted(path):
    return path.startswith("/cart/") or any(
        x in path.lower().split("/")
        for x in (
            "checkout",
            "checkouts",
            "account",
            "admin",
            "challenge",
            "password",
            "customer_authentication",
        )
    )


def canonical(raw, base):
    u = urlsplit(urljoin(base, raw))
    b = urlsplit(base)
    if (u.scheme, u.netloc) != (b.scheme, b.netloc) or u.username or u.password:
        return
    path = u.path or "/"
    if base.startswith("http://127.0.0.1") and not path.startswith("/fixture/"):
        return
    if restricted(path):
        return
    if path.lower().endswith(
        (
            ".xml",
            ".js",
            ".css",
            ".jpg",
            ".jpeg",
            ".gif",
            ".webp",
            ".avif",
            ".png",
            ".svg",
            ".pdf",
            ".woff",
            ".woff2",
            ".zip",
            ".mp4",
            ".json",
            ".ico",
        )
    ):
        return
    params = [
        (k, v)
        for k, v in parse_qsl(u.query)
        if k in ("q", "page", "variant", "sort_by") or k.startswith("filter.")
    ]
    return urlunsplit((b.scheme, b.netloc, path, urlencode(sorted(params)), ""))


def sitemap(base):
    host = urlsplit(base).hostname
    pending = [base + "/sitemap.xml"]
    seen = set()
    failures = []
    while pending:
        url = pending.pop()
        if url in seen:
            continue
        seen.add(url)
        u = urlsplit(url)
        if u.scheme != "https" or u.hostname != host or u.port not in (443, None):
            failures.append("Child sitemap outside permitted origin")
            continue
        conn = http.client.HTTPSConnection(host, timeout=15)
        try:
            conn.sock = ssl.create_default_context().wrap_socket(
                public_socket(host, 443), server_hostname=host
            )
            conn.request("GET", u.path + ("?" + u.query if u.query else ""))
            res = conn.getresponse()
            if res.status != 200:
                raise ValueError(f"Sitemap returned HTTP {res.status}")
            xml = res.read(20_000_001)
            if len(xml) > 20_000_000:
                raise ValueError("Sitemap exceeded the per-document byte limit")
            if xml.startswith(b"\x1f\x8b"):
                with gzip.GzipFile(fileobj=io.BytesIO(xml)) as packed:
                    xml = packed.read(20_000_001)
                if len(xml) > 20_000_000:
                    raise ValueError("Expanded sitemap exceeds limit")
            root = ElementTree.fromstring(xml)
            if root.tag.split("}")[-1] not in ("sitemapindex", "urlset"):
                raise ValueError("Unexpected sitemap document")
            for child in root:
                loc = child.find("{*}loc")
                if loc is None or not loc.text:
                    continue
                if child.tag.split("}")[-1] == "sitemap":
                    pending.append(loc.text)
                elif child.tag.split("}")[-1] == "url":
                    yield loc.text
        except (ValueError, OSError, ElementTree.ParseError, http.client.HTTPException) as exc:
            failures.append(type(exc).__name__)
        finally:
            conn.close()
    if failures:
        raise ValueError(f"{len(failures)} sitemap documents were inaccessible or invalid")


def page_type(url):
    path = urlsplit(url).path.removeprefix("/fixture").strip("/")
    if not path:
        return "Homepage"
    if path.startswith("blogs/") and len(path.split("/")) > 2:
        return "Article"
    return {
        "products": "Product",
        "collections": "Collection",
        "cart": "Cart",
        "blogs": "Blog",
        "pages": "Content",
        "search": "Search",
    }.get(path.split("/")[0], "Content")


class TemporaryPageError(ValueError):
    def __init__(self, status, delay):
        super().__init__(f"Temporary storefront response (HTTP {status})")
        self.delay = delay


def set_scope(shop, prefix):
    if (
        not isinstance(prefix, str)
        or not prefix.startswith("/")
        or any(ch in prefix for ch in ("?", "#", "\\", "%", "..", "//"))
        or len(prefix) > 240
    ):
        raise ValueError("Enter a storefront path prefix, such as / or /products")
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO scan_scopes VALUES(?,?)", (shop, prefix.rstrip("/") or "/")
        )


def record_skip(c, scan, page, reason):
    key = hashlib.sha256(page.encode()).hexdigest()
    c.execute("INSERT OR IGNORE INTO scan_skips VALUES(?,?,?)", (scan, key, reason))


def discover(c, scan, urls, base):
    def eligible():
        for raw in urls:
            url = canonical(raw, base)
            if url:
                yield url
                continue
            parsed = urlsplit(urljoin(base, raw))
            if (parsed.scheme, parsed.netloc) == (
                urlsplit(base).scheme,
                urlsplit(base).netloc,
            ) and restricted(parsed.path):
                record_skip(c, scan, parsed.path, "Restricted storefront route")

    enqueue(c, scan, eligible())


def enqueue(c, scan, urls):
    scope = c.execute("SELECT prefix FROM scan_limits WHERE scan=?", (scan,)).fetchone()
    prefix = scope[0] if scope else "/"

    def pairs():
        for u in urls:
            if not u:
                continue
            parsed = urlsplit(u)
            path = parsed.path.removeprefix("/fixture") if parsed.scheme == "http" else parsed.path
            if prefix != "/" and path != prefix and not path.startswith(prefix + "/"):
                record_skip(c, scan, u, "Outside scan scope")
                continue
            for d in DEVICES:
                yield scan, u, d

    c.executemany("INSERT OR IGNORE INTO tasks(scan,url,device) VALUES(?,?,?)", pairs())


def base_url(shop):
    if shop == "demo":
        return f"http://127.0.0.1:{PORT}/fixture"
    with db() as c:
        host = c.execute("SELECT domain FROM stores WHERE shop=?", (shop,)).fetchone()[0]
    return "https://" + host


def new_scan(shop):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT id FROM scans WHERE shop=? AND status IN ('queued','running')", (shop,)
        ).fetchone()
        if row:
            return row[0]
        scan = next_id(c, "scans")
        c.execute("INSERT INTO scans(id,shop,status) VALUES(?,?,'queued')", (scan, shop))
        c.execute(
            "INSERT INTO scan_limits SELECT ?,coalesce((SELECT prefix FROM scan_scopes WHERE shop=?),'/')",
            (scan, shop),
        )
    EVENT.set()
    return scan


def scan_page(browser, url, device, base, capture=None, expected_theme=None):
    width, height, dpr = DEVICES[device]
    ctx = browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=dpr,
        is_mobile=device == "Mobile",
        has_touch=device == "Mobile",
        service_workers="block",
        accept_downloads=False,
    )
    try:
        ctx.add_init_script(OBSERVER)
        page = ctx.new_page()
        errors = []
        if expected_theme:
            page.on("pageerror", lambda _: errors.append("Uncaught script error"))

        def restrict(route):
            dest = urlsplit(route.request.url)
            if base.startswith("http:"):
                allowed = dest.netloc == urlsplit(base).netloc and dest.path.startswith("/fixture/")
            else:
                allowed = dest.scheme == "https" and (
                    not route.request.is_navigation_request()
                    or route.request.frame != page.main_frame
                    or dest.netloc == urlsplit(base).netloc
                )
            return (
                route.continue_()
                if allowed and route.request.method in ("GET", "HEAD")
                else route.abort()
            )

        ctx.route("**/*", restrict)
        cdp = ctx.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Performance.enable")
        mobile = device == "Mobile"
        cdp.send(
            "Network.emulateNetworkConditions",
            {
                "offline": False,
                "latency": 80 if mobile else 20,
                "downloadThroughput": 1250000 if mobile else 6250000,
                "uploadThroughput": 625000,
            },
        )
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 3 if mobile else 1})
        transferred = []
        cdp.on("Network.loadingFinished", lambda e: transferred.append(e["encodedDataLength"]))
        resp = page.goto(url, wait_until="load", timeout=45000)
        if resp and resp.status in (429, 502, 503, 504):
            raw = resp.headers.get("retry-after", "")
            delay = int(raw) if raw.isdigit() else 5
            raise TemporaryPageError(resp.status, max(1, min(600, delay)))
        if not resp or resp.status >= 400:
            raise ValueError(f"Page returned {resp.status if resp else 'no response'}")
        page.wait_for_timeout(950)
        if urlsplit(page.url).path in ("/password", "/challenge"):
            raise ValueError("Storefront access is restricted")
        if expected_theme:
            actual = page.evaluate(
                "document.querySelector('meta[name=speed-fixture-theme]')?.content"
                if base.startswith("http:")
                else "String(window.Shopify?.theme?.id ?? '')"
            )
            if actual != expected_theme:
                raise ValueError("The storefront did not confirm the requested preview theme")
            if base.startswith("http:"):
                page.locator("#variant").select_option("Large")
                if page.locator("#selection").inner_text() != "Large":
                    raise ValueError("Variant selection failed on the preview")
        value = page.evaluate(AUDIT)
        if expected_theme:
            if errors:
                raise ValueError("Preview had an uncaught JavaScript error")
            value["controls"] = page.evaluate(
                """() => Object.fromEntries(["form","select","input[type=submit]","button[type=submit]"].map(s=>[s,document.querySelectorAll(s).length]))"""
            )
        if capture:
            capture.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(capture), type="jpeg", quality=65, timeout=12000)
        timings = {m["name"]: m["value"] for m in cdp.send("Performance.getMetrics")["metrics"]}
        value["metrics"].update(
            bytes=sum(transferred),
            requests=len(transferred),
            js=round(timings.get("ScriptDuration", 0) * 1000),
        )
        return value
    finally:
        ctx.close()


def measured_page(browser, task, base, debug_port):
    capture = (
        DATA / "captures" / str(task["scan"]) / (str(task["id"]) + ".jpg")
        if "id" in task.keys()
        else None
    )
    value = scan_page(browser, task["url"], task["device"], base, capture)
    value["metrics"]["observedBlocking"] = value["metrics"].pop("tbt")
    value["metrics"]["tbt"] = None
    value["profile"] = "Browser diagnostics"
    if os.getenv("SPEED_LIGHTHOUSE", "1") == "0":
        return value
    repeats = max(1, min(5, int(os.getenv("SPEED_MEASUREMENTS", "1"))))
    samples = []
    for _ in range(repeats):
        cmd = ["node", str(ROOT / "lighthouse.mjs"), task["url"], task["device"], str(debug_port)]
        job = subprocess.run(cmd, capture_output=True, text=True, timeout=125, cwd=ROOT)
        if job.returncode:
            raise ValueError("Lighthouse could not measure this page: " + job.stderr[-180:])
        sample = json.loads(job.stdout)
        samples.append(sample["metrics"])
        if len(samples) == 1:
            value["findings"].extend(sample["findings"])
    for key in samples[0]:
        numbers = [sample[key] for sample in samples if sample[key] is not None]
        value["metrics"][key] = statistics.median(numbers) if numbers else None
    value["profile"] = "Lighthouse " + sample["version"] + " / " + str(repeats) + " run(s)"
    value["samples"] = samples
    return value


def retry_failed(store, scan=None, task=None):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT id,status FROM scans WHERE shop=? AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1",
            (store, scan, scan),
        ).fetchone()
        if not row or row["status"] not in ("partial", "failed"):
            raise ValueError("Choose a finished scan with failed pages.")
        params = (row["id"], task, task)
        failed = "SELECT id FROM tasks WHERE scan=? AND status='failed' AND (? IS NULL OR id=?)"
        if not c.execute(failed, params).fetchone():
            raise ValueError("No matching failed page to retry.")
        c.execute("DELETE FROM retry_tasks WHERE task IN (" + failed + ")", params)
        c.execute(
            "UPDATE tasks SET status='queued',error=NULL WHERE id IN (" + failed + ")", params
        )
        c.execute("INSERT OR IGNORE INTO targeted_retries VALUES(?)", (row["id"],))
        c.execute("UPDATE scans SET status='queued' WHERE id=?", (row["id"],))
    EVENT.set()


def process(scan, shop):
    base = base_url(shop)
    with db() as c:
        targeted = bool(
            c.execute("SELECT 1 FROM targeted_retries WHERE scan=?", (scan,)).fetchone()
        )
        c.execute(
            "UPDATE scans SET status='running',error=CASE WHEN ? THEN error ELSE '' END WHERE id=?",
            (targeted, scan),
        )
        c.execute(
            "INSERT OR IGNORE INTO scan_limits SELECT ?,coalesce((SELECT prefix FROM scan_scopes WHERE shop=?),'/')",
            (scan, shop),
        )
        if not targeted:
            c.execute("INSERT OR IGNORE INTO coverage_tracking VALUES(?)", (scan,))
            enqueue(
                c,
                scan,
                [base + u for u in PAGES]
                if shop == "demo"
                else [base + "/", base + "/cart", base + "/search?q=shop"],
            )
    if shop != "demo" and not targeted:
        try:
            urls = []
            for raw in sitemap(base):
                urls.append(raw)
                if len(urls) >= 250:
                    with db() as c:
                        discover(c, scan, urls, base)
                    urls.clear()
        except Exception as e:
            with db() as c:
                c.execute(
                    "UPDATE scans SET error=? WHERE id=?",
                    ("Sitemap discovery incomplete: " + str(e)[:150], scan),
                )
        finally:
            with db() as c:
                discover(c, scan, urls, base)
    with sync_playwright() as p:
        args = ["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            debug_port = sock.getsockname()[1]
        args.extend(
            ["--remote-debugging-address=127.0.0.1", f"--remote-debugging-port={debug_port}"]
        )
        options = {}
        if shop != "demo":
            options["proxy"] = {"server": f"http://127.0.0.1:{PROXY}", "bypass": "<-loopback>"}
        browser = p.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"),
            args=args,
            chromium_sandbox=shop != "demo",
            **options,
        )
        try:
            while True:
                with db() as c:
                    task = c.execute(
                        """SELECT t.* FROM tasks t LEFT JOIN retry_tasks r ON r.task=t.id WHERE t.scan=? AND t.status='queued'
                        AND (r.after IS NULL OR r.after<=?) ORDER BY t.id LIMIT 1""",
                        (scan, int(time.time())),
                    ).fetchone()
                if not task:
                    with db() as c:
                        deferred = c.execute(
                            "SELECT 1 FROM tasks WHERE scan=? AND status='queued' LIMIT 1", (scan,)
                        ).fetchone()
                    if deferred:
                        time.sleep(1)
                        continue
                    break
                try:
                    value = measured_page(browser, task, base, debug_port)
                    links = value.pop("links")
                    with db() as c:
                        c.execute("BEGIN IMMEDIATE")
                        if not c.execute(
                            "SELECT 1 FROM scans WHERE id=? AND shop=?", (scan, shop)
                        ).fetchone():
                            import shutil

                            shutil.rmtree(DATA / "captures" / str(scan), ignore_errors=True)
                            return
                        if not targeted:
                            discover(c, scan, links, base)
                        c.execute(
                            "UPDATE tasks SET status='complete',result=?,error=NULL WHERE id=? AND scan=?",
                            (json.dumps(value), task["id"], scan),
                        )
                except (TemporaryPageError, BrowserTimeout) as exc:
                    with db() as c:
                        c.execute("BEGIN IMMEDIATE")
                        if not c.execute(
                            "SELECT 1 FROM tasks WHERE id=? AND scan=?", (task["id"], scan)
                        ).fetchone():
                            return
                        old = c.execute(
                            "SELECT attempts FROM retry_tasks WHERE task=?", (task["id"],)
                        ).fetchone()
                        attempts = 1 + (old[0] if old else 0)
                        wait = max(2**attempts, getattr(exc, "delay", 1))
                        c.execute(
                            "INSERT OR REPLACE INTO retry_tasks VALUES(?,?,?)",
                            (task["id"], attempts, int(time.time() + wait)),
                        )
                        c.execute(
                            "UPDATE tasks SET status=?,error=? WHERE id=?",
                            ("failed" if attempts >= 3 else "queued", str(exc)[:200], task["id"]),
                        )
                except Exception as e:
                    with db() as c:
                        c.execute(
                            "UPDATE tasks SET status='failed',error=? WHERE id=? AND scan=?",
                            (str(e)[:250], task["id"], scan),
                        )
        finally:
            browser.close()
    with db() as c:
        c.execute("DELETE FROM targeted_retries WHERE scan=?", (scan,))
        counts = c.execute(
            "SELECT COUNT(*),SUM(status='failed') FROM tasks WHERE scan=?", (scan,)
        ).fetchone()
        discovery_error = c.execute("SELECT error FROM scans WHERE id=?", (scan,)).fetchone()[0]
        status = (
            "failed"
            if counts[0] == counts[1]
            else "partial"
            if counts[1] or discovery_error
            else "complete"
        )
        c.execute("UPDATE scans SET status=? WHERE id=?", (status, scan))
        print(
            json.dumps(
                {
                    "event": "scan_finished",
                    "scan": scan,
                    "status": status,
                    "tasks": counts[0],
                    "failed": counts[1],
                }
            ),
            flush=True,
        )


def set_schedule(shop, hours):
    if hours not in (0, 24, 168):
        raise ValueError("Choose off, daily or weekly")
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO schedules VALUES(?,?,?)",
            (shop, hours, int(time.time() + hours * 3600)),
        )
    EVENT.set()


def queue_schedules():
    now = int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        for r in c.execute(
            "SELECT shop,hours FROM schedules WHERE hours>0 AND next_at<=?", (now,)
        ).fetchall():
            c.execute(
                "INSERT INTO scans(id,shop,status) SELECT ?,?,'queued' WHERE NOT EXISTS (SELECT 1 FROM scans WHERE shop=? AND status IN ('queued','running'))",
                (next_id(c, "scans"), r["shop"], r["shop"]),
            )
            c.execute(
                "UPDATE schedules SET next_at=? WHERE shop=?", (now + r["hours"] * 3600, r["shop"])
            )


def start(port):
    global PORT, PROXY, WORKER
    PORT, PROXY = port, start_proxy()
    with db() as c:
        c.execute("UPDATE scans SET status='queued' WHERE status='running'")

    def worker():
        import maintenance

        next_cleanup = 0
        while True:
            if time.monotonic() >= next_cleanup:
                try:
                    maintenance.prune()
                except (OSError, sqlite3.Error):
                    print('{"event":"retention_retry"}', flush=True)
                next_cleanup = time.monotonic() + 3600
            queue_schedules()
            with db() as c:
                row = c.execute(
                    "SELECT id,shop FROM scans WHERE status='queued' ORDER BY id LIMIT 1"
                ).fetchone()
            if not row:
                with db() as c:
                    work = c.execute(
                        "SELECT shop,id FROM theme_runs WHERE state='validating' ORDER BY created LIMIT 1"
                    ).fetchone()
                with db() as c:
                    batch = c.execute(
                        "SELECT shop,id FROM image_batches WHERE state IN ('preparing','applying') ORDER BY created LIMIT 1"
                    ).fetchone()
                if batch:
                    import image_batch

                    try:
                        image_batch.process(*batch)
                    except Exception:
                        with db() as c:
                            c.execute(
                                "UPDATE image_batches SET state='partial' WHERE id=?",
                                (batch["id"],),
                            )
                    continue
                if work:
                    import themes

                    try:
                        themes.process_checks(*work)
                    except Exception as exc:
                        themes.state(work["id"], "validation_failed")
                        themes.event(work["id"], "validation stopped", type(exc).__name__)
                    continue
                EVENT.wait(3)
                EVENT.clear()
                continue
            try:
                process(*row)
            except Exception as e:
                with db() as c:
                    c.execute(
                        "UPDATE scans SET status='failed',error=? WHERE id=?",
                        (str(e)[:300], row[0]),
                    )

    WORKER = threading.Thread(target=worker, daemon=True, name="storefront-jobs")
    WORKER.start()
