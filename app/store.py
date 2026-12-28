"""Keeps the big tables on disk, so the server fits on a small machine.

The bundled files are compressed. Once per version they are unpacked into data/cache/: the delay tables into SQLite, the
map grids into plain arrays that the system reads piece by piece. Runs as its own process: python -m app.store
"""
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

import numpy as np

log = logging.getLogger("app")
ROOT = Path(__file__).resolve().parent.parent
CACHE, MODELS = ROOT / "data/cache", ROOT / "models"
TABLES = {"train": "num, line, eva, is_dep", "line": "line, eva, is_dep", "hour": "cat, eva, h", "route": "line"}


def stamp(files):
    """Changes whenever one of the files does."""
    return f"{zlib.crc32(repr([(str(f), f.stat().st_size, f.stat().st_mtime_ns) for f in files]).encode()):08x}"


def run(what, *args):
    subprocess.run([sys.executable, "-m", "app.store", what, *map(str, args)], cwd=ROOT, check=True)


def fresh(name, sources, build):
    """data/cache/<name>-<stamp>, built if missing. Older versions are removed."""
    path = CACHE / f"{name}-{stamp(sources)}"
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        log.warning("Unpacking %s, once", name)
        tmp = CACHE / f"{name}.{os.getpid()}.tmp"
        build(tmp)
        try:
            tmp.replace(path)
        except PermissionError:  # Windows: another process was faster and already uses it
            if not path.exists():
                raise
            tmp.unlink()
        for old in CACHE.glob(f"{name}-*"):
            if old != path:
                try:
                    old.unlink()
                except PermissionError:  # Windows: still open somewhere, goes next time
                    pass
    return path


def delays():
    """Read-only connection to the delay tables."""
    files = [MODELS / f"hist_{k}.parquet" for k in TABLES]
    path = fresh("delays.sqlite", files, lambda tmp: run("delays", tmp))
    db = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
    db.execute("pragma cache_size=-8000")
    return db


def grids(file):
    """Arrays of an .npz file. Big ones stay on disk and are read where needed."""
    out = {}
    with np.load(file) as z:
        for k in z.files:
            head = z.zip.getinfo(k + ".npy").file_size
            if head < 5_000_000:
                out[k] = z[k]
            else:
                path = fresh(f"{Path(file).stem}-{k}.npy", [Path(file)], lambda tmp, k=k: run("grid", file, k, tmp))
                out[k] = np.load(path, mmap_mode="r")
    return out


def build_delays(to):
    import duckdb
    Path(to).unlink(missing_ok=True)
    src, db = duckdb.connect(), sqlite3.connect(to)
    src.execute("set threads=2; set memory_limit='300MB'")
    for k, key in TABLES.items():
        q = src.execute(f"select * from '{MODELS}/hist_{k}.parquet'")
        cols = [d[0] for d in q.description]
        db.execute(f"create table hist_{k} ({', '.join(cols)})")
        while rows := q.fetchmany(20000):
            db.executemany(f"insert into hist_{k} values ({','.join('?' * len(cols))})", rows)
        db.execute(f"create index i_{k} on hist_{k} ({key})")
    db.commit()
    db.close()


def build_grid(file, key, to):
    with zipfile.ZipFile(file) as z, z.open(key + ".npy") as src, open(to, "wb") as f:
        shutil.copyfileobj(src, f, 1 << 20)


if __name__ == "__main__":
    {"delays": build_delays, "grid": build_grid}[sys.argv[1]](*sys.argv[2:])
