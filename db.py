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
        CREATE TABLE IF NOT EXISTS stores(shop TEXT PRIMARY KEY,token TEXT,domain TEXT);
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,shop TEXT,expires INTEGER);
        CREATE TABLE IF NOT EXISTS schedules(shop TEXT PRIMARY KEY,hours INTEGER,next_at INTEGER);
        CREATE TABLE IF NOT EXISTS scans(id INTEGER PRIMARY KEY,shop TEXT,started TEXT DEFAULT CURRENT_TIMESTAMP,status TEXT,error TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,scan INTEGER,url TEXT,device TEXT,status TEXT DEFAULT 'queued',result TEXT,error TEXT,UNIQUE(scan,url,device));
        CREATE TABLE IF NOT EXISTS assets(shop TEXT,id TEXT,name TEXT,url TEXT,PRIMARY KEY(shop,id));
        CREATE TABLE IF NOT EXISTS changes(id INTEGER PRIMARY KEY,shop TEXT,asset TEXT,name TEXT,old BLOB,new BLOB,mime TEXT,status TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP,old_hash TEXT,new_hash TEXT,kind TEXT DEFAULT 'image');
        CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,shop TEXT,data BLOB,mime TEXT,expires INTEGER);
        CREATE INDEX IF NOT EXISTS tasks_by_scan ON tasks(scan,status);
        CREATE INDEX IF NOT EXISTS scans_by_shop ON scans(shop,id);
        """)
        c.execute("INSERT OR IGNORE INTO stores VALUES('demo','','')")
