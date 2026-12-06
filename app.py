import base64
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit, urlencode
from PIL import Image
from db import ROOT, DATA, db, setup
import fixture, scanner, shop, optimize, themes, decisions, image_batch


def dashboard(store):
    with db() as c:
        scope = c.execute("SELECT prefix FROM scan_scopes WHERE shop=?", (store,)).fetchone()
        schedule = c.execute(
            "SELECT hours,next_at FROM schedules WHERE shop=?", (store,)
        ).fetchone()
        scans = [
            dict(r)
            for r in c.execute(
                """SELECT s.*,count(t.id) total,coalesce(sum(t.status='complete'),0) done,coalesce(sum(t.status='failed'),0) failed
          FROM scans s LEFT JOIN tasks t ON t.scan=s.id WHERE s.shop=? GROUP BY s.id ORDER BY s.id DESC""",
                (store,),
            )
        ]
        tasks = []
        findings = []
        if scans:
            for row in c.execute("SELECT * FROM tasks WHERE scan=? ORDER BY id", (scans[0]["id"],)):
                item = dict(row)
                result = json.loads(item.pop("result") or "{}")
                item["type"] = scanner.page_type(item["url"])
                item["metrics"] = result.get("metrics", {})
                item["title"] = result.get("title", "")
                item["profile"] = result.get("profile", "")
                for f in result.get("findings", []):
                    findings.append({**f, "page": item["url"], "device": item["device"]})
                tasks.append(item)
        batches = [
            dict(r)
            for r in c.execute(
                "SELECT id,state,created FROM image_batches WHERE shop=? ORDER BY rowid DESC LIMIT 50",
                (store,),
            )
        ]
        workspaces = [
            dict(r)
            for r in c.execute(
                "SELECT id,name,state FROM theme_runs WHERE shop=? ORDER BY rowid DESC", (store,)
            )
        ]
        history = [
            dict(r)
            for r in c.execute(
                """SELECT id,name,asset,status,created,kind,length(old) oldBytes,length(new) newBytes
          FROM changes WHERE shop=? AND status!='preview' ORDER BY id DESC""",
                (store,),
            )
        ]
        assets = [
            dict(r)
            for r in c.execute(
                "SELECT id,name,url FROM assets WHERE shop=? ORDER BY name", (store,)
            )
        ]
    return dict(
        shop=store,
        scope=scope[0] if scope else "/",
        schedule=dict(schedule) if schedule else {"hours": 0},
        scans=scans,
        tasks=tasks,
        findings=findings,
        recommendations=decisions.recommendations(findings),
        history=history,
        assets=assets,
        workspaces=workspaces,
        themeAccess=store == "demo" or os.getenv("ENABLE_THEME_WRITES") == "1",
        batches=batches,
    )


class HTTP(BaseHTTPRequestHandler):
    server_version = "SpeedApp"

    def log_request(self, code="-", size="-"):
        pass  # Avoid logging OAuth codes, image transfer tokens, and store URLs.

    def send(self, status, body=b"", mime="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        for k, v in {
            "Content-Type": mime,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            **(headers or {}),
        }.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def cookie(self, name):
        jar = SimpleCookie()
        jar.load(self.headers.get("Cookie", ""))
        return jar[name].value if name in jar else ""

    def store(self):
        if not shop.BASE:
            if self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost"):
                return "demo"
            raise PermissionError("Local demo requires localhost")
        with db() as c:
            row = c.execute(
                "SELECT shop FROM sessions WHERE id=? AND expires>?",
                (self.cookie("session"), time.time()),
            ).fetchone()
        if not row:
            raise PermissionError("Connect your Shopify store")
        return row[0]

    def redirect(self, url, cookie):
        self.send(
            302,
            b"",
            headers={
                "Location": url,
                "Set-Cookie": cookie + "; HttpOnly; SameSite=Lax; Secure; Path=/",
            },
        )

    def do_GET(self):
        self.handle_request(False)

    def do_POST(self):
        self.handle_request(True)

    def handle_request(self, post):
        try:
            self.route(post)
        except (BrokenPipeError, ConnectionResetError):
            return
        except PermissionError as e:
            self.send(403, {"error": str(e)})
        except (ValueError, KeyError, TypeError, ModuleNotFoundError) as e:
            self.send(400, {"error": str(e)})
        except Exception as e:
            print(json.dumps({"event": "request_failed", "kind": type(e).__name__}), flush=True)
            self.send(
                502,
                {"error": "Upstream operation failed. Check its recorded state before retrying."},
            )

    def route(self, post):
        u = urlsplit(self.path)
        path = u.path
        q = dict(parse_qsl(u.query))
        body = b""
        if post:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 <= n <= 2000000:
                raise ValueError("Request too large")
            body = self.rfile.read(n)
        if path == "/healthz" and not post:
            with db() as c:
                c.execute("SELECT 1 FROM scans LIMIT 1").fetchone()
            ready = scanner.WORKER and scanner.WORKER.is_alive()
            return self.send(
                200 if ready else 503, {"status": "ready" if ready else "worker unavailable"}
            )
        if path == "/webhooks" and post:
            expected = base64.b64encode(hmac.digest(shop.SECRET.encode(), body, "sha256")).decode()
            if not shop.SECRET or not hmac.compare_digest(
                expected, self.headers.get("X-Shopify-Hmac-Sha256", "")
            ):
                raise PermissionError("Invalid webhook signature")
            store = shop.shop_domain(self.headers.get("X-Shopify-Shop-Domain", ""))
            topic = self.headers.get("X-Shopify-Topic", "")
            payload = json.loads(body or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("Invalid webhook payload")
            reported = payload.get("myshopify_domain") or payload.get("shop_domain")
            if reported and reported != store:
                raise PermissionError("Webhook store mismatch")
            event_id = self.headers.get("X-Shopify-Event-Id", "")
            if topic in ("shop/redact", "app/uninstalled"):
                with db() as c:
                    import shutil

                    if (
                        event_id
                        and not c.execute(
                            "INSERT OR IGNORE INTO webhook_events VALUES(?,?,?)",
                            (store, event_id, time.time()),
                        ).rowcount
                    ):
                        return self.send(200, {})

                    c.execute(
                        "DELETE FROM retry_tasks WHERE task IN(SELECT t.id FROM tasks t JOIN scans s ON t.scan=s.id WHERE s.shop=?)",
                        (store,),
                    )
                    c.execute(
                        "DELETE FROM scan_limits WHERE scan IN(SELECT id FROM scans WHERE shop=?)",
                        (store,),
                    )
                    for r in c.execute("SELECT id FROM scans WHERE shop=?", (store,)):
                        shutil.rmtree(DATA / "captures" / str(r[0]), ignore_errors=True)
                    c.execute(
                        "DELETE FROM tasks WHERE scan IN (SELECT id FROM scans WHERE shop=?)",
                        (store,),
                    )
                    for table in (
                        "theme_files",
                        "theme_events",
                        "theme_checks",
                        "theme_publications",
                    ):
                        c.execute(
                            f"DELETE FROM {table} WHERE run IN (SELECT id FROM theme_runs WHERE shop=?)",
                            (store,),
                        )
                    c.execute(
                        "DELETE FROM image_items WHERE batch IN(SELECT id FROM image_batches WHERE shop=?)",
                        (store,),
                    )
                    c.execute("DELETE FROM image_batches WHERE shop=?", (store,))
                    c.execute("DELETE FROM theme_runs WHERE shop=?", (store,))
                    c.execute(
                        "DELETE FROM image_parameters WHERE change_id IN(SELECT id FROM changes WHERE shop=?)",
                        (store,),
                    )
                    for table in (
                        "scans",
                        "sessions",
                        "oauth_states",
                        "changes",
                        "assets",
                        "uploads",
                        "schedules",
                        "scan_scopes",
                        "stores",
                    ):
                        c.execute(f"DELETE FROM {table} WHERE shop=?", (store,))
            return self.send(200, {})
        if not post:
            if path == "/" and shop.BASE and q.get("shop"):
                path = "/install"
            if path == "/install":
                if not shop.BASE or not shop.KEY or not shop.SECRET:
                    raise ValueError("Configure APP_URL and Shopify app credentials first")
                domain = shop.shop_domain(q.get("shop", "").lower())
                state = secrets.token_urlsafe(32)
                with db() as c:
                    c.execute(
                        "INSERT INTO oauth_states VALUES(?,?,?)", (state, domain, time.time() + 600)
                    )
                params = urlencode(
                    dict(
                        client_id=shop.KEY,
                        scope=shop.SCOPES,
                        redirect_uri=shop.BASE + "/auth/callback",
                        state=state,
                    )
                )
                return self.redirect(
                    "https://" + domain + "/admin/oauth/authorize?" + params,
                    "oauth=" + state + "; Max-Age=600",
                )
            if path == "/auth/callback":
                state = self.cookie("oauth")
                if (
                    not state
                    or not hmac.compare_digest(state, q.get("state", ""))
                    or not shop.valid_callback(q)
                ):
                    raise PermissionError("Invalid OAuth callback")
                store = shop.shop_domain(q["shop"])
                with db() as c:
                    if not c.execute(
                        "DELETE FROM oauth_states WHERE id=? AND shop=? AND expires>?",
                        (state, store, time.time()),
                    ).rowcount:
                        raise PermissionError(
                            "Shopify authorization has expired or was already used"
                        )
                shop.install(store, q["code"])
                session = secrets.token_urlsafe(48)
                with db() as c:
                    c.execute(
                        "INSERT INTO sessions VALUES(?,?,?)", (session, store, time.time() + 86400)
                    )
                return self.redirect("/", "session=" + session + "; Max-Age=86400")
            if path.startswith("/transfer/"):
                with db() as c:
                    row = c.execute(
                        "SELECT data,mime FROM uploads WHERE id=? AND expires>?",
                        (path.split("/")[-1], time.time()),
                    ).fetchone()
                return self.send(200, *row) if row else self.send(404, {})
            if path.startswith("/fixture/") and not shop.BASE:
                asset = path.split("/")[-1]
                if path.startswith("/fixture/media/"):
                    blob = fixture.path(asset).read_bytes()
                    with Image.open(io.BytesIO(blob)) as im:
                        mime = Image.MIME[im.format]
                    return self.send(200, blob, mime)
                theme = q.get("preview_theme_id", "1")
                if not re.fullmatch(r"1|demo-[a-zA-Z0-9-]{16,64}", theme):
                    raise ValueError("Unknown preview theme")
                if asset in fixture.FILES:
                    data = (fixture.DATA / asset).read_bytes()
                    if theme != "1":
                        with db() as c:
                            entry = c.execute(
                                "SELECT body FROM demo_theme_assets WHERE theme=? AND name=?",
                                (theme, "assets/" + asset),
                            ).fetchone()
                        if not entry:
                            return self.send(404, {})
                        data = entry["body"].encode()
                    return self.send(200, data, mimetypes.guess_type(asset)[0])
                html = fixture.html(path.removeprefix("/fixture"))
                if "preview_theme_id" in q:
                    html = html.replace(
                        "<head>", '<head><meta name="speed-fixture-theme" content="' + theme + '">'
                    )
                    for filename in fixture.FILES:
                        html = html.replace(
                            "/fixture/" + filename,
                            "/fixture/" + filename + "?preview_theme_id=" + theme,
                        )
                return self.send(200, html, "text/html")
            if path in ("/", "/app.js", "/theme-ui.js", "/style.css"):
                name = "index.html" if path == "/" else path[1:]
                return self.send(
                    200,
                    (ROOT / "static" / name).read_bytes(),
                    mimetypes.guess_type(name)[0],
                    {
                        "Content-Security-Policy": "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
                    },
                )
        store = self.store()
        if post:
            expected = shop.BASE or "http://" + self.headers.get("Host", "")
            if (
                self.headers.get("Origin") != expected
                or self.headers.get("Content-Type", "").split(";")[0] != "application/json"
            ):
                raise PermissionError("Invalid request origin")
            data = json.loads(body or b"{}")
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            if path == "/api/scope":
                scanner.set_scope(store, data["prefix"])
                return self.send(200, {"ok": True})
            if path.startswith("/api/image-batch/"):
                key = data["key"]
                if path.endswith("/create"):
                    image_batch.create(
                        store, key, data["assets"], int(data["width"]), int(data["quality"])
                    )
                elif path.endswith("/approve"):
                    image_batch.approve(store, key, data["approval"])
                elif path.endswith("/verify"):
                    with db() as c:
                        c.execute(
                            "UPDATE image_batches SET state='applying' WHERE shop=? AND id=? AND state='verifying'",
                            (store, key),
                        )
                else:
                    return self.send(404, {})
                scanner.EVENT.set()
                return self.send(200, image_batch.view(store, key))
            if path.startswith("/api/theme/"):
                op = path.rsplit("/", 1)[-1]
                run = data.get("run", "")
                if op == "duplicate":
                    run = themes.duplicate(store, data["source"], data["key"])
                elif op == "plan":
                    themes.plan(store, run, data["files"])
                elif op in ("apply", "restore"):
                    themes.execute(store, run, data["approval"], op == "restore")
                elif op == "validate":
                    themes.queue_checks(store, run)
                elif op == "revert":
                    themes.revert_publication(store, run, data["confirmation"])
                elif op == "publish":
                    themes.publish(store, run, data["confirmation"])
                else:
                    return self.send(404, {})
                return self.send(200, themes.snapshot(store, run))
            if path == "/api/scan":
                return self.send(202, {"id": scanner.new_scan(store)})
            if path == "/api/schedule":
                scanner.set_schedule(store, int(data["hours"]))
            elif path == "/api/sync":
                shop.sync_assets(store)
            elif path == "/api/preview":
                return self.send(
                    200,
                    optimize.preview(
                        store,
                        data["asset"],
                        int(data["width"]),
                        int(data["quality"]),
                        data["format"],
                    ),
                )
            elif path in ("/api/apply", "/api/restore"):
                optimize.change(store, int(data["id"]), path.endswith("restore"))
            elif path == "/api/auto":
                optimize.automatic(store, data["asset"])
            elif path == "/api/reconcile":
                optimize.reconcile(store)
            elif path == "/api/retry":
                with db() as c:
                    c.execute("BEGIN IMMEDIATE")
                    row = c.execute(
                        "SELECT id FROM scans WHERE shop=? ORDER BY id DESC LIMIT 1", (store,)
                    ).fetchone()
                    if not row:
                        raise ValueError("No scan available")
                    c.execute(
                        "DELETE FROM retry_tasks WHERE task IN(SELECT id FROM tasks WHERE scan=? AND status='failed')",
                        (row[0],),
                    )
                    c.execute(
                        "UPDATE tasks SET status='queued',error=NULL WHERE scan=? AND status='failed'",
                        (row[0],),
                    )
                    c.execute(
                        "UPDATE scans SET status='queued' WHERE id=? AND status IN ('partial','failed')",
                        (row[0],),
                    )
                scanner.EVENT.set()
            else:
                return self.send(404, {})
            return self.send(200, {"ok": True})
        if path == "/api/image-batch":
            return self.send(200, image_batch.view(store, q["key"]))
        if path == "/api/image-thumb":
            side = q.get("side")
            if side not in ("old", "new"):
                raise ValueError("Invalid side")
            with db() as c:
                r = c.execute(
                    f"SELECT {side} FROM changes WHERE shop=? AND id=? AND kind='image'",
                    (store, int(q["id"])),
                ).fetchone()
            if not r:
                return self.send(404, {})
            url = optimize.thumb(r[0])
            prefix, encoded = url.split(",", 1)
            return self.send(200, base64.b64decode(encoded), prefix[5:].split(";")[0])
        if path == "/api/themes":
            return self.send(200, themes.themes(store))
        if path == "/api/theme/workspace":
            return self.send(200, themes.snapshot(store, q["run"]))
        if path == "/api/theme/assets":
            return self.send(200, themes.candidates(store, q["run"]))
        if path == "/api/state":
            return self.send(200, dashboard(store))
        if path == "/api/field":
            return self.send(200, shop.field_data(store))
        if path == "/api/capture":
            with db() as c:
                row = c.execute(
                    "SELECT t.id,t.scan FROM tasks t JOIN scans s ON s.id=t.scan WHERE t.id=? AND s.shop=? AND t.status='complete'",
                    (int(q["id"]), store),
                ).fetchone()
            if not row:
                return self.send(404, {})
            capture = DATA / "captures" / str(row["scan"]) / (str(row["id"]) + ".jpg")
            return (
                self.send(200, capture.read_bytes(), "image/jpeg")
                if capture.exists()
                else self.send(404, {})
            )
        if path == "/api/export-image":
            with db() as c:
                r = c.execute(
                    "SELECT new,mime FROM changes WHERE shop=? AND id=? AND kind='image'",
                    (store, int(q["id"])),
                ).fetchone()
            if not r:
                return self.send(404, {})
            ext = {
                "image/jpeg": "jpg",
                "image/png": "png",
                "image/webp": "webp",
                "image/avif": "avif",
            }[r["mime"]]
            return self.send(
                200,
                r["new"],
                r["mime"],
                {"Content-Disposition": f'attachment; filename="optimized.{ext}"'},
            )
        if path == "/api/report":
            with db() as c:
                rows = c.execute(
                    "SELECT t.url,t.device,t.result FROM tasks t INNER JOIN scans s ON s.id=t.scan WHERE s.shop=? AND s.id=? AND t.status='complete'",
                    (store, int(q["id"])),
                ).fetchall()
            return self.send(
                200,
                [
                    dict(
                        url=r["url"],
                        device=r["device"],
                        metrics=json.loads(r["result"])["metrics"],
                        profile=json.loads(r["result"]).get("profile"),
                        samples=json.loads(r["result"]).get("samples", []),
                    )
                    for r in rows
                ],
            )
        return self.send(404, {})


def main():
    setup()
    if shop.BASE:
        if not shop.BASE.startswith("https://") or not shop.KEY or not shop.SECRET:
            raise RuntimeError("Hosted mode requires HTTPS APP_URL and Shopify credentials")
    else:
        fixture.init()
    port = int(os.getenv("PORT", "8080"))
    srv = ThreadingHTTPServer((os.getenv("BIND", "127.0.0.1"), port), HTTP)
    scanner.start(port)
    print(f"Speed App listening on port {port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
