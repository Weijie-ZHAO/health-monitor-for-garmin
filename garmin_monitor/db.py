"""SQLite 存储：原始 JSON 全部保留，常用指标另存成表。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from . import parse

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw (
    endpoint TEXT NOT NULL, day TEXT NOT NULL, fetched_at REAL NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (endpoint, day)
);
CREATE TABLE IF NOT EXISTS daily (
    day TEXT PRIMARY KEY, steps INTEGER, step_goal INTEGER,
    resting_hr INTEGER, min_hr INTEGER, max_hr INTEGER, stress_avg INTEGER,
    bb_min INTEGER, bb_max INTEGER, bb_latest INTEGER,
    respiration_avg INTEGER, spo2_avg INTEGER, calories INTEGER, intensity_min INTEGER,
    moderate_min INTEGER, vigorous_min INTEGER, stress_rest REAL, stress_low REAL, stress_medium REAL, stress_high REAL,
    bb_charged INTEGER, bb_drained INTEGER, floors REAL, active_calories INTEGER, spo2_min INTEGER
);
CREATE TABLE IF NOT EXISTS sleep (
    day TEXT PRIMARY KEY, start_ts REAL, end_ts REAL, sleep_min REAL,
    deep_min REAL, light_min REAL, rem_min REAL, awake_min REAL, sleep_score INTEGER,
    nap_min REAL, awake_count INTEGER, sleep_stress REAL, sleep_hr REAL, sleep_resp REAL,
    sleep_spo2 REAL, sleep_spo2_min REAL, breathing TEXT,
    need_min INTEGER, need_base INTEGER, next_need INTEGER, bed_start INTEGER, bed_end INTEGER, tz REAL
);
CREATE TABLE IF NOT EXISTS hrv (
    day TEXT PRIMARY KEY, hrv INTEGER, hrv_weekly INTEGER,
    hrv_low INTEGER, hrv_high INTEGER, hrv_status TEXT
);
CREATE TABLE IF NOT EXISTS fitness (day TEXT PRIMARY KEY, vo2max REAL, vo2max_bike REAL);
CREATE TABLE IF NOT EXISTS detail (
    day TEXT PRIMARY KEY, sedentary_min REAL, active_min REAL, highly_active_min REAL,
    bb_wake INTEGER, bb_sleep INTEGER, wake_resp REAL, jet_lag INTEGER
);
CREATE TABLE IF NOT EXISTS samples (
    kind TEXT NOT NULL, day TEXT NOT NULL, ts REAL NOT NULL, value REAL NOT NULL,
    PRIMARY KEY (kind, day, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS activities (
    id TEXT PRIMARY KEY, day TEXT NOT NULL, start_ts REAL NOT NULL, type TEXT NOT NULL, name TEXT,
    distance REAL, seconds REAL, elapsed REAL, moving REAL, ascent REAL, speed REAL, flat_speed REAL,
    avg_hr REAL, max_hr REAL, calories REAL, aerobic REAL, anaerobic REAL, vo2max REAL, is_pr INTEGER,
    z1 REAL, z2 REAL, z3 REAL, z4 REAL, z5 REAL,
    best_1000 REAL, best_5000 REAL, best_10000 REAL, best_21098 REAL, best_42195 REAL,
    device_load REAL, battery REAL, power REAL, cadence REAL, sets INTEGER, reps INTEGER, volume REAL, body TEXT NOT NULL,
    start_lat REAL, start_lon REAL, end_lat REAL, end_lon REAL, swolf REAL, pool REAL, max_speed REAL, tz REAL
);
CREATE INDEX IF NOT EXISTS activities_day ON activities (day);
CREATE TABLE IF NOT EXISTS tracks (id TEXT PRIMARY KEY, version INTEGER NOT NULL, file BLOB, body TEXT);
CREATE TABLE IF NOT EXISTS journal (day TEXT NOT NULL, tag TEXT NOT NULL, value INTEGER NOT NULL, PRIMARY KEY (day, tag));
CREATE TABLE IF NOT EXISTS live (ts REAL PRIMARY KEY, bpm INTEGER NOT NULL, device TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

TABLES = ("daily", "sleep", "hrv", "fitness", "detail")


class Store:
    def __init__(self, path: Path | str) -> None:
        self.conn = sqlite3.connect(path, timeout=15)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self._upgrade()
        self._columns = {
            table: [r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")]
            for table in TABLES
        }

    def _upgrade(self) -> None:
        """旧版本的数据库补上新增的列，再用保存的原始 JSON 填好，不用重新下载。"""
        with sqlite3.connect(":memory:") as model:
            model.executescript(SCHEMA)
            wanted = {t: model.execute(f"PRAGMA table_info({t})").fetchall() for t in (*TABLES, "activities")}
        model.close()
        for table, columns in wanted.items():
            have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            missing = [(c[1], c[2]) for c in columns if c[1] not in have]
            if not missing:
                continue
            with self.conn:
                for name, kind in missing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
                marks = ", ".join(f"{name} = ?" for name, _ in missing)
                if table == "activities":  # 原始 JSON 就存在这张表里
                    for key, body in self.conn.execute("SELECT id, body FROM activities").fetchall():
                        row = parse.activity_row(json.loads(body)) or {}
                        self.conn.execute(f"UPDATE activities SET {marks} WHERE id = ?", [row.get(n) for n, _ in missing] + [key])
                    continue
                for day, body in self.conn.execute("SELECT day, body FROM raw WHERE endpoint = ?", (table,)).fetchall():
                    row = parse.ROWS[table](json.loads(body))
                    self.conn.execute(f"UPDATE {table} SET {marks} WHERE day = ?", [row.get(n) for n, _ in missing] + [day])

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ---- 写入 ----
    def save_day(
        self, endpoint: str, day: str, body: Any, fetched_at: float,
        table: str | None = None, row: dict[str, Any] | None = None,
        samples: tuple[str, list[tuple[float, float]]] | None = None,
    ) -> None:
        """一天的数据在一个事务里写完。空结果不会覆盖已有的数据。"""
        has_row = row is not None and any(v is not None for v in row.values())
        has_samples = samples is not None and bool(samples[1])
        if not has_row and not has_samples:
            return
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO raw VALUES (?, ?, ?, ?)",
                (endpoint, day, fetched_at, json.dumps(body, ensure_ascii=False)),
            )
            if has_row:
                columns = self._columns[table]
                values = [day if c == "day" else row.get(c) for c in columns]
                marks = ", ".join("?" * len(columns))
                self.conn.execute(f"INSERT OR REPLACE INTO {table} VALUES ({marks})", values)
            if has_samples:
                kind, points = samples
                self.conn.execute("DELETE FROM samples WHERE kind = ? AND day = ?", (kind, day))
                self.conn.executemany(
                    "INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?)",
                    [(kind, day, ts, value) for ts, value in points],
                )

    def save_activities(self, start: str, end: str, rows: list[dict[str, Any]]) -> None:
        """写入一段日期的运动。佳明那边已删除的也跟着删；整段为空时不删，避免一次异常清掉历史。"""
        if not rows:
            return
        columns = [r["name"] for r in self.conn.execute("PRAGMA table_info(activities)")]
        marks = ", ".join("?" * len(columns))
        with self.conn:
            self.conn.execute("DELETE FROM activities WHERE day BETWEEN ? AND ?", (start, end))
            self.conn.executemany(f"INSERT OR REPLACE INTO activities VALUES ({marks})",
                                  [[row.get(c) for c in columns] for row in rows])
            self.conn.execute("DELETE FROM tracks WHERE id NOT IN (SELECT id FROM activities)")

    def save_track(self, activity: str, version: int, file: bytes | None, track: Any) -> None:
        """file 为空表示佳明那边没有原始文件，以后不再请求。"""
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO tracks VALUES (?, ?, ?, ?)",
                              (activity, version, file, json.dumps(track, ensure_ascii=False)))

    def save_tags(self, day: date, tags: dict[str, int]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM journal WHERE day = ?", (day.isoformat(),))
            self.conn.executemany("INSERT INTO journal VALUES (?, ?, ?)",
                                  [(day.isoformat(), tag, int(value)) for tag, value in tags.items()])

    def save_live(self, rows: list[tuple[float, int, str]]) -> None:
        with self.conn:
            self.conn.executemany("INSERT OR IGNORE INTO live VALUES (?, ?, ?)", rows)

    def set_state(self, key: str, value: Any) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, json.dumps(value)))

    # ---- 读取 ----
    def get_state(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def last_day(self, endpoint: str) -> str | None:
        return self.conn.execute(
            "SELECT MAX(day) AS d FROM raw WHERE endpoint = ?", (endpoint,)
        ).fetchone()["d"]

    def first_day(self, endpoint: str) -> str | None:
        return self.conn.execute("SELECT MIN(day) AS d FROM raw WHERE endpoint = ?", (endpoint,)).fetchone()["d"]

    def days_with(self, endpoint: str) -> set[str]:
        rows = self.conn.execute("SELECT day FROM raw WHERE endpoint = ?", (endpoint,))
        return {r["day"] for r in rows}

    def days(self, start: date, end: date) -> dict[str, dict[str, Any]]:
        """按日期合并各张表；没有数据的日期不出现。"""
        merged: dict[str, dict[str, Any]] = {}
        for table in TABLES:
            rows: Iterable[sqlite3.Row] = self.conn.execute(
                f"SELECT * FROM {table} WHERE day BETWEEN ? AND ?",
                (start.isoformat(), end.isoformat()),
            )
            for row in rows:
                merged.setdefault(row["day"], {}).update(
                    {k: row[k] for k in row.keys() if k != "day"}
                )
        return dict(sorted(merged.items()))

    def activities(self, start: date, end: date) -> list[dict[str, Any]]:
        """按开始时间从早到晚，不含原始 JSON。"""
        rows = self.conn.execute("SELECT * FROM activities WHERE day BETWEEN ? AND ? ORDER BY start_ts",
                                 (start.isoformat(), end.isoformat()))
        return [{k: row[k] for k in row.keys() if k != "body"} for row in rows]

    def activity_body(self, activity: str) -> Any:
        row = self.conn.execute("SELECT body FROM activities WHERE id = ?", (activity,)).fetchone()
        return json.loads(row["body"]) if row else None

    def track(self, activity: str) -> Any:
        row = self.conn.execute("SELECT body FROM tracks WHERE id = ?", (activity,)).fetchone()
        return json.loads(row["body"]) if row else None

    def paths(self) -> list[list[list[float | None]]]:
        """所有已下载的路线。"""
        rows = self.conn.execute("SELECT json_extract(body, '$.path') AS path FROM tracks WHERE json_valid(body)")
        return [path for r in rows if r["path"] and len(path := json.loads(r["path"])) > 1]

    def track_versions(self) -> dict[str, int]:
        return {r["id"]: r["version"] for r in self.conn.execute("SELECT id, version FROM tracks")}

    def track_file(self, activity: str) -> bytes | None:
        row = self.conn.execute("SELECT file FROM tracks WHERE id = ?", (activity,)).fetchone()
        return row["file"] if row else None

    def tags(self, start: date, end: date) -> dict[str, dict[str, int]]:
        found: dict[str, dict[str, int]] = {}
        for row in self.conn.execute("SELECT * FROM journal WHERE day BETWEEN ? AND ? ORDER BY day",
                                     (start.isoformat(), end.isoformat())):
            found.setdefault(row["day"], {})[row["tag"]] = row["value"]
        return found

    def body(self, endpoint: str, day: date) -> Any:
        """某天的原始 JSON。"""
        row = self.conn.execute("SELECT body FROM raw WHERE endpoint = ? AND day = ?",
                                (endpoint, day.isoformat())).fetchone()
        return json.loads(row["body"]) if row else None

    def live_since(self, ts: float) -> list[tuple[float, int]]:
        rows = self.conn.execute("SELECT ts, bpm FROM live WHERE ts >= ? ORDER BY ts", (ts,))
        return [(r["ts"], r["bpm"]) for r in rows]

    def usual_live_hr(self, start: float, end: float) -> int | None:
        """这段时间实时心率的中位数；不足约 1 小时的记录时返回 None。"""
        rows = self.conn.execute(
            "SELECT bpm, COUNT(*) AS n FROM live WHERE ts >= ? AND ts < ? GROUP BY bpm ORDER BY bpm", (start, end)
        ).fetchall()
        total, seen = sum(r["n"] for r in rows), 0
        if total < 3000:
            return None
        for row in rows:
            seen += row["n"]
            if seen * 2 >= total:
                return row["bpm"]
        return None

    def last_resting_hr(self) -> int | None:
        row = self.conn.execute(
            "SELECT resting_hr FROM daily WHERE resting_hr IS NOT NULL ORDER BY day DESC LIMIT 1"
        ).fetchone()
        return row["resting_hr"] if row else None

    def day_bounds(self, start: date, end: date) -> dict[str, tuple[Any, ...]]:
        """佳明给每一天定的开始和结束时刻：开始（当地、UTC）、结束（当地、UTC）。"""
        rows = self.conn.execute(
            "SELECT day, json_extract(body, '$.startTimestampLocal') a, json_extract(body, '$.startTimestampGMT') b, "
            "json_extract(body, '$.endTimestampLocal') c, json_extract(body, '$.endTimestampGMT') d FROM raw "
            "WHERE endpoint IN ('body_battery', 'heart_rate') AND day BETWEEN ? AND ?", (start.isoformat(), end.isoformat()))
        return {r["day"]: (r["a"], r["b"], r["c"], r["d"]) for r in rows if r["b"] and r["d"]}

    def samples_between(self, kind: str, start: date, end: date) -> dict[str, list[tuple[float, float]]]:
        """一次取出多天的点，按日期分组。"""
        found: dict[str, list[tuple[float, float]]] = {}
        for row in self.conn.execute("SELECT day, ts, value FROM samples WHERE kind = ? AND day BETWEEN ? AND ? "
                                     "ORDER BY day, ts", (kind, start.isoformat(), end.isoformat())):
            found.setdefault(row["day"], []).append((row["ts"], row["value"]))
        return found

    def samples(self, kind: str, day: date) -> list[tuple[float, float]]:
        rows = self.conn.execute(
            "SELECT ts, value FROM samples WHERE kind = ? AND day = ? ORDER BY ts",
            (kind, day.isoformat()),
        )
        return [(r["ts"], r["value"]) for r in rows]
