import calendar
import csv
import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from config import (
    ABWESENHEITS_KUERZEL,
    DEFAULT_APP_TITLE,
    DEFAULT_AREAS,
    DEFAULT_AUTOPAUSE_RULES,
    DEFAULT_BACKUP_POLICY,
    DEFAULT_EXPORT_TEMPLATES,
    QR_DUPLICATE_LOCK_SECONDS,
    get_default_backup_dir,
    resolve_db_path,
)
from holidays_util import get_holiday_dates_for_month


def hash_password(password: str, salt: Optional[str] = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, _ = stored_hash.split("$", 1)
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, salt), stored_hash)


def _parse_hhmm(val: str) -> Optional[int]:
    if not val or ":" not in val:
        return None
    parts = val.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except ValueError:
        return None
    return None


def apply_autopause_minutes(
    kommen: str,
    gehen: str,
    manual_pause_min: int,
    rules: Optional[Dict[str, Any]] = None,
) -> int:
    base_pause = max(0, int(manual_pause_min or 0))
    cfg = dict(DEFAULT_AUTOPAUSE_RULES)
    if rules:
        cfg.update(rules)
    if not cfg.get("enabled", True):
        return base_pause
    s = _parse_hhmm(kommen)
    e = _parse_hhmm(gehen)
    if s is None or e is None:
        return base_pause
    if e < s:
        e += 24 * 60
    gross_min = max(0, e - s)
    auto_pause = 0
    if gross_min > int(cfg.get("over_9h_trigger_min", 540)):
        auto_pause = int(cfg.get("over_9h_pause_min", 45))
    elif gross_min > int(cfg.get("over_6h_trigger_min", 360)):
        auto_pause = int(cfg.get("over_6h_pause_min", 30))
    return max(base_pause, auto_pause)


def calc_net_minutes(
    kommen: str,
    gehen: str,
    pause_min: int,
    autopause_rules: Optional[Dict[str, Any]] = None,
) -> int:
    s = _parse_hhmm(kommen)
    e = _parse_hhmm(gehen)
    if s is None or e is None:
        return 0
    if e < s:
        e += 24 * 60
    eff_pause = apply_autopause_minutes(kommen, gehen, pause_min, rules=autopause_rules)
    return max(0, (e - s) - eff_pause)


def split_shift_minutes_across_midnight(work_date: str, kommen: str, gehen: str, pause_min: int) -> List[Tuple[str, int]]:
    s = _parse_hhmm(kommen)
    e = _parse_hhmm(gehen)
    if s is None or e is None:
        return []
    if e < s:
        e += 24 * 60
    pause = max(0, int(pause_min or 0))
    if e - s <= 0:
        return []
    base_dt = datetime.strptime(work_date, "%Y-%m-%d").date()
    segments: List[Tuple[str, int]] = []
    cur = s
    while cur < e:
        day_idx = cur // 1440
        day_end = (day_idx + 1) * 1440
        seg_end = min(e, day_end)
        d_str = (base_dt + timedelta(days=day_idx)).strftime("%Y-%m-%d")
        segments.append((d_str, seg_end - cur))
        cur = seg_end
    rem_pause = pause
    out: List[Tuple[str, int]] = []
    for d_str, seg_len in segments:
        ded = min(seg_len, rem_pause)
        rem_pause -= ded
        net_seg = max(0, seg_len - ded)
        if net_seg > 0:
            out.append((d_str, net_seg))
    return out


def format_minutes_as_hours(minutes: int) -> str:
    mins = max(0, int(minutes or 0))
    return f"{mins // 60:02d}:{mins % 60:02d}"


def format_hours_signed(hours: float) -> str:
    total_mins = int(round(float(hours or 0.0) * 60))
    sign = "+" if total_mins > 0 else ("-" if total_mins < 0 else "")
    am = abs(total_mins)
    return f"{sign}{am // 60:02d}:{am % 60:02d}"


def count_workdays_in_month(year: int, month: int, state: str = "Bundeseinheitlich (Bund)") -> int:
    days_in_month = calendar.monthrange(year, month)[1]
    hol_days = get_holiday_dates_for_month(year, month, state=state)
    return sum(
        1 for d in range(1, days_in_month + 1)
        if datetime(year, month, d).weekday() < 5 and d not in hol_days
    )


class DatabaseRepository:
    def __init__(self, db_path: Optional[str] = None):
        self.startup_warning = ""
        if db_path is None:
            db_path, is_fb, warn = resolve_db_path()
            if is_fb:
                self.startup_warning = warn
        self.db_path = db_path
        self._last_scan_by_emp: Dict[int, datetime] = {}
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        is_unc = str(self.db_path).startswith("\\") or str(self.db_path).startswith("//")
        conn.execute("PRAGMA journal_mode = DELETE;" if is_unc else "PRAGMA journal_mode = WAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS departments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    location_name TEXT NOT NULL DEFAULT 'Chemnitz',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS locations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    bundesland TEXT NOT NULL DEFAULT 'Sachsen',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('operator', 'admin')),
                    password_hash TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS employees (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pos_nr TEXT NOT NULL,
                    nachname TEXT NOT NULL,
                    vorname TEXT NOT NULL,
                    wochenstunden REAL NOT NULL DEFAULT 40.0,
                    abwesenheitsstunden REAL NOT NULL DEFAULT 8.0,
                    default_bereich TEXT NOT NULL,
                    location_name TEXT NOT NULL DEFAULT 'Chemnitz',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS time_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee_id INTEGER NOT NULL,
                    work_date TEXT NOT NULL,
                    bereich TEXT NOT NULL,
                    entry_type TEXT NOT NULL CHECK(entry_type IN ('SHIFT', 'ABSENCE')),
                    kommen TEXT DEFAULT '',
                    gehen TEXT DEFAULT '',
                    pause_min INTEGER NOT NULL DEFAULT 0,
                    absence_type TEXT DEFAULT '',
                    net_minutes INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    is_modified INTEGER NOT NULL DEFAULT 0,
                    needs_clarification INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    username TEXT NOT NULL,
                    action TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id INTEGER,
                    target_label TEXT NOT NULL,
                    diff_summary TEXT NOT NULL,
                    before_json TEXT DEFAULT '',
                    after_json TEXT DEFAULT ''
                );
                """
            )
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('app_title', ?)", (DEFAULT_APP_TITLE,))
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('logo_path', '')")
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('autopause_rules', ?)", (json.dumps(DEFAULT_AUTOPAUSE_RULES, ensure_ascii=False),))
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('backup_policy', ?)", (json.dumps(DEFAULT_BACKUP_POLICY, ensure_ascii=False),))
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('export_templates', ?)", (json.dumps(DEFAULT_EXPORT_TEMPLATES, ensure_ascii=False),))
            if conn.execute("SELECT COUNT(*) AS cnt FROM departments").fetchone()["cnt"] == 0:
                for idx, area_name in enumerate(DEFAULT_AREAS, start=1):
                    conn.execute("INSERT INTO departments (name, sort_order, created_at) VALUES (?, ?, ?)", (area_name, idx, now))
            if conn.execute("SELECT COUNT(*) AS cnt FROM locations").fetchone()["cnt"] == 0:
                for lname, bl, s_ord in [("Chemnitz", "Sachsen", 1), ("Dresden", "Sachsen", 2)]:
                    conn.execute("INSERT INTO locations (name, bundesland, sort_order, created_at) VALUES (?, ?, ?, ?)", (lname, bl, s_ord, now))
            if conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"] == 0:
                conn.execute(
                    "INSERT INTO users (username, display_name, role, password_hash, is_active, created_at) VALUES (?, ?, 'admin', ?, 1, ?)",
                    ("admin", "Administrator", hash_password("admin123"), now),
                )

    def _write_audit(self, conn: sqlite3.Connection, username: str, action: str, entity_type: str, entity_id: Optional[int], target_label: str, diff_summary: str, before_data=None, after_data=None) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO audit_log (timestamp, username, action, entity_type, entity_id, target_label, diff_summary, before_json, after_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (now, username, action, entity_type, entity_id, target_label, diff_summary, json.dumps(before_data, ensure_ascii=False) if before_data else "", json.dumps(after_data, ensure_ascii=False) if after_data else ""),
        )

    def get_app_title(self) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'app_title'").fetchone()
            return row["value"] if row and row["value"].strip() else DEFAULT_APP_TITLE

    def get_logo_path(self) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'logo_path'").fetchone()
            return (row["value"] or "").strip() if row else ""

    def run_tiered_background_backup(self, actor_username: str = "system") -> Tuple[bool, str]:
        bdir = get_default_backup_dir()
        os.makedirs(bdir, exist_ok=True)
        today_str = datetime.now().strftime("%Y-%m-%d")
        daily_file = os.path.join(bdir, f"zeiterfassung_{today_str}.db")
        if os.path.exists(daily_file):
            return True, f"Tages-Backup für {today_str} bereits vorhanden."
        try:
            with self._connect() as src:
                dst = sqlite3.connect(daily_file)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            return True, daily_file
        except Exception as exc:
            return False, str(exc)

    def find_employee_by_pos_nr(self, pos_nr: str) -> Optional[Dict[str, Any]]:
        clean = (pos_nr or "").strip().lower()
        if not clean:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM employees WHERE is_active = 1 AND LOWER(TRIM(pos_nr)) = ? LIMIT 1", (clean,)).fetchone()
            return dict(row) if row else None

    def scan_clock_toggle(self, pos_nr: str, work_date: Optional[str] = None) -> Tuple[str, str]:
        emp = self.find_employee_by_pos_nr(pos_nr)
        if not emp:
            return "error", f"Kein aktiver Mitarbeiter mit Personal-Nr. '{pos_nr.strip()}' gefunden."
        eid = emp["id"]
        now_dt = datetime.now()
        last_ts = self._last_scan_by_emp.get(eid)
        if last_ts and (now_dt - last_ts).total_seconds() < QR_DUPLICATE_LOCK_SECONDS:
            rem = int(QR_DUPLICATE_LOCK_SECONDS - (now_dt - last_ts).total_seconds()) + 1
            return "error", f"Doppelbuchungssperre aktiv ({rem}s verbleibend) für PNr {emp['pos_nr']}."
        self._last_scan_by_emp[eid] = now_dt
        d_str = work_date or now_dt.strftime("%Y-%m-%d")
        now_hm = now_dt.strftime("%H:%M")
        now_ts = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            day_shifts = conn.execute("SELECT * FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'SHIFT' ORDER BY id ASC", (eid, d_str)).fetchall()
            if len(day_shifts) == 0:
                conn.execute(
                    "INSERT INTO time_entries (employee_id, work_date, bereich, entry_type, kommen, gehen, pause_min, absence_type, net_minutes, note, is_modified, needs_clarification, created_at, updated_at) VALUES (?, ?, ?, 'SHIFT', ?, '', 0, '', 0, 'QR-Scan', 0, 0, ?, ?)",
                    (eid, d_str, emp["default_bereich"], now_hm, now_ts, now_ts),
                )
                return "ok", f"1. Scan (KOMMEN {now_hm}): {emp['nachname']}, {emp['vorname']}"
            if len(day_shifts) == 1 and not (day_shifts[0]["gehen"] or "").strip():
                open_row = day_shifts[0]
                eff_pause = apply_autopause_minutes(open_row["kommen"], now_hm, int(open_row["pause_min"] or 0))
                net_min = calc_net_minutes(open_row["kommen"], now_hm, int(open_row["pause_min"] or 0))
                conn.execute("UPDATE time_entries SET gehen = ?, pause_min = ?, net_minutes = ?, updated_at = ? WHERE id = ?", (now_hm, eff_pause, net_min, now_ts, open_row["id"]))
                return "ok", f"2. Scan (GEHEN {now_hm}): {emp['nachname']}, {emp['vorname']}"
            conn.execute(
                "INSERT INTO time_entries (employee_id, work_date, bereich, entry_type, kommen, gehen, pause_min, absence_type, net_minutes, note, is_modified, needs_clarification, created_at, updated_at) VALUES (?, ?, 'in Klärung', 'SHIFT', ?, '', 0, '', 0, 'in Klärung: Mehrfach-/Zusatzscan', 0, 1, ?, ?)",
                (eid, d_str, now_hm, now_ts, now_ts),
            )
            return "manual", f"in Klärung ({emp['nachname']}, {emp['vorname']}): Zusatzscan {now_hm} markiert."
