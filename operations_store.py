"""comunicação entre o processo operacional e o painel via SQLite."""

import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from copilot_store import SCHEMA
from groq_client import scrub

DATABASE = Path(__file__).parent / "data" / "youflow.sqlite3"


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or Path(os.environ.get("YOUFLOW_DB", DATABASE))
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS dashboard (
                    id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL,
                    heartbeat REAL NOT NULL, owner TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS commands (
                    id INTEGER PRIMARY KEY, action TEXT NOT NULL, payload TEXT NOT NULL,
                    created REAL NOT NULL, result TEXT, done INTEGER NOT NULL DEFAULT 0
                );
            """ + SCHEMA)

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def snapshot(self):
        with self.connection() as db:
            row = db.execute("SELECT payload, heartbeat FROM dashboard WHERE id=1").fetchone()
        if row is None:
            return None, False
        return json.loads(row["payload"]), time.time() - row["heartbeat"] < 5

    def submit(self, action, **payload):
        payload = {key: scrub(value) if isinstance(value, str) else value for key, value in payload.items()}
        with self.connection() as db:
            return db.execute(
                "INSERT INTO commands(action,payload,created) VALUES (?,?,?)",
                (action, json.dumps(payload), time.time()),
            ).lastrowid

    def result(self, command_id, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.connection() as db:
                row = db.execute("SELECT done,result FROM commands WHERE id=?", (command_id,)).fetchone()
            if row and row["done"]:
                result = json.loads(row["result"])
                if "error" in result:
                    raise ValueError(result["error"])
                return result.get("value")
            time.sleep(.08)
        raise TimeoutError("O backend não respondeu à solicitação.")
