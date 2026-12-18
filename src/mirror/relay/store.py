"""Private, transactional relay state. No native chat history is copied here."""

import contextlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path


def uid():
    return str(uuid.uuid4())


def state_path():
    base = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser()
    return Path(os.environ.get("MIRROR_CHAT_HOME", str(base / "mirror-chat"))).expanduser()


class RelayError(Exception):
    pass


class Store:
    def __init__(self, root=None):
        self.root = Path(root or state_path()).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        for name in ("artifacts", "channels", "launches", "logs", "trash", "backups", "drafts"):
            (self.root / name).mkdir(exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.root / "state.sqlite", timeout=15, isolation_level=None)
        (self.root / "state.sqlite").chmod(0o600)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS records (
                kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(kind,id));
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, discussion TEXT,
                type TEXT NOT NULL, time REAL NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS actions (
                id TEXT PRIMARY KEY, discussion TEXT NOT NULL,
                idem TEXT NOT NULL, fingerprint TEXT NOT NULL, data TEXT NOT NULL,
                UNIQUE(discussion,idem));
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, discussion TEXT NOT NULL, data TEXT NOT NULL);
        """)

    def close(self):
        self.db.close()

    @contextlib.contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def put(self, kind, key, data):
        self.db.execute(
            "INSERT OR REPLACE INTO records VALUES (?,?,?)", (kind, key, json.dumps(data))
        )

    def get(self, kind, key):
        row = self.db.execute(
            "SELECT data FROM records WHERE kind=? AND id=?", (kind, key)
        ).fetchone()
        if not row:
            raise RelayError(f"Unknown {kind}: {key}")
        return json.loads(row[0])

    def all(self, kind):
        return [
            json.loads(r[0])
            for r in self.db.execute("SELECT data FROM records WHERE kind=?", (kind,))
        ]

    def discussion(self, name):
        found = [d for d in self.all("discussion") if name in (d["id"], d["name"])]
        if len(found) != 1:
            raise RelayError(f"Discussion must resolve uniquely: {name}")
        return found[0]

    def event(self, discussion, kind, **data):
        self.db.execute(
            "INSERT INTO events(discussion,type,time,data) VALUES (?,?,?,?)",
            (discussion, kind, time.time(), json.dumps(data)),
        )

    def events(self, discussion):
        return [
            dict(r) | {"data": json.loads(r["data"])}
            for r in self.db.execute(
                "SELECT * FROM events WHERE discussion=? ORDER BY seq", (discussion,)
            )
        ]

    def job(self, data):
        self.db.execute(
            "INSERT OR REPLACE INTO jobs VALUES (?,?,?)",
            (data["id"], data["discussion"], json.dumps(data)),
        )

    def jobs(self):
        return [json.loads(r[0]) for r in self.db.execute("SELECT data FROM jobs")]
