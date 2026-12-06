import gzip
import http.client
import json
import os
import socket
import time
import statistics
import subprocess
import ssl
import threading
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
from xml.etree import ElementTree
from playwright.sync_api import sync_playwright
from db import db, ROOT, DATA
from netguard import start_proxy, public_socket
from fixture import PAGES

AUDIT = (ROOT / "audit.js").read_text().strip().removesuffix(";")
OBSERVER = (ROOT / "observer.js").read_text()
DEVICES = {"Mobile": (390, 844, 2), "Desktop": (1440, 900, 1)}
EVENT = threading.Event()
PORT = 0
PROXY = 0


def canonical(raw, base):
    u = urlsplit(urljoin(base, raw))
    b = urlsplit(base)
    if (u.scheme, u.netloc) != (b.scheme, b.netloc) or u.username or u.password:
        return
    path = u.path or "/"
    if base.startswith("http://127.0.0.1") and not path.startswith("/fixture/"):
        return
    if any(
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
    ):
        return
    if path.startswith("/cart/") or "." in path.rsplit("/", 1)[-1]:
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
    while pending:
        url = pending.pop()
        if url in seen:
            continue
        seen.add(url)
        u = urlsplit(url)
        if u.scheme != "https" or u.hostname != host or u.port not in (443, None):
            continue
        conn = http.client.HTTPSConnection(host, timeout=15)
        try:
            conn.sock = ssl.create_default_context().wrap_socket(
                public_socket(host, 443), server_hostname=host
            )
            conn.request("GET", u.path + ("?" + u.query if u.query else ""))
            res = conn.getresponse()
            if res.status != 200:
                continue
            xml = res.read(20_000_001)
            if len(xml) > 20_000_000:
                continue
            root = ElementTree.fromstring(xml)
            for child in root:
                loc = child.find("{*}loc")
                if loc is None or not loc.text:
                    continue
                if child.tag.split("}")[-1] == "sitemap":
                    pending.append(loc.text)
                elif child.tag.split("}")[-1] == "url":
                    yield loc.text
        finally:
            conn.close()


def page_type(url):
    path = urlsplit(url).path.removeprefix("/fixture").strip("/")
    if not path:
        return "Homepage"
    return {
        "products": "Product",
        "collections": "Collection",
        "cart": "Cart",
        "blogs": "Blog",
        "pages": "Content",
        "search": "Search",
    }.get(path.split("/")[0], "Content")


def enqueue(c, scan, urls):
    c.executemany(
        "INSERT OR IGNORE INTO tasks(scan,url,device) VALUES(?,?,?)",
        ((scan, u, d) for u in urls if u for d in DEVICES),
    )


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
        scan = c.execute("INSERT INTO scans(shop,status) VALUES(?,'queued')", (shop,)).lastrowid
    EVENT.set()
    return scan


def scan_page(browser, url, device, base, capture=None):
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
        if not resp or resp.status >= 400:
            raise ValueError(f"Page returned {resp.status if resp else 'no response'}")
        page.wait_for_timeout(950)
        if urlsplit(page.url).path in ("/password", "/challenge"):
            raise ValueError("Storefront access is restricted")
        value = page.evaluate(AUDIT)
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


def process(scan, shop):
    base = base_url(shop)
    with db() as c:
        c.execute("UPDATE scans SET status='running' WHERE id=?", (scan,))
        enqueue(
            c,
            scan,
            [base + u for u in PAGES]
            if shop == "demo"
            else [base + "/", base + "/cart", base + "/search?q=shop"],
        )
    if shop != "demo":
        try:
            for url in sitemap(base):
                with db() as c:
                    enqueue(c, scan, [canonical(url, base)])
        except Exception as e:
            with db() as c:
                c.execute(
                    "UPDATE scans SET error=? WHERE id=?",
                    ("Sitemap discovery incomplete: " + str(e)[:150], scan),
                )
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
                        "SELECT * FROM tasks WHERE scan=? AND status='queued' ORDER BY id LIMIT 1",
                        (scan,),
                    ).fetchone()
                if not task:
                    break
                try:
                    value = measured_page(browser, task, base, debug_port)
                    links = value.pop("links")
                    with db() as c:
                        enqueue(c, scan, [canonical(u, base) for u in links])
                        c.execute(
                            "UPDATE tasks SET status='complete',result=? WHERE id=?",
                            (json.dumps(value), task["id"]),
                        )
                except Exception as e:
                    with db() as c:
                        c.execute(
                            "UPDATE tasks SET status='failed',error=? WHERE id=?",
                            (str(e)[:250], task["id"]),
                        )
        finally:
            browser.close()
    with db() as c:
        counts = c.execute(
            "SELECT COUNT(*),SUM(status='failed') FROM tasks WHERE scan=?", (scan,)
        ).fetchone()
        status = "failed" if counts[0] == counts[1] else "partial" if counts[1] else "complete"
        c.execute("UPDATE scans SET status=? WHERE id=?", (status, scan))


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
                "INSERT INTO scans(shop,status) SELECT ?,'queued' WHERE NOT EXISTS (SELECT 1 FROM scans WHERE shop=? AND status IN ('queued','running'))",
                (r["shop"], r["shop"]),
            )
            c.execute(
                "UPDATE schedules SET next_at=? WHERE shop=?", (now + r["hours"] * 3600, r["shop"])
            )


def start(port):
    global PORT, PROXY
    PORT, PROXY = port, start_proxy()
    with db() as c:
        c.execute("UPDATE scans SET status='queued' WHERE status='running'")

    def worker():
        while True:
            queue_schedules()
            with db() as c:
                row = c.execute(
                    "SELECT id,shop FROM scans WHERE status='queued' ORDER BY id LIMIT 1"
                ).fetchone()
            if not row:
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

    threading.Thread(target=worker, daemon=True).start()
