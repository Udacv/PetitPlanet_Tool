"""SQLite 单一事实来源 + recipes.yaml 导入/导出。"""
import json
import sqlite3
import threading
import time

import yaml

SCHEMA = """
CREATE TABLE IF NOT EXISTS recipes(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tier TEXT NOT NULL,
    data TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    UNIQUE(name, tier)
);
CREATE TABLE IF NOT EXISTS ferments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL,
    started_at REAL,
    duration_s REAL,
    ends_at REAL,
    created_at REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'auto',
    notified INTEGER NOT NULL DEFAULT 0,
    note TEXT
);
CREATE TABLE IF NOT EXISTS observations(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS settings(
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS fishing_sessions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL NOT NULL,
    ended_at REAL,
    mode TEXT NOT NULL DEFAULT 'semi',
    catches INTEGER NOT NULL DEFAULT 0,
    fails INTEGER NOT NULL DEFAULT 0,
    stop_reason TEXT,
    route_id TEXT
);
CREATE TABLE IF NOT EXISTS fishing_catches(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    fish_name TEXT,
    fish_size TEXT,
    minigame TEXT,
    attempts INTEGER NOT NULL DEFAULT 1,
    duration_s REAL,
    success INTEGER NOT NULL DEFAULT 1
);
"""


class Store:
    def __init__(self, db_path):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self):
        with self._lock:
            self._conn.close()

    # ---------- recipes ----------
    def upsert_recipe(self, rec: dict) -> None:
        payload = {k: v for k, v in rec.items()
                   if k not in ("id", "name", "tier", "verified")}
        data = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO recipes(id, name, tier, data, verified, updated_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(name, tier) DO UPDATE SET "
                "data=excluded.data, verified=excluded.verified, updated_at=excluded.updated_at",
                (rec["id"], rec["name"], rec["tier"], data,
                 1 if rec.get("verified") else 0, time.time()))
            self._conn.commit()

    def get_recipes(self, tier=None):
        with self._lock:
            if tier:
                rows = self._conn.execute(
                    "SELECT * FROM recipes WHERE tier=? ORDER BY id", (tier,)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM recipes ORDER BY tier, id").fetchall()
        out = []
        for row in rows:
            rec = json.loads(row["data"])
            rec.update(id=row["id"], name=row["name"], tier=row["tier"],
                       verified=bool(row["verified"]))
            out.append(rec)
        return out

    def get_recipe(self, rid):
        with self._lock:
            row = self._conn.execute("SELECT * FROM recipes WHERE id=?", (rid,)).fetchone()
        if not row:
            return None
        rec = json.loads(row["data"])
        rec.update(id=row["id"], name=row["name"], tier=row["tier"],
                   verified=bool(row["verified"]))
        return rec

    def set_verified(self, rid, verified=True):
        with self._lock:
            self._conn.execute(
                "UPDATE recipes SET verified=?, updated_at=? WHERE id=?",
                (1 if verified else 0, time.time(), rid))
            self._conn.commit()

    def update_recipe_fields(self, rid, fields: dict):
        rec = self.get_recipe(rid)
        if not rec:
            return None
        for k, v in fields.items():
            if k in ("id",):
                continue
            rec[k] = v
        self.upsert_recipe(rec)
        return rec

    def delete_recipe(self, rid):
        with self._lock:
            self._conn.execute("DELETE FROM recipes WHERE id=?", (rid,))
            self._conn.commit()

    def import_yaml(self, path) -> int:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or []
        for rec in data:
            self.upsert_recipe(rec)
        return len(data)

    def export_yaml(self, path) -> int:
        recs = self.get_recipes()
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(recs, f, allow_unicode=True, sort_keys=False,
                           default_flow_style=False)
        return len(recs)

    def export_yaml_text(self) -> str:
        import io
        buf = io.StringIO()
        yaml.safe_dump(self.get_recipes(), buf, allow_unicode=True,
                       sort_keys=False, default_flow_style=False)
        return buf.getvalue()

    # ---------- ferments ----------
    def add_ferment(self, **kw) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO ferments(status, started_at, duration_s, ends_at, created_at, source, note) "
                "VALUES(?,?,?,?,?,?,?)",
                (kw.get("status", "pending"), kw.get("started_at"), kw.get("duration_s"),
                 kw.get("ends_at"), kw.get("created_at", time.time()),
                 kw.get("source", "auto"), kw.get("note")))
            self._conn.commit()
            return cur.lastrowid

    def update_ferment(self, fid, **kw):
        keys = [k for k in kw if k in ("status", "started_at", "duration_s",
                                       "ends_at", "notified", "note")]
        if not keys:
            return
        sets = ", ".join(f"{k}=?" for k in keys)
        with self._lock:
            self._conn.execute(f"UPDATE ferments SET {sets} WHERE id=?",
                               (*[kw[k] for k in keys], fid))
            self._conn.commit()

    def get_ferment(self, fid):
        with self._lock:
            row = self._conn.execute("SELECT * FROM ferments WHERE id=?", (fid,)).fetchone()
        return dict(row) if row else None

    def get_ferments(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ferments ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def delete_ferment(self, fid):
        with self._lock:
            self._conn.execute("DELETE FROM ferments WHERE id=?", (fid,))
            self._conn.commit()

    # ---------- observations ----------
    def add_observation(self, kind, detail):
        with self._lock:
            self._conn.execute("INSERT INTO observations(ts, kind, detail) VALUES(?,?,?)",
                               (time.time(), kind, detail))
            self._conn.commit()

    def get_observations(self, limit=100):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM observations ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ---------- fishing ----------
    def start_fishing_session(self, mode="semi") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO fishing_sessions(started_at, mode) VALUES(?,?)",
                (time.time(), mode))
            self._conn.commit()
            return cur.lastrowid

    def end_fishing_session(self, sid, stop_reason):
        with self._lock:
            self._conn.execute(
                "UPDATE fishing_sessions SET ended_at=?, stop_reason=? WHERE id=?",
                (time.time(), stop_reason, sid))
            self._conn.commit()

    def add_fishing_catch(self, sid, ts=None, fish_name=None, fish_size=None,
                          minigame=None, attempts=1, duration_s=None, success=True):
        with self._lock:
            self._conn.execute(
                "INSERT INTO fishing_catches(session_id, ts, fish_name, fish_size, "
                "minigame, attempts, duration_s, success) VALUES(?,?,?,?,?,?,?,?)",
                (sid, ts or time.time(), fish_name, fish_size, minigame, attempts,
                 duration_s, 1 if success else 0))
            col = "catches" if success else "fails"
            self._conn.execute(
                f"UPDATE fishing_sessions SET {col}={col}+1 WHERE id=?", (sid,))
            self._conn.commit()

    def get_fishing_sessions(self, limit=20):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM fishing_sessions ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_fishing_catches(self, session_id=None, limit=50):
        with self._lock:
            if session_id is None:
                rows = self._conn.execute(
                    "SELECT * FROM fishing_catches ORDER BY id DESC LIMIT ?",
                    (limit,)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM fishing_catches WHERE session_id=? "
                    "ORDER BY id DESC LIMIT ?", (session_id, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---------- settings ----------
    def get_setting(self, key, default=None):
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (ValueError, TypeError):
            return row["value"]

    def set_setting(self, key, value):
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)))
            self._conn.commit()

    def get_settings(self):
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        out = {}
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value"])
            except (ValueError, TypeError):
                out[r["key"]] = r["value"]
        return out
