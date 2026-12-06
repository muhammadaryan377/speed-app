import os
import sqlite3
from pathlib import Path
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("SPEED_DATA", ROOT / "data"))
DATA.mkdir(exist_ok=True, parents=True)


@contextmanager
def db():
    con = sqlite3.connect(DATA / "speed.sqlite", timeout=30)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def setup():
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS sequences(name TEXT PRIMARY KEY,value INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS stores(shop TEXT PRIMARY KEY,token TEXT,domain TEXT);
        CREATE TABLE IF NOT EXISTS oauth_states(id TEXT PRIMARY KEY,shop TEXT NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,shop TEXT,expires INTEGER);
        CREATE TABLE IF NOT EXISTS schedules(shop TEXT PRIMARY KEY,hours INTEGER,next_at INTEGER);
        CREATE TABLE IF NOT EXISTS scans(id INTEGER PRIMARY KEY,shop TEXT,started TEXT DEFAULT CURRENT_TIMESTAMP,status TEXT,error TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS scan_scopes(shop TEXT PRIMARY KEY,prefix TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS scan_skips(scan INTEGER,page_key TEXT,reason TEXT,PRIMARY KEY(scan,page_key));
        CREATE TABLE IF NOT EXISTS coverage_tracking(scan INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS targeted_retries(scan INTEGER PRIMARY KEY);
        CREATE TRIGGER IF NOT EXISTS remove_scan_extras AFTER DELETE ON scans BEGIN
          DELETE FROM coverage_tracking WHERE scan=OLD.id;
          DELETE FROM scan_skips WHERE scan=OLD.id;
          DELETE FROM targeted_retries WHERE scan=OLD.id;
        END;
        CREATE TABLE IF NOT EXISTS scan_limits(scan INTEGER PRIMARY KEY,prefix TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS retry_tasks(task INTEGER PRIMARY KEY,attempts INTEGER NOT NULL,after INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS webhook_events(shop TEXT,id TEXT,received INTEGER,PRIMARY KEY(shop,id));
        CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,scan INTEGER,url TEXT,device TEXT,status TEXT DEFAULT 'queued',result TEXT,error TEXT,UNIQUE(scan,url,device));
        CREATE TABLE IF NOT EXISTS assets(shop TEXT,id TEXT,name TEXT,url TEXT,PRIMARY KEY(shop,id));
        CREATE TABLE IF NOT EXISTS image_parameters(change_id INTEGER PRIMARY KEY,width INTEGER,quality INTEGER,format TEXT);
        CREATE TABLE IF NOT EXISTS changes(id INTEGER PRIMARY KEY,shop TEXT,asset TEXT,name TEXT,old BLOB,new BLOB,mime TEXT,status TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP,old_hash TEXT,new_hash TEXT,kind TEXT DEFAULT 'image');
        CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,shop TEXT,data BLOB,mime TEXT,expires INTEGER);
        CREATE TABLE IF NOT EXISTS image_batches(id TEXT PRIMARY KEY,shop TEXT NOT NULL,params TEXT NOT NULL,state TEXT NOT NULL,created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS image_items(batch TEXT NOT NULL,asset TEXT NOT NULL,state TEXT NOT NULL,change_id INTEGER,details TEXT,error TEXT,PRIMARY KEY(batch,asset));
        CREATE INDEX IF NOT EXISTS image_batches_work ON image_batches(state,created);
        CREATE TABLE IF NOT EXISTS theme_runs(
          id TEXT PRIMARY KEY, shop TEXT NOT NULL, source TEXT NOT NULL, target TEXT,
          name TEXT NOT NULL, state TEXT NOT NULL, evidence TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(shop,target));
        CREATE TABLE IF NOT EXISTS theme_files(
          run TEXT NOT NULL, name TEXT NOT NULL, original TEXT NOT NULL, candidate TEXT NOT NULL,
          old_hash TEXT NOT NULL, new_hash TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(run,name));
        CREATE TABLE IF NOT EXISTS theme_publications(run TEXT PRIMARY KEY,previous TEXT NOT NULL,name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS theme_checks(run TEXT NOT NULL,path TEXT NOT NULL,device TEXT NOT NULL,side TEXT NOT NULL,
          status TEXT NOT NULL,metrics TEXT,error TEXT,PRIMARY KEY(run,path,device,side));
        CREATE TABLE IF NOT EXISTS theme_events(
          id INTEGER PRIMARY KEY, run TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
          created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS demo_theme_assets(theme TEXT,name TEXT,body TEXT,PRIMARY KEY(theme,name));
        CREATE INDEX IF NOT EXISTS theme_runs_store ON theme_runs(shop,created);
        CREATE INDEX IF NOT EXISTS theme_events_run ON theme_events(run,id);
        CREATE INDEX IF NOT EXISTS tasks_by_scan ON tasks(scan,status);
        CREATE INDEX IF NOT EXISTS changes_store_state ON changes(shop,status);
        CREATE INDEX IF NOT EXISTS retry_due ON retry_tasks(after);
        CREATE INDEX IF NOT EXISTS scans_by_shop ON scans(shop,id);
        """)
        c.execute("INSERT OR IGNORE INTO stores VALUES('demo','','')")


def next_id(c, table):
    """Allocate a monotonic ID in the caller's write transaction, including legacy rows."""
    if table not in ("scans", "changes"):
        raise ValueError("Unknown sequence")
    return c.execute(
        f"""INSERT INTO sequences VALUES(?,(SELECT coalesce(max(id),0)+1 FROM {table}))
        ON CONFLICT(name) DO UPDATE SET value=max(value+1,excluded.value) RETURNING value""",
        (table,),
    ).fetchone()[0]
