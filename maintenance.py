"""Single-process maintenance. Retain originals while a write or restore is possible."""

import shutil
import time
from db import db, DATA


def prune():
    now = int(time.time())
    with db() as c:
        c.execute("DELETE FROM webhook_events WHERE received<?", (now - 7 * 86400,))
        c.execute("DELETE FROM oauth_states WHERE expires<=?", (now,))
        c.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        c.execute("DELETE FROM uploads WHERE expires<=?", (now,))
        c.execute(
            "DELETE FROM image_items WHERE batch IN (SELECT id FROM image_batches WHERE state IN ('preview','complete','partial') AND created<datetime('now','-30 days'))"
        )
        c.execute(
            "DELETE FROM image_batches WHERE state IN ('preview','complete','partial') AND created<datetime('now','-30 days')"
        )
        c.execute(
            "DELETE FROM changes WHERE id NOT IN (SELECT change_id FROM image_items WHERE change_id IS NOT NULL) AND status='preview' AND created < datetime('now','-1 day')"
        )
        c.execute(
            "DELETE FROM changes WHERE status='restored' AND created < datetime('now','-180 days')"
        )
        c.execute("DELETE FROM image_parameters WHERE change_id NOT IN(SELECT id FROM changes)")
        # Restored runs have no outstanding write. Keep the audit metadata and original theme.
        for row in c.execute("""SELECT id,target FROM theme_runs WHERE state='restored' AND id IN
          (SELECT run FROM theme_events GROUP BY run HAVING max(created)<datetime('now','-180 days')) LIMIT 50""").fetchall():
            c.execute("DELETE FROM theme_files WHERE run=?", (row["id"],))
            c.execute("DELETE FROM theme_checks WHERE run=?", (row["id"],))
            c.execute(
                "UPDATE theme_runs SET state='archived',evidence=NULL WHERE id=?", (row["id"],)
            )
        rows = c.execute("""SELECT id FROM scans WHERE status IN ('failed','complete','partial')
           AND started<datetime('now','-90 days') AND id NOT IN(SELECT max(id) FROM scans GROUP BY shop)
           LIMIT 50""").fetchall()
        for row in rows:
            captures = DATA / "captures" / str(row["id"])
            if captures.exists():
                shutil.rmtree(captures)
            c.execute("DELETE FROM scan_limits WHERE scan=?", (row["id"],))
            c.execute(
                "DELETE FROM retry_tasks WHERE task IN(SELECT id FROM tasks WHERE scan=?)",
                (row["id"],),
            )
            c.execute("DELETE FROM tasks WHERE scan=?", (row["id"],))
            c.execute("DELETE FROM scans WHERE id=?", (row["id"],))


def reserve_backup(c, store, size):
    images = c.execute(
        "SELECT coalesce(sum(length(old)+length(new)),0) FROM changes WHERE shop=?", (store,)
    ).fetchone()[0]
    themes = c.execute(
        """SELECT coalesce(sum(length(CAST(original AS BLOB))+length(CAST(candidate AS BLOB))),0)
      FROM theme_files JOIN theme_runs ON theme_files.run=theme_runs.id WHERE theme_runs.shop=?""",
        (store,),
    ).fetchone()[0]
    if images + themes + size > 1024**3:
        raise ValueError(
            "The store's 1 GiB backup budget is full. Existing recovery copies are preserved."
        )
