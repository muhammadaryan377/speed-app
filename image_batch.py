"""Persist exactly which image previews were approved, including partial outcomes."""

import hashlib
import json
import re
from db import db
import optimize


def create(store, key, assets, width, quality):
    if not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9-]{16,64}", key):
        raise ValueError("Invalid image batch identifier")
    if (
        not isinstance(assets, list)
        or not 1 <= len(assets) <= 12
        or not all(isinstance(n, str) for n in assets)
    ):
        raise ValueError("Select one to twelve images")
    if not 1 <= width <= 16000 or not 1 <= quality <= 100:
        raise ValueError("Invalid quality or width")
    names = sorted(set(assets))
    params = json.dumps([names, width, quality])
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        prior = c.execute("SELECT * FROM image_batches WHERE id=?", (key,)).fetchone()
        if prior:
            if prior["shop"] != store or prior["params"] != params:
                raise ValueError("Batch request conflict")
            return key
        for asset in names:
            if not c.execute(
                "SELECT 1 FROM assets WHERE shop=? AND id=?", (store, asset)
            ).fetchone():
                raise ValueError("Refresh the image inventory and select known assets")
        c.execute(
            "INSERT INTO image_batches(id,shop,params,state) VALUES(?,?,?,'preparing')",
            (key, store, params),
        )
        c.executemany(
            "INSERT INTO image_items(batch,asset,state) VALUES(?,?,'pending')",
            ((key, n) for n in names),
        )
    return key


def view(store, key):
    with db() as c:
        row = c.execute(
            "SELECT id,state FROM image_batches WHERE shop=? AND id=?", (store, key)
        ).fetchone()
        if not row:
            raise ValueError("Unknown image batch")
        items = [
            dict(r)
            for r in c.execute(
                """SELECT i.*,a.name,ch.status AS change_state FROM image_items i LEFT JOIN changes ch ON ch.id=i.change_id LEFT JOIN assets a
         ON a.shop=? AND a.id=i.asset WHERE batch=? ORDER BY asset""",
                (store, key),
            )
        ]
    for i in items:
        if i["change_state"] == "restored":
            i["state"] = "restored"
        i["details"] = json.loads(i["details"] or "{}")
    ids = [i["change_id"] for i in items if i["change_id"]]
    return {
        **dict(row),
        "items": items,
        "approval": hashlib.sha256(json.dumps(ids).encode()).hexdigest(),
    }


def approve(store, key, token):
    with optimize.LOCK:
        v = view(store, key)
        if token != v["approval"]:
            raise ValueError("Review the current image previews")
        if v["state"] in ("applying", "complete", "partial"):
            return
        if v["state"] != "preview" or not any(i["state"] == "ready" for i in v["items"]):
            raise ValueError("No image previews ready")
        with db() as c:
            c.execute("UPDATE image_batches SET state='applying' WHERE id=?", (key,))


def process(store, key):
    with optimize.LOCK:
        v = view(store, key)
        with db() as c:
            params = json.loads(
                c.execute("SELECT params FROM image_batches WHERE id=?", (key,)).fetchone()[0]
            )
        for i in v["items"]:
            ident = i["change_id"]
            try:
                if v["state"] == "preparing" and i["state"] == "pending":
                    p = optimize.preview(store, i["asset"], params[1], params[2], "original")
                    details = {k: p[k] for k in ("oldBytes", "newBytes", "oldSize", "newSize")}
                    with db() as c:
                        c.execute(
                            "UPDATE image_items SET state='ready',change_id=?,details=? WHERE batch=? AND asset=?",
                            (p["id"], json.dumps(details), key, i["asset"]),
                        )
                elif v["state"] == "applying" and i["state"] in ("ready", "processing"):
                    with db() as c:
                        status = c.execute(
                            "SELECT status FROM changes WHERE id=? AND shop=?", (ident, store)
                        ).fetchone()[0]
                    if status == "preview":
                        optimize.change(store, ident)
                    elif status == "applying":
                        optimize.reconcile(store)
                    with db() as c:
                        status = c.execute(
                            "SELECT status FROM changes WHERE id=?", (ident,)
                        ).fetchone()[0]
                        c.execute(
                            "UPDATE image_items SET state=? WHERE batch=? AND asset=?",
                            ("optimized" if status == "applied" else "processing", key, i["asset"]),
                        )
            except Exception as exc:
                message = str(exc)[:200]
                status = (
                    "skipped"
                    if "saves no bytes" in message
                    else "unsupported"
                    if "supported" in message
                    else "failed"
                )
                if message.startswith("Already optimized"):
                    status = "already optimized"
                with db() as c:
                    c.execute(
                        "UPDATE image_items SET state=?,error=? WHERE batch=? AND asset=?",
                        (status, message, key, i["asset"]),
                    )
        items = view(store, key)["items"]
        statuses = {i["state"] for i in items}
        if v["state"] == "preparing":
            done = "preview" if "ready" in statuses else "partial"
        elif "processing" in statuses:
            done = "verifying"
        else:
            done = "complete" if statuses == {"optimized"} else "partial"
        with db() as c:
            c.execute("UPDATE image_batches SET state=? WHERE id=?", (done, key))
