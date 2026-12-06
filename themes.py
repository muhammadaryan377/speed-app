"""Durable, merchant-approved changes on an app-created unpublished theme."""

import difflib
import hashlib
import json
import os
import re
import statistics
import secrets
import subprocess
import threading
from urllib.parse import urlencode, urlsplit, parse_qsl, urlunsplit
from playwright.sync_api import sync_playwright
import fixture
import scanner
import maintenance
import shop
from db import ROOT, db

LOCK = threading.RLock()
LIVE = "gid://shopify/OnlineStoreTheme/1"
FILE_LIMIT = 512_000


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def themes(store):
    if store == "demo":
        return [{"id": LIVE, "name": "Fieldwork", "role": "MAIN"}]
    if os.getenv("ENABLE_THEME_WRITES") != "1":
        raise ValueError(
            "Theme workflow requires Shopify theme permissions and ENABLE_THEME_WRITES=1."
        )
    rows, cursor = [], None
    while True:
        page = shop.graphql(
            store,
            """query($after:String){themes(first:50,after:$after){
          nodes{id name role} pageInfo{hasNextPage endCursor}}}""",
            {"after": cursor},
        )["themes"]
        rows.extend(page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            return rows
        cursor = page["pageInfo"]["endCursor"]


def detail(store, run):
    with db() as c:
        row = c.execute("SELECT * FROM theme_runs WHERE id=? AND shop=?", (run, store)).fetchone()
    if not row:
        raise ValueError("Theme workspace unavailable")
    return dict(row)


def event(run, action, detail=""):
    with db() as c:
        c.execute(
            "INSERT INTO theme_events(run,action,detail) VALUES(?,?,?)", (run, action, detail)
        )


def state(run, value):
    with db() as c:
        c.execute("UPDATE theme_runs SET state=? WHERE id=?", (value, run))
        c.execute("INSERT INTO theme_events(run,action,detail) VALUES(?,?,?)", (run, value, ""))


class RejectedWrite(ValueError):
    """Shopify explicitly rejected this mutation."""


def mutate(store, query, variables, field):
    response = shop.graphql(store, query, variables)[field]
    if response["userErrors"]:
        raise RejectedWrite("; ".join(e["message"] for e in response["userErrors"]))
    return response


def duplicate(store, source, key):
    if not re.fullmatch("[a-zA-Z0-9-]{16,64}", key):
        raise ValueError("Invalid request identifier")
    with LOCK:
        available = themes(store)
        with db() as c:
            prior = c.execute("SELECT * FROM theme_runs WHERE id=?", (key,)).fetchone()
            if prior and (prior["shop"] != store or prior["source"] != source):
                raise ValueError("Request identifier conflict")
            if prior and prior["target"]:
                return key
            if not any(t["id"] == source for t in available):
                raise ValueError("Select an existing theme")
            name = prior["name"] if prior else "Speed App " + secrets.token_hex(8)
            c.execute(
                "INSERT OR IGNORE INTO theme_runs(id,shop,source,name,state) VALUES(?,?,?,?,'duplicating')",
                (key, store, source, name),
            )
        if store == "demo":
            target = "demo-" + key
            with db() as c:
                c.executemany(
                    "INSERT OR IGNORE INTO demo_theme_assets VALUES(?,?,?)",
                    (
                        (target, "assets/" + n, (fixture.DATA / n).read_text())
                        for n in fixture.FILES
                    ),
                )
        elif prior:
            matches = [t for t in available if t["name"] == name and t["role"] == "UNPUBLISHED"]
            if len(matches) != 1:
                raise ValueError(
                    "Duplicate creation is unconfirmed. Check this workspace again after Shopify finishes."
                )
            target = matches[0]["id"]
        else:
            result = mutate(
                store,
                """mutation($id:ID!,$name:String!){themeDuplicate(id:$id,name:$name){
              newTheme{id role} userErrors{message}}}""",
                {"id": source, "name": name},
                "themeDuplicate",
            )
            target = (result.get("newTheme") or {}).get("id")
        if not target or target == source:
            raise ValueError("Shopify has not confirmed a distinct duplicate")
        with db() as c:
            c.execute("UPDATE theme_runs SET target=?,state='draft' WHERE id=?", (target, key))
        event(key, "duplicate verified", target)
        return key


def guard(store, row):
    if not row["target"] or row["source"] == row["target"]:
        raise ValueError("A distinct duplicate is required")
    if store != "demo":
        if os.getenv("ENABLE_THEME_WRITES") != "1":
            raise ValueError("Theme writes are disabled")
        role = shop.graphql(store, "query($id:ID!){theme(id:$id){id role}}", {"id": row["target"]})[
            "theme"
        ]
        if not role or role["role"] != "UNPUBLISHED":
            raise ValueError("Only the unpublished duplicate can be changed")


def files(store, row, filename=None):
    target = row["target"]
    if store == "demo":
        with db() as c:
            return {
                r["name"]: r["body"]
                for r in c.execute("SELECT * FROM demo_theme_assets WHERE theme=?", (target,))
                if not filename or r["name"] == filename
            }
    if filename:
        result = shop.graphql(
            store,
            """query($id:ID!,$names:[String!]!){theme(id:$id){
          files(filenames:$names){nodes{filename body{... on OnlineStoreThemeFileBodyText{content}}}}}}""",
            {"id": target, "names": [filename]},
        )["theme"]["files"]["nodes"]
        return {f["filename"]: f["body"]["content"] for f in result if "content" in f["body"]}
    names, cursor = {}, None
    while True:
        page = shop.graphql(
            store,
            """query($id:ID!,$after:String){theme(id:$id){files(first:100,after:$after){
        nodes{filename size} pageInfo{hasNextPage endCursor}}}}""",
            {"id": target, "after": cursor},
        )["theme"]["files"]
        for f in page["nodes"]:
            if int(f["size"]) <= FILE_LIMIT:
                names[f["filename"]] = None
        if not page["pageInfo"]["hasNextPage"]:
            return names
        cursor = page["pageInfo"]["endCursor"]


def eligible(name):
    if re.fullmatch(r"layout/[\w.-]+\.liquid", name):
        return True
    return bool(re.fullmatch(r"assets/[\w.-]+\.(?:css|js)", name)) and ".min." not in name


def candidates(store, run):
    row = detail(store, run)
    guard(store, row)
    return sorted(n for n in files(store, row) if eligible(n))


def plan(store, run, selection):
    if (
        not isinstance(selection, list)
        or not 1 <= len(selection) <= 12
        or any(not isinstance(n, str) or not eligible(n) for n in selection)
    ):
        raise ValueError("Select one to twelve supported theme files")
    with LOCK:
        row = detail(store, run)
        guard(store, row)
        if row["state"] not in ("draft", "preview"):
            raise ValueError("This batch already has a recorded decision")
        items = []
        for n in sorted(set(selection)):
            original = files(store, row, n).get(n)
            if not original or len(original.encode()) > FILE_LIMIT:
                raise ValueError("Asset unavailable or exceeds preview size limit: " + n)
            result = subprocess.run(
                ["node", str(ROOT / "theme-transform.mjs")],
                input=json.dumps({"filename": n, "source": original}),
                text=True,
                capture_output=True,
                timeout=15,
            )
            if result.returncode:
                raise ValueError("Could not safely parse " + n)
            candidate = result.stdout
            if not candidate or len(candidate.encode()) >= len(original.encode()):
                raise ValueError(
                    "No source byte savings for " + n + "; remove it from the selection"
                )
            items.append(
                (run, n, original, candidate, digest(original), digest(candidate), "ready")
            )
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM theme_files WHERE run=?", (run,))
            maintenance.reserve_backup(
                c, store, sum(len(item[2].encode()) + len(item[3].encode()) for item in items)
            )
            c.executemany("INSERT INTO theme_files VALUES(?,?,?,?,?,?,?)", items)
            c.execute("UPDATE theme_runs SET state='preview',evidence=NULL WHERE id=?", (run,))
        event(run, "preview saved", ", ".join(sorted(set(selection))))


def put(store, row, name, content):
    guard(store, row)
    if store == "demo":
        with db() as c:
            c.execute(
                "UPDATE demo_theme_assets SET body=? WHERE theme=? AND name=?",
                (content, row["target"], name),
            )
    else:
        mutate(
            store,
            """mutation($theme:ID!,$files:[OnlineStoreThemeFilesUpsertFileInput!]!){
          themeFilesUpsert(themeId:$theme,files:$files){upsertedThemeFiles{filename} userErrors{message}}}""",
            {
                "theme": row["target"],
                "files": [{"filename": name, "body": {"type": "TEXT", "value": content}}],
            },
            "themeFilesUpsert",
        )


def verdicts(evidence):
    pairs = {}
    for result in evidence or []:
        pairs.setdefault((result["device"], result["path"]), {})[result["theme"]] = result
    rows = []
    for (device, path), pair in sorted(pairs.items()):
        for metric, floor in (("lcp", 100), ("cls", 0.01), ("bytes", 0)):
            ranges = []
            for side in ("original", "optimized"):
                entry = pair.get(side, {})
                samples = entry.get("metrics", {}).get("samples", [])
                values = [s.get(metric) for s in samples]
                if (
                    not entry.get("error")
                    and len(values) >= 3
                    and all(isinstance(v, (int, float)) for v in values)
                ):
                    ranges.append((min(values), statistics.median(values), max(values)))
            before = after = None
            label = "Insufficient evidence"
            if len(ranges) == 2:
                (low, before, high), (new_low, after, new_high) = ranges
                if low - new_high > floor:
                    label = "Improved"
                elif new_low - high > floor:
                    label = "Worse"
                elif max(high, new_high) - min(low, new_low) <= floor:
                    label = "No material change"
                else:
                    label = "Too variable to call"
            rows.append(
                dict(
                    device=device,
                    path=path,
                    metric=metric,
                    before=before,
                    after=after,
                    verdict=label,
                )
            )
    return rows


def snapshot(store, run):
    row = detail(store, run)
    with db() as c:
        selected = c.execute(
            "SELECT * FROM theme_files WHERE run=? ORDER BY name", (run,)
        ).fetchall()
        previous = c.execute(
            "SELECT previous,name FROM theme_publications WHERE run=?", (run,)
        ).fetchone()
        coverage = dict(
            c.execute(
                "SELECT count(*) total,count(CASE WHEN status='complete' THEN 1 END) done,count(CASE WHEN status='failed' THEN 1 END) failed FROM theme_checks WHERE run=?",
                (run,),
            ).fetchone()
        )
        events = [
            dict(e)
            for e in c.execute(
                "SELECT action,detail,created FROM theme_events WHERE run=? ORDER BY id DESC",
                (run,),
            )
        ]
    token = digest(json.dumps([(f["name"], f["old_hash"], f["new_hash"]) for f in selected]))
    items = [
        {
            "name": f["name"],
            "state": f["state"],
            "originalBytes": len(f["original"].encode()),
            "approvedBytes": len(f["candidate"].encode()),
            "saved": len(f["original"].encode()) - len(f["candidate"].encode()),
            "diff": "".join(
                difflib.unified_diff(
                    f["original"].splitlines(True),
                    f["candidate"].splitlines(True),
                    fromfile="original",
                    tofile="optimized",
                )
            ),
        }
        for f in selected
    ]
    return {
        **row,
        "coverage": coverage,
        "verdicts": verdicts(json.loads(row["evidence"] or "null")),
        "previous": dict(previous) if previous else None,
        "evidence": json.loads(row["evidence"] or "null"),
        "approval": token,
        "files": items,
        "events": events,
    }


def check_changes(store, run):
    """Observe an interrupted write without submitting or replaying any mutation."""
    with LOCK:
        row = detail(store, run)
        if row["state"] not in ("applying", "restoring"):
            raise ValueError("No interrupted batch to check.")
        guard(store, row)
        with db() as c:
            batch = c.execute(
                "SELECT * FROM theme_files WHERE run=? ORDER BY name", (run,)
            ).fetchall()
        goal = "applied" if row["state"] == "applying" else "restored"
        observed = {}
        resolved = []
        for f in batch:
            if digest(f["original"]) != f["old_hash"] or digest(f["candidate"]) != f["new_hash"]:
                raise ValueError("Backup integrity check failed")
            current = files(store, row, f["name"]).get(f["name"])
            actual = digest(current) if current is not None else None
            if actual == f["new_hash"]:
                version = "Approved version"
                matches = goal == "applied"
            elif actual == f["old_hash"]:
                version = "Original version"
                matches = goal == "restored"
            else:
                observed[f["name"]] = (
                    "Conflict · file changed or missing. Merchant edits preserved."
                )
                continue
            # An opposite-direction request could still complete after this read.
            pending_opposite = (goal, f["state"]) in (
                ("restored", "sending"),
                ("applied", "undoing"),
            )
            if matches and not pending_opposite:
                resolved.append(f["name"])
                observed[f["name"]] = version + " verified"
            elif f["state"] in ("sending", "undoing"):
                observed[f["name"]] = (
                    version + " visible · request unresolved. Check again before retrying."
                )
            else:
                observed[f["name"]] = version + " verified · awaiting batch completion"
        with db() as c:
            c.executemany(
                "UPDATE theme_files SET state=? WHERE run=? AND name=?",
                ((goal, run, name) for name in resolved),
            )
            if batch and len(resolved) == len(batch):
                c.execute("UPDATE theme_runs SET state=? WHERE id=?", (goal, run))
            c.execute(
                "INSERT INTO theme_events(run,action,detail) VALUES(?,?,?)",
                (run, "Change status checked", "; ".join(f"{k}: {v}" for k, v in observed.items())),
            )
        return {**snapshot(store, run), "observations": observed}


def execute(store, run, approval, undo=False):
    with LOCK:
        row = detail(store, run)
        view = snapshot(store, run)
        if not view["files"] or approval != view["approval"]:
            raise ValueError("Preview changed. Review this exact batch first.")
        allowed = (
            (
                "applied",
                "validated",
                "validation_failed",
                "applying",
                "restoring",
                "restored",
                "reverted",
            )
            if undo
            else ("preview", "applying", "applied")
        )
        if row["state"] not in allowed:
            raise ValueError("Current workspace state does not allow this action")
        guard(store, row)
        desired = "restored" if undo else "applied"
        if row["state"] == desired:
            return
        state(run, "restoring" if undo else "applying")
        with db() as c:
            rows = c.execute(
                "SELECT * FROM theme_files WHERE run=? ORDER BY name", (run,)
            ).fetchall()
        for f in rows:
            before, after = (
                (f["candidate"], f["original"]) if undo else (f["original"], f["candidate"])
            )
            if digest(f["original"]) != f["old_hash"] or digest(f["candidate"]) != f["new_hash"]:
                raise ValueError("Backup integrity check failed")
            current = files(store, row, f["name"]).get(f["name"])
            if undo and f["state"] == "sending" and current == f["original"]:
                raise ValueError(
                    "Cannot roll back an unresolved in-flight write; reconcile the approved batch first."
                )
            if current != after:
                if current != before:
                    event(run, "conflict", f["name"])
                    raise ValueError("External edit detected in " + f["name"])
                if f["state"] in ("sending", "undoing"):
                    raise ValueError(
                        "Earlier write is awaiting read-back. Refresh the batch after Shopify finishes."
                    )
                with db() as c:
                    c.execute(
                        "UPDATE theme_files SET state=? WHERE run=? AND name=?",
                        ("undoing" if undo else "sending", run, f["name"]),
                    )
                event(run, "restore requested" if undo else "write approved", f["name"])
                try:
                    put(store, row, f["name"], after)
                except RejectedWrite:
                    with db() as c:
                        c.execute(
                            "UPDATE theme_files SET state=? WHERE run=? AND name=?",
                            (f["state"], run, f["name"]),
                        )
                    event(run, "Shopify rejected change", f["name"])
                    raise
            if files(store, row, f["name"]).get(f["name"]) != after:
                raise ValueError("Write pending verification: " + f["name"])
            with db() as c:
                c.execute(
                    "UPDATE theme_files SET state=? WHERE run=? AND name=?",
                    (desired, run, f["name"]),
                )
        state(run, desired)


def preview_url(store, theme, path="/"):
    u = urlsplit(path)
    params = [(k, v) for k, v in parse_qsl(u.query) if k != "preview_theme_id"]
    params.append(("preview_theme_id", theme.rsplit("/", 1)[-1]))
    return scanner.base_url(store) + urlunsplit(("", "", u.path, urlencode(params), ""))


def queue_checks(store, run):
    with LOCK:
        row = detail(store, run)
        guard(store, row)
        if row["state"] == "validating":
            return
        if row["state"] not in ("applied", "validation_failed", "validated"):
            raise ValueError("Apply the approved changes before validation")
        with db() as c:
            scan = c.execute(
                "SELECT id,status FROM scans WHERE shop=? ORDER BY id DESC LIMIT 1", (store,)
            ).fetchone()
            if not scan or scan["status"] != "complete":
                raise ValueError(
                    "Complete a storefront scan first to establish validation coverage"
                )
            pages = c.execute(
                "SELECT DISTINCT url FROM tasks WHERE scan=? AND status='complete'", (scan["id"],)
            ).fetchall()
            if not pages:
                raise ValueError("No measured pages in the latest scan")
            c.execute("DELETE FROM theme_checks WHERE run=?", (run,))
            for page in pages:
                u = urlsplit(page["url"])
                path = u.path.removeprefix("/fixture") if store == "demo" else u.path
                path = urlunsplit(("", "", path or "/", u.query, ""))
                c.executemany(
                    "INSERT INTO theme_checks(run,path,device,side,status) VALUES(?,?,?,?,'queued')",
                    ((run, path, d, k) for d in scanner.DEVICES for k in ("source", "target")),
                )
            c.execute("UPDATE theme_runs SET state='validating',evidence=NULL WHERE id=?", (run,))
        event(run, "validation queued", str(scan["id"]))
        scanner.EVENT.set()


def process_checks(store, run):
    row = detail(store, run)
    guard(store, row)
    with sync_playwright() as p:
        opts = (
            {}
            if store == "demo"
            else {"proxy": {"server": f"http://127.0.0.1:{scanner.PROXY}", "bypass": "<-loopback>"}}
        )
        browser = p.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"), chromium_sandbox=store != "demo", **opts
        )
        try:
            while True:
                with db() as c:
                    check = c.execute(
                        "SELECT path,device,side FROM theme_checks WHERE run=? AND status='queued' LIMIT 1",
                        (run,),
                    ).fetchone()
                if not check:
                    break
                path, device, side = check
                key = row[side]
                try:
                    samples = []
                    controls = None
                    for _ in range(3):
                        result = scanner.scan_page(
                            browser,
                            preview_url(store, key, path),
                            device,
                            scanner.base_url(store),
                            expected_theme=key.rsplit("/", 1)[-1],
                        )
                        if controls is not None and controls != result["controls"]:
                            raise ValueError(
                                "Interactive controls varied between repeated measurements"
                            )
                        controls = result["controls"]
                        sample = result["metrics"]
                        sample["observedBlocking"] = sample.pop("tbt")
                        samples.append(sample)
                    metrics = {
                        k: statistics.median([m[k] for m in samples])
                        if all(isinstance(m.get(k), (int, float)) for m in samples)
                        else None
                        for k in samples[0]
                    }
                    metrics.update(samples=samples, controls=controls)
                    status, error = "complete", ""
                except Exception as exc:
                    metrics, status, error = {}, "failed", str(exc)[:180]
                with db() as c:
                    c.execute(
                        "UPDATE theme_checks SET status=?,metrics=?,error=? WHERE run=? AND path=? AND device=? AND side=?",
                        (status, json.dumps(metrics), error, run, path, device, side),
                    )
        finally:
            browser.close()
    with db() as c:
        checks = c.execute("SELECT * FROM theme_checks WHERE run=?", (run,)).fetchall()
        results = [
            {
                "path": t["path"],
                "theme": "original" if t["side"] == "source" else "optimized",
                "device": t["device"],
                "metrics": json.loads(t["metrics"] or "{}"),
                "error": t["error"],
            }
            for t in checks
        ]
        valid = bool(checks) and all(t["status"] == "complete" for t in checks)
        baselines = {
            (r["path"], r["device"]): r["metrics"].get("controls")
            for r in results
            if r["theme"] == "original"
        }
        for r in results:
            if r["theme"] == "optimized" and r["metrics"].get("controls") != baselines.get(
                (r["path"], r["device"])
            ):
                valid = False
                r["error"] = "Interactive controls changed between the two previews"
        if valid:
            guard(store, row)
        c.execute(
            "UPDATE theme_runs SET state=?,evidence=? WHERE id=?",
            ("validated" if valid else "validation_failed", json.dumps(results), run),
        )
    event(run, "preview checks complete", str(len(checks)))


def publish(store, run, confirmation):
    with LOCK:
        row = detail(store, run)
        if store == "demo":
            raise ValueError("Publishing is available on a connected Shopify store")
        if confirmation != row["name"] or row["state"] not in ("validated", "publishing"):
            raise ValueError("Validate the duplicate and confirm its exact name first")
        role = shop.graphql(store, "query($id:ID!){theme(id:$id){role}}", {"id": row["target"]})[
            "theme"
        ]
        if row["state"] == "publishing":
            if role and role["role"] == "MAIN":
                state(run, "published")
                return
            raise ValueError(
                "Publication still awaiting Shopify confirmation. Check the current role before another operation."
            )
        guard(store, row)
        with db() as c:
            rows = c.execute("SELECT name,new_hash FROM theme_files WHERE run=?", (run,)).fetchall()
        for f in rows:
            body = files(store, row, f["name"]).get(f["name"])
            if body is None or digest(body) != f["new_hash"]:
                raise ValueError("Duplicate changed after validation")
        live = [t for t in themes(store) if t["role"] == "MAIN"]
        if len(live) != 1 or live[0]["id"] == row["target"]:
            raise ValueError("Cannot identify the previous live theme for recovery")
        with db() as c:
            c.execute(
                "INSERT OR REPLACE INTO theme_publications VALUES(?,?,?)",
                (run, live[0]["id"], live[0]["name"]),
            )
        state(run, "publishing")
        try:
            mutate(
                store,
                "mutation($id:ID!){themePublish(id:$id){theme{id role} userErrors{message}}}",
                {"id": row["target"]},
                "themePublish",
            )
        except RejectedWrite:
            state(run, "validated")
            raise
        role = shop.graphql(store, "query($id:ID!){theme(id:$id){role}}", {"id": row["target"]})[
            "theme"
        ]
        if not role or role["role"] != "MAIN":
            raise ValueError("Publication pending confirmation")
        state(run, "published")


def revert_publication(store, run, confirmation):
    with LOCK:
        row = detail(store, run)
        with db() as c:
            previous = c.execute("SELECT * FROM theme_publications WHERE run=?", (run,)).fetchone()
        if (
            not previous
            or confirmation != previous["name"]
            or row["state"] not in ("published", "reverting")
        ):
            raise ValueError("Confirm the saved previous live theme first")
        catalog = {t["id"]: t for t in themes(store)}
        prior = catalog.get(previous["previous"])
        current = catalog.get(row["target"])
        if row["state"] == "reverting":
            if prior and prior["role"] == "MAIN":
                state(run, "reverted")
                return
            raise ValueError("Switch is pending Shopify confirmation")
        if not prior or prior["role"] != "UNPUBLISHED" or not current or current["role"] != "MAIN":
            raise ValueError("Live theme changed since publication. Review Shopify Themes first.")
        state(run, "reverting")
        try:
            mutate(
                store,
                "mutation($id:ID!){themePublish(id:$id){theme{id role} userErrors{message}}}",
                {"id": prior["id"]},
                "themePublish",
            )
        except RejectedWrite:
            state(run, "published")
            raise
        actual = shop.graphql(store, "query($id:ID!){theme(id:$id){role}}", {"id": prior["id"]})[
            "theme"
        ]
        if not actual or actual["role"] != "MAIN":
            raise ValueError("Switch is pending Shopify confirmation")
        state(run, "reverted")
