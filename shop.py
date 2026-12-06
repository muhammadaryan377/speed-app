import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import threading
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from cryptography.fernet import Fernet
from db import db

BASE = os.getenv("APP_URL", "").rstrip("/")
KEY = os.getenv("SHOPIFY_API_KEY", "")
SECRET = os.getenv("SHOPIFY_API_SECRET", "")
VERSION = os.getenv("SHOPIFY_API_VERSION", "2026-10")
SHOP_RE = re.compile(r"[a-z0-9][a-z0-9-]*\.myshopify\.com\Z")
SCOPES = "read_files,write_files" + (
    ",read_themes,write_themes" if os.getenv("ENABLE_THEME_WRITES") == "1" else ""
)


def shop_domain(s):
    if not SHOP_RE.fullmatch(s):
        raise ValueError("Enter a valid myshopify.com domain")
    return s


def cipher():
    return Fernet(
        base64.urlsafe_b64encode(hashlib.sha256(("speed-token:" + SECRET).encode()).digest())
    )


def post(url, body, headers=None):
    req = Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json", **(headers or {})}
    )
    with urlopen(req, timeout=30) as r:
        return json.load(r)


TOKEN_LOCK = threading.RLock()


def packed(result):
    payload = {
        "access": result["access_token"],
        "refresh": result["refresh_token"],
        "until": time.time() + int(result["expires_in"]),
    }
    return cipher().encrypt(json.dumps(payload).encode()).decode()


def access_token(shop):
    with TOKEN_LOCK, db() as c:
        row = c.execute("SELECT token FROM stores WHERE shop=?", (shop,)).fetchone()
        if not row:
            raise ValueError("Install the app first")
        creds = json.loads(cipher().decrypt(row["token"].encode()))
        if creds["until"] > time.time() + 120:
            return creds["access"]
        result = post(
            f"https://{shop_domain(shop)}/admin/oauth/access_token",
            {
                "client_id": KEY,
                "client_secret": SECRET,
                "grant_type": "refresh_token",
                "refresh_token": creds["refresh"],
            },
        )
        c.execute("UPDATE stores SET token=? WHERE shop=?", (packed(result), shop))
        return result["access_token"]


def install(shop, code):
    result = post(
        f"https://{shop_domain(shop)}/admin/oauth/access_token",
        {"client_id": KEY, "client_secret": SECRET, "code": code, "expiring": 1},
    )
    with db() as c:
        c.execute(
            "INSERT INTO stores VALUES(?,?,?) ON CONFLICT(shop) DO UPDATE SET token=excluded.token",
            (shop, packed(result), shop),
        )
    info = graphql(shop, "{shop {primaryDomain {host}}}")
    with db() as c:
        c.execute(
            "UPDATE stores SET domain=? WHERE shop=?", (info["shop"]["primaryDomain"]["host"], shop)
        )


def valid_callback(params):
    fields = dict(params)
    supplied = fields.pop("hmac", "")
    expected = hmac.new(
        SECRET.encode(), urlencode(sorted(fields.items())).encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, supplied)


def graphql(shop, query, variables=None):
    readonly = not query.lstrip().startswith("mutation")
    for attempt in range(3):
        try:
            data = post(
                f"https://{shop_domain(shop)}/admin/api/{VERSION}/graphql.json",
                {"query": query, "variables": variables or {}},
                {"X-Shopify-Access-Token": access_token(shop)},
            )
        except HTTPError as exc:
            delay = exc.headers.get("Retry-After", "")
            if not readonly or attempt == 2 or exc.code not in (429, 502, 503, 504):
                raise
            if delay.isdigit() and int(delay) > 30:
                raise ValueError("Shopify rate limit; try again later") from None
            time.sleep(int(delay) if delay.isdigit() else 2**attempt)
            continue
        errors = data.get("errors") or []
        if (
            readonly
            and attempt < 2
            and errors
            and all(e.get("extensions", {}).get("code") == "THROTTLED" for e in errors)
        ):
            time.sleep(2**attempt)
            continue
        break
    if data.get("errors"):
        raise ValueError(data["errors"][0]["message"])
    return data["data"]


def sync_assets(shop):
    if shop == "demo":
        return
    cursor = None
    items = []
    while True:
        result = graphql(
            shop,
            """query($after:String){files(first:100,after:$after,query:"media_type:IMAGE"){pageInfo{hasNextPage endCursor} nodes{... on MediaImage{id image{url} fileStatus}}}}""",
            {"after": cursor},
        )["files"]
        for node in result["nodes"]:
            if node.get("image") and node["fileStatus"] == "READY":
                url = node["image"]["url"]
                items.append((shop, node["id"], urlsplit(url).path.split("/")[-1], url))
        if not result["pageInfo"]["hasNextPage"]:
            break
        cursor = result["pageInfo"]["endCursor"]
    with db() as c:
        c.execute("DELETE FROM assets WHERE shop=?", (shop,))
        c.executemany("INSERT INTO assets VALUES(?,?,?,?)", items)


def replace_file(shop, asset, content, mime):
    extension = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/avif": ".avif",
    }.get(mime, "")
    token = secrets.token_urlsafe(36) + extension
    with db() as c:
        c.execute("DELETE FROM uploads WHERE expires<?", (time.time(),))
        c.execute(
            "INSERT INTO uploads VALUES(?,?,?,?,?)",
            (token, shop, content, mime, time.time() + 3600),
        )
    result = graphql(
        shop,
        """mutation($files:[FileUpdateInput!]!){fileUpdate(files:$files){files{id fileStatus} userErrors{message}}}""",
        {"files": [{"id": asset, "originalSource": BASE + "/transfer/" + token}]},
    )["fileUpdate"]
    if result["userErrors"]:
        raise ValueError(result["userErrors"][0]["message"])


def live_image(shop, asset):
    item = graphql(
        shop,
        "query($id:ID!){node(id:$id){... on MediaImage{fileStatus image{url} originalSource{url}}}}",
        {"id": asset},
    )["node"]
    if not item or item["fileStatus"] != "READY":
        raise ValueError("Shopify is still processing this image")
    url = (item.get("originalSource") or {}).get("url")
    if not url:
        raise ValueError("Original source unavailable; a recoverable backup is required")
    req = Request(url, headers={"Cache-Control": "no-cache"})
    with urlopen(req, timeout=25) as r:
        data = r.read(32 * 1024 * 1024 + 1)
    if len(data) > 32 * 1024 * 1024:
        raise ValueError("Image exceeds 32 MB")
    return data


def field_data(store):
    from urllib.error import HTTPError

    key = os.getenv("CRUX_API_KEY")
    if store == "demo":
        return {"message": "Field data is unavailable for the local test store."}
    if not key:
        return {"message": "Configure CRUX_API_KEY to retrieve real-user data for this storefront."}
    with db() as c:
        host = c.execute("SELECT domain FROM stores WHERE shop=?", (store,)).fetchone()[0]
    rows = []
    names = ("largest_contentful_paint", "interaction_to_next_paint", "cumulative_layout_shift")
    for factor, label in (("PHONE", "Mobile"), ("DESKTOP", "Desktop")):
        try:
            data = post(
                "https://chromeuxreport.googleapis.com/v1/records:queryRecord?"
                + urlencode({"key": key}),
                {"origin": "https://" + host, "formFactor": factor, "metrics": list(names)},
            )["record"]
        except HTTPError as e:
            if e.code == 404:
                continue
            raise ValueError("Chrome UX Report request failed (HTTP " + str(e.code) + ")") from None
        metrics = data.get("metrics", {})
        rows.append(
            dict(
                device=label,
                **{
                    short: metrics.get(name, {}).get("percentiles", {}).get("p75")
                    for short, name in zip(("lcp", "inp", "cls"), names)
                },
                period=data.get("collectionPeriod"),
            )
        )
    return (
        {"rows": rows, "origin": host}
        if rows
        else {"message": "Insufficient real-user data for this origin."}
    )
