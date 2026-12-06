import base64
import hashlib
import io
import os
import secrets
import shutil
import threading
import time
from PIL import Image, ImageOps
from db import DATA, db, next_id
import fixture, shop, scanner, maintenance

LOCK = threading.RLock()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atom(path, data):
    temp = path.with_name(path.name + "." + secrets.token_hex(6))
    temp.write_bytes(data)
    os.replace(temp, path)


def current(store, asset, kind="image"):
    if store != "demo":
        if kind != "image":
            raise ValueError("Theme-owned changes require merchant review")
        return shop.live_image(store, asset)
    if kind == "image":
        return fixture.path(asset).read_bytes()
    if asset == "lazy.flag":
        return b"enabled" if (DATA / asset).exists() else b""
    if asset not in fixture.FILES:
        raise ValueError("Unknown asset")
    return (DATA / asset).read_bytes()


def write(store, asset, data, mime, kind):
    if store != "demo":
        return shop.replace_file(store, asset, data, mime)
    if kind == "image":
        atom(fixture.path(asset), data)
    elif asset == "lazy.flag" and not data:
        (DATA / asset).unlink(missing_ok=True)
    else:
        atom(DATA / asset, data)


def thumb(binary):
    with Image.open(io.BytesIO(binary)) as im:
        im.thumbnail((640, 420))
        buf = io.BytesIO()
        im.save(buf, "PNG" if "A" in im.getbands() else "JPEG")
        mime = "image/png" if "A" in im.getbands() else "image/jpeg"
    return "data:" + mime + ";base64," + base64.b64encode(buf.getvalue()).decode()


def preview(store, asset, width, quality, fmt):
    with db() as c:
        item = c.execute("SELECT * FROM assets WHERE shop=? AND id=?", (store, asset)).fetchone()
    if not item:
        raise ValueError("Refresh the image inventory")
    original = current(store, asset)
    requested_format = fmt
    with db() as c:
        same = c.execute(
            """SELECT 1 FROM changes t JOIN image_parameters p ON p.change_id=t.id
            WHERE t.shop=? AND t.asset=? AND t.status='applied' AND t.new_hash=? AND p.width=? AND p.quality=? AND p.format=? LIMIT 1""",
            (store, asset, digest(original), width, quality, fmt),
        ).fetchone()
    if same:
        raise ValueError("Already optimized with these settings")
    with Image.open(io.BytesIO(original)) as src:
        if src.width * src.height > 40000000 or getattr(src, "is_animated", False):
            raise ValueError("Only still images up to 40 megapixels are supported")
        orig_fmt = src.format
        im = ImageOps.exif_transpose(src)
        before = im.size
        alpha = "A" in im.getbands() or "transparency" in im.info
        fmt = orig_fmt if fmt == "original" else fmt.upper()
        if fmt not in ("JPEG", "PNG", "AVIF", "WEBP"):
            raise ValueError("Unsupported format")
        can_apply = store == "demo" or fmt == orig_fmt
        if alpha and fmt == "JPEG":
            raise ValueError("JPEG cannot preserve transparency")
        if not 1 <= width <= 16000 or not 1 <= quality <= 100:
            raise ValueError("Invalid dimensions or quality")
        im.thumbnail((width, 16000), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        kwargs = {"optimize": True} if fmt == "PNG" else {"quality": quality}
        if im.getexif() and fmt in ("JPEG", "PNG", "WEBP", "AVIF"):
            kwargs["exif"] = im.getexif().tobytes()
        if fmt == "JPEG" and src.info.get("progressive"):
            kwargs["progressive"] = True
        if im.info.get("icc_profile"):
            kwargs["icc_profile"] = im.info["icc_profile"]
        im.save(buf, fmt, **kwargs)
        after = im.size
    candidate = buf.getvalue()
    if len(candidate) >= len(original):
        raise ValueError("This version saves no bytes. Try a smaller width or lower quality.")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        maintenance.reserve_backup(c, store, len(original) + len(candidate))
        ident = c.execute(
            "INSERT INTO changes(id,shop,asset,name,old,new,mime,status,old_hash,new_hash) VALUES(?,?,?,?,?,?,?,'preview',?,?)",
            (
                next_id(c, "changes"),
                store,
                asset,
                item["name"],
                original,
                candidate,
                Image.MIME[fmt],
                digest(original),
                digest(candidate),
            ),
        ).lastrowid
        c.execute(
            "INSERT INTO image_parameters VALUES(?,?,?,?)",
            (ident, width, quality, requested_format),
        )
    return dict(
        id=ident,
        canApply=can_apply,
        before=thumb(original),
        after=thumb(candidate),
        oldBytes=len(original),
        newBytes=len(candidate),
        oldSize=before,
        newSize=after,
    )


def change(store, ident, restore=False):
    with LOCK:
        with db() as c:
            row = c.execute(
                "SELECT * FROM changes WHERE shop=? AND id=?", (store, ident)
            ).fetchone()
        if not row:
            raise ValueError("Unknown change")
        status = "restored" if restore else "applied"
        if row["status"] == status:
            return
        if row["status"] != ("applied" if restore else "preview"):
            raise ValueError("Refresh history to check this operation")
        with db() as c:
            inflight = c.execute(
                "SELECT id FROM changes WHERE shop=? AND asset=? AND status IN ('applying','restoring')",
                (store, row["asset"]),
            ).fetchone()
        if inflight:
            raise ValueError(
                "A change is being verified for this asset. Check its status in History."
            )
        before = current(store, row["asset"], row["kind"])
        if digest(before) != row["new_hash" if restore else "old_hash"]:
            raise ValueError("Conflict: the asset changed since this version was saved")
        if store != "demo" and row["kind"] == "image":
            with Image.open(io.BytesIO(before)) as src:
                if Image.MIME[src.format] != row["mime"]:
                    raise ValueError("Download format conversions as separate assets")
        target = row["old" if restore else "new"]
        if digest(target) != row["old_hash" if restore else "new_hash"]:
            raise ValueError("Saved asset failed integrity verification")
        mime = row["mime"]
        if restore and row["kind"] == "image":
            with Image.open(io.BytesIO(target)) as src:
                mime = Image.MIME[src.format]
        with db() as c:
            c.execute(
                "UPDATE changes SET status=? WHERE id=?",
                ("restoring" if restore else "applying", ident),
            )
        try:
            write(store, row["asset"], target, mime, row["kind"])
        except ValueError:
            # A definitive Shopify userError means that no update was accepted.
            with db() as c:
                c.execute("UPDATE changes SET status=? WHERE id=?", (row["status"], ident))
            raise
        reconcile_one(store, row["asset"], row["kind"], ident, status, digest(target))


def reconcile_one(store, asset, kind, ident, status, expected):
    try:
        observed = digest(current(store, asset, kind))
    except Exception:
        return
    if observed == expected:
        with db() as c:
            c.execute("UPDATE changes SET status=? WHERE id=?", (status, ident))


def reconcile(store):
    with LOCK:
        with db() as c:
            rows = c.execute(
                "SELECT * FROM changes WHERE shop=? AND status IN ('applying','restoring')",
                (store,),
            ).fetchall()
        for r in rows:
            undo = r["status"] == "restoring"
            reconcile_one(
                store,
                r["asset"],
                r["kind"],
                r["id"],
                "restored" if undo else "applied",
                r["old_hash"] if undo else r["new_hash"],
            )


def validate_fixture(asset, old, new):
    from playwright.sync_api import sync_playwright

    url = scanner.base_url("demo") + "/products/field-jacket"
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        try:
            for width, height in ((390, 844), (1440, 900)):
                shots = []
                for content in (old, new):
                    page = browser.new_page(viewport={"width": width, "height": height})
                    if asset == "lazy.flag" and content:
                        page.route(
                            url,
                            lambda r: r.fulfill(
                                content_type="text/html",
                                body=fixture.html("/products/field-jacket").replace(
                                    "<img  src=", '<img loading="lazy" src='
                                ),
                            ),
                        )
                    elif asset != "lazy.flag":
                        page.route(
                            "**/fixture/" + asset,
                            lambda r: r.fulfill(
                                body=content,
                                content_type="text/css"
                                if asset.endswith("css")
                                else "application/javascript",
                            ),
                        )
                    page.goto(url)
                    page.locator("#variant").select_option("Large")
                    if page.locator("#selection").inner_text() != "Large":
                        raise ValueError("Variant interaction failed")
                    shots.append(page.screenshot())
                    page.close()
                if shots[0] != shots[1]:
                    raise ValueError("Visual validation failed")
        finally:
            browser.close()


def automatic(store, asset):
    if store != "demo" or asset not in (*fixture.FILES, "lazy.flag"):
        raise ValueError("Only app-owned resources support automatic changes")
    with LOCK:
        old = current(store, asset, "theme")
        if asset == "lazy.flag":
            new = b"enabled"
        else:
            # These assets belong to the fixture and ship with precompiled equivalents.
            # Never transform merchant JavaScript or CSS with whitespace substitutions.
            compiled = {
                "theme.css": b"body{margin:0;background:#eee9df;color:#28362a;font:18px Georgia,serif}main{max-width:960px;margin:36px auto;padding:28px}img{max-width:100%}figure{margin:64px 0}nav a{margin-right:12px}",
                "catalog.js": b"document.addEventListener('change',function(e){if(e.target.id==='variant'){document.querySelector('#selection').textContent=e.target.value}});",
            }
            new = compiled[asset]
            if old not in (fixture.FILES[asset].encode(), new):
                raise ValueError("The source changed. Rebuild and validate this asset first.")
        if old == new:
            raise ValueError("This optimization is already applied")
        validate_fixture(asset, old, new)
        with db() as c:
            ident = c.execute(
                "INSERT INTO changes(id,shop,asset,name,old,new,mime,status,old_hash,new_hash,kind) VALUES(?,?,?,?,?,?,?,'preview',?,?,'theme')",
                (
                    next_id(c, "changes"),
                    store,
                    asset,
                    asset,
                    old,
                    new,
                    "application/octet-stream",
                    digest(old),
                    digest(new),
                ),
            ).lastrowid
        change(store, ident)
