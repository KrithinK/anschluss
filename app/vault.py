"""Anonymous server-side sync store for saved trips, starred places, routes and settings."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,80}$")
MAX_BYTES = 262_144  # 256 KiB per sync vault
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "vault.sqlite3"


def valid_key(key: str | None) -> bool:
    return bool(key and KEY_RE.fullmatch(key))


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class Conflict(Exception):
    """Raised when a client tries to write an outdated revision."""

    def __init__(self, rev: int, data: dict, updated_at: int):
        super().__init__("Updated on another device")
        self.rev = rev
        self.data = data
        self.updated_at = updated_at


class TooLarge(Exception):
    """Raised when the serialized payload exceeds MAX_BYTES."""


class Vault:
    """SQLite-backed anonymous vault keyed by SHA-256 hash of a random sync key."""

    def __init__(self, path: Path | str | None = None):
        env = os.environ.get("VAULT_PATH")
        self.path = Path(path) if path is not None else Path(env) if env else DEFAULT_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS vaults (
                key_hash TEXT PRIMARY KEY,
                rev INTEGER NOT NULL,
                data TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )"""
        )
        self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()

    def _encode(self, data: dict) -> str:
        raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        if len(raw.encode("utf-8")) > MAX_BYTES:
            raise TooLarge("Saved data is too large to sync.")
        return raw

    def create(self, data: dict) -> dict:
        raw = self._encode(data)
        now = int(time.time())
        with self._lock:
            for _ in range(5):
                key = secrets.token_urlsafe(24)
                h = key_hash(key)
                try:
                    self._db.execute(
                        "INSERT INTO vaults (key_hash, rev, data, created_at, updated_at) VALUES (?, 1, ?, ?, ?)",
                        (h, raw, now, now),
                    )
                    self._db.commit()
                    return {"key": key, "rev": 1, "data": data, "updatedAt": now}
                except sqlite3.IntegrityError:
                    continue
        raise RuntimeError("Could not allocate a sync key.")

    def get(self, key: str) -> dict | None:
        if not valid_key(key):
            return None
        h = key_hash(key)
        with self._lock:
            row = self._db.execute(
                "SELECT rev, data, updated_at FROM vaults WHERE key_hash = ?",
                (h,),
            ).fetchone()
        if not row:
            return None
        return {"rev": row[0], "data": json.loads(row[1]), "updatedAt": row[2]}

    def put(self, key: str, rev: int, data: dict, force: bool = False) -> dict | None:
        if not valid_key(key):
            return None
        raw = self._encode(data)
        h = key_hash(key)
        now = int(time.time())
        with self._lock:
            row = self._db.execute(
                "SELECT rev, data, updated_at FROM vaults WHERE key_hash = ?",
                (h,),
            ).fetchone()
            if not row:
                return None
            cur_rev, cur_raw, cur_at = row
            if not force and rev != cur_rev:
                raise Conflict(cur_rev, json.loads(cur_raw), cur_at)
            nxt = cur_rev + 1
            self._db.execute(
                "UPDATE vaults SET rev = ?, data = ?, updated_at = ? WHERE key_hash = ?",
                (nxt, raw, now, h),
            )
            self._db.commit()
        return {"rev": nxt, "data": data, "updatedAt": now}

    def delete(self, key: str) -> bool:
        if not valid_key(key):
            return False
        h = key_hash(key)
        with self._lock:
            cur = self._db.execute("DELETE FROM vaults WHERE key_hash = ?", (h,))
            self._db.commit()
            return cur.rowcount > 0
