import calendar
import csv
import hashlib
import io
import hmac
import json
import os
import secrets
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
    DEFAULT_ITEM_MODULE_LABEL,
    DEFAULT_WEEKDAY_WINDOWS,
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



def _parse_window_minutes(val: str, is_end: bool = False) -> Optional[int]:
    raw = (val or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        h = int(raw)
        if 0 <= h <= 24:
            return h * 60
        return None
    if ":" in raw:
        parts = raw.split(":", 1)
        try:
            h, m = int(parts[0]), int(parts[1])
            if h == 24 and m == 0:
                return 24 * 60
            if 0 <= h <= 23 and 0 <= m <= 59:
                return h * 60 + m
        except ValueError:
            return None
    return 24 * 60 if is_end and raw == "24:00" else None


def derive_shift_flags_from_windows(windows: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
    """Leitet F (06-14), S (14-22) und N (22-06) aus den Tageszeitfenstern (00:00-24:00) ab."""
    flags: Dict[str, int] = {}
    for d in ["mo", "di", "mi", "do", "fr", "sa", "so"]:
        spec = windows.get(d) or {"enabled": True, "from": "00:00", "to": "24:00"}
        if not spec.get("enabled", True):
            flags[f"{d}_f"] = 0
            flags[f"{d}_s"] = 0
            flags[f"{d}_n"] = 0
            continue
        s = _parse_window_minutes(str(spec.get("from", "00:00")), is_end=False)
        e = _parse_window_minutes(str(spec.get("to", "24:00")), is_end=True)
        if s is None:
            s = 0
        if e is None:
            e = 1440
        if e <= s:
            # Fenster über Mitternacht (z. B. So 22:00 - 06:00 Mo)
            intervals = [(s, 1440), (0, e)]
        else:
            intervals = [(s, e)]

        def overlaps(a0: int, a1: int) -> bool:
            return any(max(iv0, a0) < min(iv1, a1) for iv0, iv1 in intervals)

        flags[f"{d}_f"] = 1 if overlaps(6 * 60, 14 * 60) else 0
        flags[f"{d}_s"] = 1 if overlaps(14 * 60, 22 * 60) else 0
        flags[f"{d}_n"] = 1 if (overlaps(22 * 60, 24 * 60) or overlaps(0, 6 * 60)) else 0
    return flags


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
                    location_name TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS locations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    bundesland TEXT NOT NULL DEFAULT 'Bundeseinheitlich (Bund)',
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
                    default_subdept TEXT NOT NULL DEFAULT '',
                    location_name TEXT NOT NULL DEFAULT '',
                    psa_serial TEXT NOT NULL DEFAULT '',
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
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('item_module_label', ?)", (DEFAULT_ITEM_MODULE_LABEL,))
            emp_cols = {r[1] for r in conn.execute('PRAGMA table_info(employees)').fetchall()}
            if 'psa_serial' not in emp_cols:
                conn.execute("ALTER TABLE employees ADD COLUMN psa_serial TEXT NOT NULL DEFAULT ''")
            if 'default_subdept' not in emp_cols:
                conn.execute("ALTER TABLE employees ADD COLUMN default_subdept TEXT NOT NULL DEFAULT ''")
            conn.executescript(
                '''
                CREATE TABLE IF NOT EXISTS department_subitems (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    department_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    UNIQUE(department_id, name),
                    FOREIGN KEY (department_id) REFERENCES departments(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS shift_plan_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plan_date TEXT NOT NULL,
                    shift_band TEXT NOT NULL,
                    bereich TEXT NOT NULL,
                    subdept TEXT NOT NULL DEFAULT '',
                    employee_id INTEGER NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual',
                    note TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    UNIQUE(plan_date, shift_band, employee_id),
                    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS shift_definitions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    bereich TEXT NOT NULL DEFAULT '',
                    subdept TEXT NOT NULL DEFAULT '',
                    start_hhmm TEXT NOT NULL DEFAULT '06:00',
                    end_hhmm TEXT NOT NULL DEFAULT '14:00',
                    min_crew INTEGER NOT NULL DEFAULT 1,
                    max_crew INTEGER NOT NULL DEFAULT 2,
                    is_helper INTEGER NOT NULL DEFAULT 0,
                    active_days TEXT NOT NULL DEFAULT 'mo,di,mi,do,fr,sa,so',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS leave_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee_id INTEGER NOT NULL,
                    leave_type TEXT NOT NULL DEFAULT 'U',
                    date_from TEXT NOT NULL,
                    date_to TEXT NOT NULL,
                    days_count REAL NOT NULL DEFAULT 1.0,
                    status TEXT NOT NULL DEFAULT 'beantragt' CHECK(status IN ('beantragt', 'genehmigt', 'abgelehnt')),
                    note TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS leave_block_periods (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bereich TEXT NOT NULL DEFAULT 'Alle',
                    date_from TEXT NOT NULL,
                    date_to TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS key_movements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key_id INTEGER NOT NULL,
                    key_code TEXT NOT NULL DEFAULT '',
                    key_name TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    employee_label TEXT NOT NULL DEFAULT '',
                    tour_ref TEXT NOT NULL DEFAULT '',
                    seal_code TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    occurred_at TEXT NOT NULL,
                    actor_username TEXT NOT NULL DEFAULT ''
                );
                '''
            )
            if 'annual_leave_days' not in emp_cols:
                conn.execute("ALTER TABLE employees ADD COLUMN annual_leave_days REAL NOT NULL DEFAULT 30.0")
            if 'carryover_leave_days' not in emp_cols:
                conn.execute("ALTER TABLE employees ADD COLUMN carryover_leave_days REAL NOT NULL DEFAULT 0.0")
            if 'allow_leave_carryover' not in emp_cols:
                conn.execute("ALTER TABLE employees ADD COLUMN allow_leave_carryover INTEGER NOT NULL DEFAULT 1")
            sp_cols = {r[1] for r in conn.execute('PRAGMA table_info(shift_plan_entries)').fetchall()}
            if 'cover_start' not in sp_cols:
                conn.execute("ALTER TABLE shift_plan_entries ADD COLUMN cover_start TEXT NOT NULL DEFAULT ''")
            if 'cover_end' not in sp_cols:
                conn.execute("ALTER TABLE shift_plan_entries ADD COLUMN cover_end TEXT NOT NULL DEFAULT ''")
            if 'coverage_state' not in sp_cols:
                conn.execute("ALTER TABLE shift_plan_entries ADD COLUMN coverage_state TEXT NOT NULL DEFAULT 'full'")
            if 'is_exception' not in sp_cols:
                conn.execute("ALTER TABLE shift_plan_entries ADD COLUMN is_exception INTEGER NOT NULL DEFAULT 0")
            sd_cols = {r[1] for r in conn.execute('PRAGMA table_info(shift_definitions)').fetchall()}
            if 'active_days' not in sd_cols:
                conn.execute("ALTER TABLE shift_definitions ADD COLUMN active_days TEXT NOT NULL DEFAULT 'mo,di,mi,do,fr,sa,so'")

            if conn.execute("SELECT COUNT(*) AS cnt FROM departments").fetchone()["cnt"] == 0:
                for idx, area_name in enumerate(DEFAULT_AREAS, start=1):
                    conn.execute("INSERT INTO departments (name, sort_order, created_at) VALUES (?, ?, ?)", (area_name, idx, now))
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

    def set_app_title(self, actor_username: str, new_title: str) -> Tuple[bool, str]:
        clean = (new_title or "").strip() or DEFAULT_APP_TITLE
        with self._connect() as conn:
            old = self.get_app_title()
            conn.execute("INSERT INTO app_settings (key, value) VALUES ('app_title', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (clean,))
            self._write_audit(conn, actor_username, "SETTING_UPDATE", "app_settings", None, "app_title", f"'{old}' -> '{clean}'")
        return True, f"Anwendungstitel gespeichert: '{clean}'."

    def get_logo_path(self) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'logo_path'").fetchone()
            return (row["value"] or "").strip() if row else ""

    def set_logo_path(self, actor_username: str, logo_path: str) -> Tuple[bool, str]:
        clean = (logo_path or "").strip()
        with self._connect() as conn:
            conn.execute("INSERT INTO app_settings (key, value) VALUES ('logo_path', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (clean,))
            self._write_audit(conn, actor_username, "SETTING_UPDATE", "app_settings", None, "logo_path", f"Logo -> '{clean}'")
        return True, "Logo-Pfad aktualisiert."


    def get_item_module_label(self) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'item_module_label'").fetchone()
            val = (row["value"] or "").strip() if row else ""
            return val or DEFAULT_ITEM_MODULE_LABEL

    def set_item_module_label(self, actor_username: str, new_label: str) -> Tuple[bool, str]:
        clean = (new_label or "").strip() or DEFAULT_ITEM_MODULE_LABEL
        with self._connect() as conn:
            old = self.get_item_module_label()
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES ('item_module_label', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (clean,),
            )
            self._write_audit(conn, actor_username, "SETTING_UPDATE", "app_settings", None, "item_module_label", f"'{old}' -> '{clean}'")
        return True, f"Bezeichnung gespeichert: '{clean}'."

    def get_autopause_rules(self) -> Dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'autopause_rules'").fetchone()
            cfg = dict(DEFAULT_AUTOPAUSE_RULES)
            if row and row["value"]:
                try:
                    loaded = json.loads(row["value"])
                    if isinstance(loaded, dict):
                        cfg.update(loaded)
                except Exception:
                    pass
            return cfg

    def save_autopause_rules(self, actor_username: str, rules: Dict[str, Any]) -> Tuple[bool, str]:
        cfg = dict(DEFAULT_AUTOPAUSE_RULES)
        cfg.update(rules or {})
        with self._connect() as conn:
            conn.execute("INSERT INTO app_settings (key, value) VALUES ('autopause_rules', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(cfg, ensure_ascii=False),))
            self._write_audit(conn, actor_username, "SETTING_UPDATE", "app_settings", None, "autopause_rules", json.dumps(cfg, ensure_ascii=False))
        return True, "Autopause-Regeln gespeichert."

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

    def create_manual_backup(self, actor_username: str, target_dir: Optional[str] = None) -> Tuple[bool, str]:
        bdir = target_dir or get_default_backup_dir()
        os.makedirs(bdir, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        out_path = os.path.join(bdir, f"zeiterfassung_manual_{ts}.db")
        try:
            with self._connect() as src:
                dst = sqlite3.connect(out_path)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            with self._connect() as conn:
                self._write_audit(conn, actor_username, "DB_BACKUP", "database", None, out_path, "Manuelles Backup erstellt")
            return True, out_path
        except Exception as exc:
            return False, f"Backup fehlgeschlagen: {exc}"

    def authenticate_user(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        u = (username or "").strip()
        if not u or not password:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE is_active = 1 AND LOWER(username) = LOWER(?) LIMIT 1", (u,)).fetchone()
            if not row:
                return None
            if verify_password(password, row["password_hash"]):
                return dict(row)
        return None

    def list_locations(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM locations ORDER BY sort_order ASC, name ASC").fetchall()
            return [dict(r) for r in rows]

    def get_location_names(self) -> List[str]:
        return [r["name"] for r in self.list_locations()]

    def get_location_state(self, location_name: str) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT bundesland FROM locations WHERE name = ? LIMIT 1", ((location_name or "").strip(),)).fetchone()
            return (row["bundesland"] if row else "") or "Bundeseinheitlich (Bund)"

    def create_location(self, actor_username: str, name: str, bundesland: str = "Bundeseinheitlich (Bund)") -> Tuple[bool, str]:
        clean = (name or "").strip()
        if not clean:
            return False, "Standortname darf nicht leer sein."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                cur = conn.execute("INSERT INTO locations (name, bundesland, sort_order, created_at) VALUES (?, ?, 99, ?)", (clean, (bundesland or "Bundeseinheitlich (Bund)").strip(), now))
                self._write_audit(conn, actor_username, "LOC_CREATE", "location", cur.lastrowid, clean, f"Standort '{clean}' ({bundesland}) angelegt")
            return True, f"Standort '{clean}' angelegt."
        except sqlite3.IntegrityError:
            return False, f"Standort '{clean}' existiert bereits."

    def delete_location(self, actor_username: str, loc_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM locations WHERE id = ?", (loc_id,)).fetchone()
            if not row:
                return False, "Standort nicht gefunden."
            conn.execute("DELETE FROM locations WHERE id = ?", (loc_id,))
            self._write_audit(conn, actor_username, "LOC_DELETE", "location", loc_id, row["name"], "Standort gelöscht")
        return True, f"Standort '{row['name']}' gelöscht."

    def list_departments(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM departments ORDER BY sort_order ASC, name ASC").fetchall()
            return [dict(r) for r in rows]

    def get_department_names(self) -> List[str]:
        names = [r["name"] for r in self.list_departments()]
        return names if names else list(DEFAULT_AREAS)

    def create_department(self, actor_username: str, name: str, location_name: str = "") -> Tuple[bool, str]:
        clean = (name or "").strip()
        if not clean:
            return False, "Bereichsname darf nicht leer sein."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                cur = conn.execute("INSERT INTO departments (name, location_name, sort_order, created_at) VALUES (?, ?, 99, ?)", (clean, (location_name or "").strip(), now))
                self._write_audit(conn, actor_username, "DEPT_CREATE", "department", cur.lastrowid, clean, f"Bereich '{clean}' angelegt")
            return True, f"Bereich '{clean}' angelegt."
        except sqlite3.IntegrityError:
            return False, f"Bereich '{clean}' existiert bereits."

    def rename_department(self, actor_username: str, dept_id: int, new_name: str) -> Tuple[bool, str]:
        clean = (new_name or "").strip()
        if not clean:
            return False, "Neuer Bereichsname darf nicht leer sein."
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM departments WHERE id = ?", (dept_id,)).fetchone()
            if not row:
                return False, "Bereich nicht gefunden."
            old_name = row["name"]
            try:
                conn.execute("UPDATE departments SET name = ? WHERE id = ?", (clean, dept_id))
                conn.execute("UPDATE employees SET default_bereich = ? WHERE default_bereich = ?", (clean, old_name))
                conn.execute("UPDATE time_entries SET bereich = ? WHERE bereich = ?", (clean, old_name))
                self._write_audit(conn, actor_username, "DEPT_RENAME", "department", dept_id, clean, f"'{old_name}' -> '{clean}'")
                return True, f"Bereich '{old_name}' in '{clean}' umbenannt."
            except sqlite3.IntegrityError:
                return False, f"Bereich '{clean}' existiert bereits."

    def delete_department(self, actor_username: str, dept_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM departments WHERE id = ?", (dept_id,)).fetchone()
            if not row:
                return False, "Bereich nicht gefunden."
            conn.execute("DELETE FROM departments WHERE id = ?", (dept_id,))
            self._write_audit(conn, actor_username, "DEPT_DELETE", "department", dept_id, row["name"], "Bereich gelöscht")
        return True, f"Bereich '{row['name']}' gelöscht."

    def list_employees(self, include_inactive: bool = True, location_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM employees WHERE 1=1"
        params: List[Any] = []
        if not include_inactive:
            sql += " AND is_active = 1"
        if location_filter and location_filter != "Alle":
            sql += " AND location_name = ?"
            params.append(location_filter)
        sql += " ORDER BY nachname ASC, vorname ASC, id ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def find_employee_by_pos_nr(self, pos_nr: str) -> Optional[Dict[str, Any]]:
        clean = (pos_nr or "").strip().lower()
        if not clean:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM employees WHERE is_active = 1 AND LOWER(TRIM(pos_nr)) = ? LIMIT 1", (clean,)).fetchone()
            return dict(row) if row else None

    def _ensure_availability_schema(self, conn: sqlite3.Connection) -> bool:
        has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='employee_availability'").fetchone() is not None
        if not has_tbl:
            return False
        av_cols = {r[1] for r in conn.execute("PRAGMA table_info(employee_availability)").fetchall()}
        if "weekday_windows_json" not in av_cols:
            conn.execute("ALTER TABLE employee_availability ADD COLUMN weekday_windows_json TEXT NOT NULL DEFAULT ''")
        return True

    def create_employee(self, actor_username: str, data: Dict[str, Any]) -> Tuple[bool, str]:
        pos_nr = (data.get("pos_nr") or "").strip()
        nachname = (data.get("nachname") or "").strip()
        vorname = (data.get("vorname") or "").strip()
        psa_serial = (data.get("psa_serial") or "").strip()
        windows = data.get("weekday_windows") if isinstance(data.get("weekday_windows"), dict) else dict(DEFAULT_WEEKDAY_WINDOWS)
        if not nachname or not vorname:
            return False, "Nachname und Vorname sind Pflichtfelder."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO employees (pos_nr, nachname, vorname, wochenstunden, abwesenheitsstunden, default_bereich, default_subdept, location_name, psa_serial, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pos_nr,
                    nachname,
                    vorname,
                    float(data.get("wochenstunden", 40.0) or 40.0),
                    float(data.get("abwesenheitsstunden", 8.0) or 8.0),
                    (data.get("default_bereich") or "Bereich 1").strip(),
                    (data.get("default_subdept") or "").strip(),
                    (data.get("location_name") or "").strip(),
                    psa_serial,
                    int(data.get("is_active", 1)),
                    now,
                ),
            )
            emp_id = cur.lastrowid
            if self._ensure_availability_schema(conn):
                flags = derive_shift_flags_from_windows(windows)
                cols = list(flags.keys()) + ["assigned_serial", "weekday_windows_json"]
                vals = [flags[k] for k in flags.keys()] + [psa_serial, json.dumps(windows, ensure_ascii=False)]
                assignments = ", ".join(f"{c} = ?" for c in cols) + ", updated_at = ?"
                conn.execute(
                    f"INSERT INTO employee_availability (employee_id, {', '.join(cols)}, updated_at) VALUES (?, {', '.join(['?']*len(cols))}, ?) "
                    f"ON CONFLICT(employee_id) DO UPDATE SET {assignments}",
                    [emp_id] + vals + [now] + vals + [now],
                )
            self._write_audit(conn, actor_username, "EMP_CREATE", "employee", emp_id, f"{pos_nr} {nachname}, {vorname}", "Mitarbeiter angelegt")
        return True, f"Mitarbeiter '{nachname}, {vorname}' angelegt."

    def update_employee(self, actor_username: str, emp_id: int, data: Dict[str, Any]) -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            old = conn.execute("SELECT * FROM employees WHERE id = ?", (emp_id,)).fetchone()
            if not old:
                return False, "Mitarbeiter nicht gefunden."
            pos_nr = (data.get("pos_nr") or "").strip()
            nachname = (data.get("nachname") or "").strip()
            vorname = (data.get("vorname") or "").strip()
            psa_serial = (data.get("psa_serial") if "psa_serial" in data else (old["psa_serial"] if "psa_serial" in old.keys() else "") or "").strip()
            if not nachname or not vorname:
                return False, "Nachname und Vorname sind Pflichtfelder."
            conn.execute(
                "UPDATE employees SET pos_nr = ?, nachname = ?, vorname = ?, wochenstunden = ?, abwesenheitsstunden = ?, default_bereich = ?, default_subdept = ?, location_name = ?, psa_serial = ?, is_active = ? WHERE id = ?",
                (
                    pos_nr,
                    nachname,
                    vorname,
                    float(data.get("wochenstunden", old["wochenstunden"])),
                    float(data.get("abwesenheitsstunden", old["abwesenheitsstunden"])),
                    (data.get("default_bereich") or old["default_bereich"]).strip(),
                    (data.get("default_subdept") if "default_subdept" in data else (old["default_subdept"] if "default_subdept" in old.keys() else "") or "").strip(),
                    (data.get("location_name") or old["location_name"]).strip(),
                    psa_serial,
                    int(data.get("is_active", old["is_active"])),
                    emp_id,
                ),
            )
            if self._ensure_availability_schema(conn):
                windows = data.get("weekday_windows")
                if isinstance(windows, dict):
                    flags = derive_shift_flags_from_windows(windows)
                    cols = list(flags.keys()) + ["assigned_serial", "weekday_windows_json"]
                    vals = [flags[k] for k in flags.keys()] + [psa_serial, json.dumps(windows, ensure_ascii=False)]
                else:
                    cols = ["assigned_serial"]
                    vals = [psa_serial]
                assignments = ", ".join(f"{c} = ?" for c in cols) + ", updated_at = ?"
                conn.execute(
                    f"INSERT INTO employee_availability (employee_id, {', '.join(cols)}, updated_at) VALUES (?, {', '.join(['?']*len(cols))}, ?) "
                    f"ON CONFLICT(employee_id) DO UPDATE SET {assignments}",
                    [emp_id] + vals + [now] + vals + [now],
                )
            self._write_audit(conn, actor_username, "EMP_UPDATE", "employee", emp_id, f"{pos_nr} {nachname}, {vorname}", "Stammdaten aktualisiert", dict(old), data)
        return True, "Mitarbeiter aktualisiert."

    def get_employee_weekday_windows(self, emp_id: int) -> Dict[str, Dict[str, Any]]:
        out = {k: dict(v) for k, v in DEFAULT_WEEKDAY_WINDOWS.items()}
        with self._connect() as conn:
            if not self._ensure_availability_schema(conn):
                return out
            row = conn.execute("SELECT weekday_windows_json FROM employee_availability WHERE employee_id = ?", (emp_id,)).fetchone()
            if row and row["weekday_windows_json"]:
                try:
                    loaded = json.loads(row["weekday_windows_json"])
                    if isinstance(loaded, dict):
                        for k in out:
                            if isinstance(loaded.get(k), dict):
                                out[k].update(loaded[k])
                except Exception:
                    pass
        return out

    def delete_employee(self, actor_username: str, emp_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            old = conn.execute("SELECT * FROM employees WHERE id = ?", (emp_id,)).fetchone()
            if not old:
                return False, "Mitarbeiter nicht gefunden."
            conn.execute("DELETE FROM employees WHERE id = ?", (emp_id,))
            self._write_audit(conn, actor_username, "EMP_DELETE", "employee", emp_id, f"{old['pos_nr']} {old['nachname']}, {old['vorname']}", "Mitarbeiter gelöscht", dict(old))
        return True, "Mitarbeiter gelöscht."

    def list_employee_availabilities(self, location_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        emps = self.list_employees(include_inactive=False, location_filter=location_filter)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        out: List[Dict[str, Any]] = []
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='employee_availability'").fetchone() is not None
            for e in emps:
                row_dict: Dict[str, Any] = {
                    "employee_id": e["id"],
                    "pos_nr": e.get("pos_nr") or "",
                    "nachname": e.get("nachname") or "",
                    "vorname": e.get("vorname") or "",
                    "location_name": e.get("location_name") or "",
                    "default_bereich": e.get("default_bereich") or "",
                    "earliest_start": "",
                    "latest_end": "",
                    "medical_notes": "",
                    "assigned_serial": "",
                }
                for d in ["mo", "di", "mi", "do", "fr", "sa", "so"]:
                    for s in ["f", "s", "n"]:
                        row_dict[f"{d}_{s}"] = 1
                if has_tbl:
                    conn.execute("INSERT OR IGNORE INTO employee_availability (employee_id, updated_at) VALUES (?, ?)", (e["id"], now))
                    av = conn.execute("SELECT * FROM employee_availability WHERE employee_id = ?", (e["id"],)).fetchone()
                    if av:
                        for k in av.keys():
                            if k != "employee_id":
                                row_dict[k] = av[k]
                out.append(row_dict)
        return out

    def save_employee_availability(self, actor_username: str, employee_id: int, data: Dict[str, Any]) -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cols = [
            "mo_f", "mo_s", "mo_n",
            "di_f", "di_s", "di_n",
            "mi_f", "mi_s", "mi_n",
            "do_f", "do_s", "do_n",
            "fr_f", "fr_s", "fr_n",
            "sa_f", "sa_s", "sa_n",
            "so_f", "so_s", "so_n",
            "earliest_start", "latest_end", "medical_notes", "assigned_serial",
        ]
        vals = []
        for c in cols:
            if c in ("earliest_start", "latest_end", "medical_notes", "assigned_serial"):
                vals.append(str(data.get(c) or "").strip())
            else:
                vals.append(1 if int(data.get(c, 1) or 0) else 0)
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='employee_availability'").fetchone() is not None
            if not has_tbl:
                return False, "Tabelle employee_availability noch nicht vorhanden."
            assignments = ", ".join(f"{c} = ?" for c in cols) + ", updated_at = ?"
            conn.execute(
                f"INSERT INTO employee_availability (employee_id, {', '.join(cols)}, updated_at) VALUES (?, {', '.join(['?']*len(cols))}, ?) "
                f"ON CONFLICT(employee_id) DO UPDATE SET {assignments}",
                [employee_id] + vals + [now] + vals + [now],
            )
            emp = conn.execute("SELECT pos_nr, nachname, vorname FROM employees WHERE id = ?", (employee_id,)).fetchone()
            lbl = f"{emp['pos_nr']} {emp['nachname']}, {emp['vorname']}" if emp else f"MA #{employee_id}"
            self._write_audit(conn, actor_username, "EMP_UPDATE", "employee_availability", employee_id, lbl, "Einsatzmatrix aktualisiert")
        return True, "Einsatzmatrix gespeichert."

    # --- Fahrzeuge (Fuhrparkverwaltung) ---
    def list_vehicles(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vehicles'").fetchone() is not None
            if not has_tbl:
                return []
            rows = conn.execute("SELECT * FROM vehicles ORDER BY license_plate ASC, id ASC").fetchall()
            return [dict(r) for r in rows]

    def create_or_update_vehicle(self, actor_username: str, data: Dict[str, Any], vehicle_id: Optional[int] = None) -> Tuple[bool, str]:
        plate = (data.get("license_plate") or "").strip().upper()
        if not plate:
            return False, "Kennzeichen ist ein Pflichtfeld."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        w_cls = (data.get("weight_class") or "").strip()
        zgg_kg = int(data.get("zgg_kg", 3500) or 3500)
        seats = int(data.get("seats", 3) or 3)
        req_lic = (data.get("required_license") or "B").strip()
        def_fuel = (data.get("default_fuel_type") or "diesel").strip()
        status = (data.get("status") or "einsatzbereit").strip()
        odo_km = int(data.get("odometer_km", 0) or 0)

        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vehicles'").fetchone() is not None
            if not has_tbl:
                return False, "Fahrzeugtabelle noch nicht initialisiert."
            if vehicle_id:
                conn.execute(
                    """
                    UPDATE vehicles SET license_plate = ?, weight_class = ?, zgg_kg = ?, seats = ?,
                        required_license = ?, default_fuel_type = ?, status = ?, odometer_km = ?, odometer_updated_at = ?
                    WHERE id = ?
                    """,
                    (plate, w_cls, zgg_kg, seats, req_lic, def_fuel, status, odo_km, now, vehicle_id),
                )
                self._write_audit(conn, actor_username, "VEHICLE_UPDATE", "vehicle", vehicle_id, plate, f"Fahrzeug {plate} aktualisiert ({odo_km} km)")
                return True, f"Fahrzeug '{plate}' aktualisiert."
            try:
                cur = conn.execute(
                    """
                    INSERT INTO vehicles (
                        license_plate, weight_class, zgg_kg, seats, required_license,
                        default_fuel_type, status, odometer_km, odometer_updated_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (plate, w_cls, zgg_kg, seats, req_lic, def_fuel, status, odo_km, now, now),
                )
                self._write_audit(conn, actor_username, "VEHICLE_CREATE", "vehicle", cur.lastrowid, plate, f"Fahrzeug {plate} angelegt ({odo_km} km)")
                return True, f"Fahrzeug '{plate}' angelegt."
            except sqlite3.IntegrityError:
                return False, f"Kennzeichen '{plate}' existiert bereits."

    def delete_vehicle(self, actor_username: str, vehicle_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT license_plate FROM vehicles WHERE id = ?", (vehicle_id,)).fetchone()
            if not row:
                return False, "Fahrzeug nicht gefunden."
            conn.execute("DELETE FROM vehicles WHERE id = ?", (vehicle_id,))
            self._write_audit(conn, actor_username, "VEHICLE_DELETE", "vehicle", vehicle_id, row["license_plate"], "Fahrzeug gelöscht")
        return True, f"Fahrzeug '{row['license_plate']}' gelöscht."

    def record_vehicle_expense(self, actor_username: str, data: Dict[str, Any]) -> Tuple[bool, str]:
        veh_id = data.get("vehicle_id")
        if not veh_id:
            return False, "Bitte zuerst ein Fahrzeug auswählen oder anlegen."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        odo_km = int(data.get("odometer_km", 0) or 0)
        cc_code = (data.get("cost_center_code") or "").strip()
        cc_label = (data.get("cost_center_label") or "").strip()
        is_ext = 1 if data.get("is_external_cost_center") else 0
        fuel_type = (data.get("fuel_type") or "diesel").strip()
        qty = float(data.get("quantity", 0.0) or 0.0)
        unit = (data.get("quantity_unit") or "L").strip()
        total_price = float(data.get("total_price", 0.0) or 0.0)
        adblue_qty = float(data.get("adblue_qty", 0.0) or 0.0)
        adblue_price = float(data.get("adblue_price", 0.0) or 0.0)
        notes = (data.get("notes") or "").strip()

        with self._connect() as conn:
            veh = conn.execute("SELECT license_plate FROM vehicles WHERE id = ?", (veh_id,)).fetchone()
            if not veh:
                return False, "Fahrzeug nicht gefunden."
            cur = conn.execute(
                """
                INSERT INTO vehicle_expenses (
                    vehicle_id, occurred_at, odometer_km, receipt_no, cost_center_code,
                    cost_center_label, is_external_cost_center, notes, created_by
                ) VALUES (?, ?, ?, '', ?, ?, ?, ?, ?)
                """,
                (veh_id, now, odo_km, cc_code, cc_label, is_ext, notes, actor_username),
            )
            exp_id = cur.lastrowid
            if qty > 0 or total_price > 0:
                unit_p = (total_price / qty) if qty > 0 else 0.0
                conn.execute(
                    """
                    INSERT INTO vehicle_expense_items (
                        expense_id, category, fuel_type, quantity, quantity_unit, unit_price, total_price
                    ) VALUES (?, 'kraftstoff', ?, ?, ?, ?, ?)
                    """,
                    (exp_id, fuel_type, qty, unit, unit_p, total_price),
                )
            if adblue_qty > 0 or adblue_price > 0:
                ab_unit_p = (adblue_price / adblue_qty) if adblue_qty > 0 else 0.0
                conn.execute(
                    """
                    INSERT INTO vehicle_expense_items (
                        expense_id, category, fuel_type, quantity, quantity_unit, unit_price, total_price
                    ) VALUES (?, 'adblue', 'adblue', ?, 'L', ?, ?)
                    """,
                    (exp_id, adblue_qty, ab_unit_p, adblue_price),
                )
            if odo_km > 0:
                conn.execute(
                    """
                    INSERT INTO vehicle_odometer_logs (
                        vehicle_id, recorded_at, odometer_km, source, created_by
                    ) VALUES (?, ?, ?, 'tankung', ?)
                    """,
                    (veh_id, now, odo_km, actor_username),
                )
                conn.execute(
                    "UPDATE vehicles SET odometer_km = ?, odometer_updated_at = ? WHERE id = ?",
                    (odo_km, now, veh_id),
                )
            self._write_audit(
                conn, actor_username, "FLEET_EXPENSE_ADD", "vehicle_expense", exp_id,
                veh["license_plate"], f"Beleg #{exp_id}: {qty:.2f} {unit} ({total_price:.2f} EUR), AdBlue {adblue_qty:.2f} L",
            )
        return True, f"Beleg für {veh['license_plate']} übernommen."

    def list_vehicle_expenses(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vehicle_expenses'").fetchone() is not None
            if not has_tbl:
                return []
            rows = conn.execute(
                """
                SELECT ve.*, v.license_plate,
                    (SELECT COALESCE(SUM(quantity), 0) FROM vehicle_expense_items vei WHERE vei.expense_id = ve.id AND vei.category != 'adblue') AS fuel_qty,
                    (SELECT COALESCE(MAX(quantity_unit), 'L') FROM vehicle_expense_items vei WHERE vei.expense_id = ve.id AND vei.category != 'adblue') AS fuel_unit,
                    (SELECT COALESCE(SUM(total_price), 0) FROM vehicle_expense_items vei WHERE vei.expense_id = ve.id AND vei.category != 'adblue') AS fuel_price,
                    (SELECT COALESCE(SUM(quantity), 0) FROM vehicle_expense_items vei WHERE vei.expense_id = ve.id AND vei.category = 'adblue') AS adblue_qty,
                    (SELECT COALESCE(SUM(total_price), 0) FROM vehicle_expense_items vei WHERE vei.expense_id = ve.id AND vei.category = 'adblue') AS adblue_price
                FROM vehicle_expenses ve
                LEFT JOIN vehicles v ON v.id = ve.vehicle_id
                ORDER BY ve.id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Schlüsselverwaltung (assets) ---
    def list_keys(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assets'").fetchone() is not None
            if not has_tbl:
                return []
            rows = conn.execute("SELECT * FROM assets WHERE kind = 'key' ORDER BY name ASC, id ASC").fetchall()
            return [dict(r) for r in rows]

    def create_or_update_key(self, actor_username: str, data: Dict[str, Any], key_id: Optional[int] = None) -> Tuple[bool, str]:
        code = (data.get("serial_number") or "").strip()
        name = (data.get("name") or "").strip()
        if not name and not code:
            return False, "Bitte Bezeichnung oder Schlüsselkennung angeben."
        label = name or code
        status = (data.get("status") or "verfügbar").strip()
        notes = (data.get("notes") or "").strip()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assets'").fetchone() is not None
            if not has_tbl:
                return False, "Asset-/Schlüsseltabelle noch nicht initialisiert."
            if key_id:
                conn.execute(
                    "UPDATE assets SET name = ?, serial_number = ?, status = ?, notes = ? WHERE id = ?",
                    (label, code, status, notes, key_id),
                )
                self._write_audit(conn, actor_username, "KEY_UPDATE", "asset", key_id, label, f"Schlüssel aktualisiert ({status})")
                return True, f"Schlüssel '{label}' aktualisiert."
            cur = conn.execute(
                "INSERT INTO assets (kind, name, category, status, serial_number, notes, is_active, created_at) VALUES ('key', ?, 'Schlüssel', ?, ?, ?, 1, ?)",
                (label, status, code, notes, now),
            )
            self._write_audit(conn, actor_username, "KEY_CREATE", "asset", cur.lastrowid, label, f"Schlüssel angelegt ({status})")
            return True, f"Schlüssel '{label}' angelegt."

    def delete_key(self, actor_username: str, key_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM assets WHERE id = ?", (key_id,)).fetchone()
            if not row:
                return False, "Schlüssel nicht gefunden."
            conn.execute("DELETE FROM assets WHERE id = ?", (key_id,))
            self._write_audit(conn, actor_username, "KEY_DELETE", "asset", key_id, row["name"], "Schlüssel gelöscht")
        return True, f"Schlüssel '{row['name']}' gelöscht."

    # --- Tourenplanung (tour_templates) ---
    def list_tours(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tour_templates'").fetchone() is not None
            if not has_tbl:
                return []
            rows = conn.execute("SELECT * FROM tour_templates ORDER BY code ASC, name ASC, id ASC").fetchall()
            return [dict(r) for r in rows]

    def create_or_update_tour(self, actor_username: str, data: Dict[str, Any], tour_id: Optional[int] = None) -> Tuple[bool, str]:
        name = (data.get("name") or "").strip()
        if not name:
            return False, "Bitte einen Tourennamen angeben."
        code = (data.get("code") or name[:8]).strip()
        band = (data.get("shift_band") or "F").strip()
        p_start = (data.get("planned_start") or "06:00").strip()
        p_end = (data.get("planned_end") or "14:00").strip()
        buf_min = int(data.get("post_tour_buffer_min", 0) or 0)
        req_crew = int(data.get("required_crew", 2) or 2)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tour_templates'").fetchone() is not None
            if not has_tbl:
                return False, "Tourentabelle noch nicht initialisiert."
            if tour_id:
                conn.execute(
                    """
                    UPDATE tour_templates SET code = ?, name = ?, shift_band = ?, planned_start = ?,
                        planned_end = ?, post_tour_buffer_min = ?, required_crew = ?
                    WHERE id = ?
                    """,
                    (code, name, band, p_start, p_end, buf_min, req_crew, tour_id),
                )
                self._write_audit(conn, actor_username, "TOUR_UPDATE", "tour_template", tour_id, name, f"Tour {name} aktualisiert")
                return True, f"Tour '{name}' aktualisiert."
            cur = conn.execute(
                """
                INSERT INTO tour_templates (
                    code, name, shift_band, planned_start, planned_end,
                    post_tour_buffer_min, required_crew, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (code, name, band, p_start, p_end, buf_min, req_crew, now),
            )
            self._write_audit(conn, actor_username, "TOUR_CREATE", "tour_template", cur.lastrowid, name, f"Tour {name} ({band}, {p_start}-{p_end}) angelegt")
            return True, f"Tour '{name}' angelegt."

    def delete_tour(self, actor_username: str, tour_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM tour_templates WHERE id = ?", (tour_id,)).fetchone()
            if not row:
                return False, "Tour nicht gefunden."
            conn.execute("DELETE FROM tour_templates WHERE id = ?", (tour_id,))
            self._write_audit(conn, actor_username, "TOUR_DELETE", "tour_template", tour_id, row["name"], "Tour gelöscht")
        return True, f"Tour '{row['name']}' gelöscht."

    # --- Zeiterfassung & CSV-Export ---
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
        rules = self.get_autopause_rules()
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
                eff_pause = apply_autopause_minutes(open_row["kommen"], now_hm, int(open_row["pause_min"] or 0), rules=rules)
                net_min = calc_net_minutes(open_row["kommen"], now_hm, int(open_row["pause_min"] or 0), autopause_rules=rules)
                conn.execute("UPDATE time_entries SET gehen = ?, pause_min = ?, net_minutes = ?, updated_at = ? WHERE id = ?", (now_hm, eff_pause, net_min, now_ts, open_row["id"]))
                return "ok", f"2. Scan (GEHEN {now_hm}): {emp['nachname']}, {emp['vorname']}"
            conn.execute(
                "INSERT INTO time_entries (employee_id, work_date, bereich, entry_type, kommen, gehen, pause_min, absence_type, net_minutes, note, is_modified, needs_clarification, created_at, updated_at) VALUES (?, ?, 'in Klärung', 'SHIFT', ?, '', 0, '', 0, 'in Klärung: Mehrfach-/Zusatzscan', 0, 1, ?, ?)",
                (eid, d_str, now_hm, now_ts, now_ts),
            )
            return "manual", f"in Klärung ({emp['nachname']}, {emp['vorname']}): Zusatzscan {now_hm} markiert."

    def list_day_entries(self, work_date: str, location_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = """
            SELECT te.*, e.pos_nr, e.nachname, e.vorname, e.location_name
            FROM time_entries te
            JOIN employees e ON e.id = te.employee_id
            WHERE te.work_date = ?
        """
        params: List[Any] = [work_date]
        if location_filter and location_filter != "Alle":
            sql += " AND e.location_name = ?"
            params.append(location_filter)
        sql += " ORDER BY e.nachname ASC, e.vorname ASC, te.id ASC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def create_shift_entry(self, actor_username: str, employee_id: int, work_date: str, bereich: str, kommen: str, gehen: str = "", pause_min: int = 0, note: str = "") -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rules = self.get_autopause_rules()
        eff_pause = apply_autopause_minutes(kommen, gehen, pause_min, rules=rules) if (gehen or "").strip() else max(0, int(pause_min or 0))
        net_min = calc_net_minutes(kommen, gehen, pause_min, autopause_rules=rules) if (gehen or "").strip() else 0
        with self._connect() as conn:
            emp = conn.execute("SELECT pos_nr, nachname, vorname FROM employees WHERE id = ?", (employee_id,)).fetchone()
            if not emp:
                return False, "Mitarbeiter nicht gefunden."
            conn.execute(
                "INSERT INTO time_entries (employee_id, work_date, bereich, entry_type, kommen, gehen, pause_min, absence_type, net_minutes, note, is_modified, needs_clarification, created_at, updated_at) VALUES (?, ?, ?, 'SHIFT', ?, ?, ?, '', ?, ?, 0, 0, ?, ?)",
                (employee_id, work_date, bereich, kommen.strip(), (gehen or "").strip(), eff_pause, net_min, (note or "").strip(), now, now),
            )
            self._write_audit(conn, actor_username, "ENTRY_UPDATE", "time_entry", None, f"{emp['nachname']}, {emp['vorname']} ({work_date})", f"Dienst {kommen}-{gehen or 'offen'}")
        return True, "Dienst eingetragen."

    def clock_out_shift_entry(self, actor_username: str, entry_id: int, gehen: str, pause_min: int = 0) -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rules = self.get_autopause_rules()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM time_entries WHERE id = ?", (entry_id,)).fetchone()
            if not row:
                return False, "Buchung nicht gefunden."
            eff_pause = apply_autopause_minutes(row["kommen"], gehen, pause_min, rules=rules)
            net_min = calc_net_minutes(row["kommen"], gehen, pause_min, autopause_rules=rules)
            conn.execute("UPDATE time_entries SET gehen = ?, pause_min = ?, net_minutes = ?, updated_at = ? WHERE id = ?", (gehen.strip(), eff_pause, net_min, now, entry_id))
            self._write_audit(conn, actor_username, "ENTRY_UPDATE", "time_entry", entry_id, f"Buchung #{entry_id}", f"Ausgestempelt {gehen}")
        return True, "Ausgestempelt."

    def upsert_absence_range(self, actor_username: str, employee_id: int, date_from: str, date_to: str, absence_type: str, skip_weekends: bool = True, note: str = "") -> Tuple[bool, str]:
        d0 = datetime.strptime(date_from, "%Y-%m-%d").date()
        d1 = datetime.strptime(date_to, "%Y-%m-%d").date()
        if d1 < d0:
            return False, "Bis-Datum liegt vor Von-Datum."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        count = 0
        with self._connect() as conn:
            emp = conn.execute("SELECT abwesenheitsstunden, nachname, vorname FROM employees WHERE id = ?", (employee_id,)).fetchone()
            if not emp:
                return False, "Mitarbeiter nicht gefunden."
            net_mins = int(round(float(emp["abwesenheitsstunden"] or 8.0) * 60))
            cur = d0
            while cur <= d1:
                if not (skip_weekends and cur.weekday() >= 5):
                    ds = cur.strftime("%Y-%m-%d")
                    conn.execute("DELETE FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'ABSENCE'", (employee_id, ds))
                    conn.execute(
                        "INSERT INTO time_entries (employee_id, work_date, bereich, entry_type, kommen, gehen, pause_min, absence_type, net_minutes, note, is_modified, needs_clarification, created_at, updated_at) VALUES (?, ?, 'Abwesenheit', 'ABSENCE', '', '', 0, ?, ?, ?, 0, 0, ?, ?)",
                        (employee_id, ds, absence_type, net_mins, (note or "").strip(), now, now),
                    )
                    count += 1
                cur += timedelta(days=1)
            self._write_audit(conn, actor_username, "ENTRY_UPDATE", "time_entry", employee_id, f"{emp['nachname']}, {emp['vorname']}", f"{absence_type} ({count} Tag(e))")
        return True, f"{absence_type} für {count} Tag(e) eingetragen."

    def update_entry(self, actor_username: str, entry_id: int, payload: Dict[str, Any]) -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rules = self.get_autopause_rules()
        with self._connect() as conn:
            old = conn.execute("SELECT * FROM time_entries WHERE id = ?", (entry_id,)).fetchone()
            if not old:
                return False, "Datensatz nicht gefunden."
            etype = payload.get("entry_type", old["entry_type"])
            bereich = payload.get("bereich", old["bereich"])
            kommen = (payload.get("kommen") or "").strip() if etype == "SHIFT" else ""
            gehen = (payload.get("gehen") or "").strip() if etype == "SHIFT" else ""
            raw_pause = int(payload.get("pause_min", old["pause_min"]) or 0) if etype == "SHIFT" else 0
            abs_type = (payload.get("absence_type") or "") if etype == "ABSENCE" else ""
            note = (payload.get("note") or "").strip()
            clear_clar = bool(payload.get("clear_clarification", False))
            needs_clar = 0 if clear_clar else int(old["needs_clarification"] or 0)
            if etype == "SHIFT":
                pause_min = apply_autopause_minutes(kommen, gehen, raw_pause, rules=rules) if gehen else raw_pause
                net_min = calc_net_minutes(kommen, gehen, raw_pause, autopause_rules=rules) if gehen else 0
            else:
                emp = conn.execute("SELECT abwesenheitsstunden FROM employees WHERE id = ?", (old["employee_id"],)).fetchone()
                pause_min = 0
                net_min = int(round(float(emp["abwesenheitsstunden"] if emp else 8.0) * 60))
            conn.execute(
                "UPDATE time_entries SET entry_type = ?, bereich = ?, kommen = ?, gehen = ?, pause_min = ?, absence_type = ?, net_minutes = ?, note = ?, is_modified = 1, needs_clarification = ?, updated_at = ? WHERE id = ?",
                (etype, bereich, kommen, gehen, pause_min, abs_type, net_min, note, needs_clar, now, entry_id),
            )
            self._write_audit(conn, actor_username, "ENTRY_UPDATE", "time_entry", entry_id, f"Eintrag #{entry_id}", "Manuelle Korrektur gespeichert", dict(old), payload)
        return True, "Änderung gespeichert."

    def delete_entry(self, actor_username: str, entry_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            old = conn.execute("SELECT * FROM time_entries WHERE id = ?", (entry_id,)).fetchone()
            if not old:
                return False, "Datensatz nicht gefunden."
            conn.execute("DELETE FROM time_entries WHERE id = ?", (entry_id,))
            self._write_audit(conn, actor_username, "ENTRY_DELETE", "time_entry", entry_id, f"Eintrag #{entry_id}", "Buchung gelöscht", dict(old))
        return True, "Buchung gelöscht."

    def get_month_overview(self, year: int, month: int, location_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        days_in_month = calendar.monthrange(year, month)[1]
        prefix = f"{year:04d}-{month:02d}-"
        emps = self.list_employees(include_inactive=False, location_filter=location_filter)
        with self._connect() as conn:
            entries = conn.execute("SELECT * FROM time_entries WHERE work_date LIKE ? ORDER BY work_date ASC, id ASC", (prefix + "%",)).fetchall()
        by_emp: Dict[int, List[sqlite3.Row]] = {e["id"]: [] for e in emps}
        for r in entries:
            if r["employee_id"] in by_emp:
                by_emp[r["employee_id"]].append(r)

        result: List[Dict[str, Any]] = []
        for e in emps:
            day_cells: Dict[int, Dict[str, Any]] = {}
            total_mins = 0
            for r in by_emp[e["id"]]:
                try:
                    d_num = int(r["work_date"].split("-")[2])
                except Exception:
                    continue
                cell = day_cells.setdefault(d_num, {"label": "", "mins": 0, "is_modified": 0, "needs_clarification": 0})
                if r["entry_type"] == "ABSENCE":
                    k = ABWESENHEITS_KUERZEL.get(r["absence_type"] or "", (r["absence_type"] or "ABW")[:2].upper())
                    cell["label"] = k
                    cell["mins"] += int(r["net_minutes"] or 0)
                else:
                    k_time = r["kommen"] or ""
                    g_time = r["gehen"] or "offen"
                    txt = f"{k_time}-{g_time}" if k_time else g_time
                    cell["label"] = f"{cell['label']} | {txt}".strip(" |")
                    cell["mins"] += int(r["net_minutes"] or 0)
                if int(r["is_modified"] or 0) == 1:
                    cell["is_modified"] = 1
                if int(r["needs_clarification"] or 0) == 1:
                    cell["needs_clarification"] = 1
                total_mins += int(r["net_minutes"] or 0)

            workdays = count_workdays_in_month(year, month, state=self.get_location_state(e.get("location_name") or "Bundeseinheitlich (Bund)"))
            daily_target_h = float(e.get("wochenstunden") or 40.0) / 5.0
            soll_h = workdays * daily_target_h
            ist_h = total_mins / 60.0
            result.append({
                "employee": e,
                "days_in_month": days_in_month,
                "day_cells": day_cells,
                "total_minutes": total_mins,
                "soll_hours": soll_h,
                "diff_hours": ist_h - soll_h,
            })
        return result

    def get_export_templates(self) -> Dict[str, Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'export_templates'").fetchone()
            out = dict(DEFAULT_EXPORT_TEMPLATES)
            if row and row["value"]:
                try:
                    loaded = json.loads(row["value"])
                    if isinstance(loaded, dict):
                        out.update(loaded)
                except Exception:
                    pass
            return out

    def save_export_template(self, actor_username: str, name: str, tpl: Dict[str, Any]) -> Tuple[bool, str]:
        clean = (name or "").strip()
        if not clean:
            return False, "Vorlagenname darf nicht leer sein."
        all_tpls = self.get_export_templates()
        all_tpls[clean] = tpl
        with self._connect() as conn:
            conn.execute("INSERT INTO app_settings (key, value) VALUES ('export_templates', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(all_tpls, ensure_ascii=False),))
            self._write_audit(conn, actor_username, "SETTING_UPDATE", "export_template", None, clean, "CSV-Exportvorlage gespeichert")
        return True, f"Vorlage '{clean}' gespeichert."

    def export_composer_csv(self, out_csv_path: str, tpl: Dict[str, Any], work_date: Optional[str] = None, year: Optional[int] = None, month: Optional[int] = None, location_filter: Optional[str] = None) -> Tuple[bool, str]:
        os.makedirs(os.path.dirname(os.path.abspath(out_csv_path)), exist_ok=True)
        delim = tpl.get("delimiter", ";") if tpl.get("delimiter", ";") in (";", ",") else ";"
        inc_hdr = bool(tpl.get("include_header", True))
        specs = tpl.get("column_specs") or [{"field": c, "header": c, "fixed_value": ""} for c in (tpl.get("columns") or [])]
        mode = tpl.get("mode", "entries")
        date_fmt = tpl.get("date_format", "DD.MM.YYYY")
        time_fmt = tpl.get("time_format", "HH:MM")
        fixed_global = str(tpl.get("fixed_value") or "")

        def fmt_date(ds: str) -> str:
            if not ds or len(ds) != 10:
                return ds or ""
            if date_fmt == "YYYY-MM-DD":
                return ds
            y, m, d = ds.split("-")
            return f"{d}.{m}.{y}"

        def fmt_net(mins: int) -> str:
            if time_fmt == "DEC":
                return f"{(mins or 0) / 60.0:.2f}".replace(".", ",")
            return format_minutes_as_hours(mins or 0)

        rows_out: List[List[str]] = []
        if mode == "monthly" and year and month:
            ov = self.get_month_overview(year, month, location_filter=location_filter)
            for item in ov:
                emp = item["employee"]
                rec = {
                    "pos_nr": emp.get("pos_nr", ""),
                    "nachname": emp.get("nachname", ""),
                    "vorname": emp.get("vorname", ""),
                    "work_date": f"{month:02d}/{year}",
                    "bereich": emp.get("default_bereich", ""),
                    "entry_type": "MONTH",
                    "kommen": "",
                    "gehen": "",
                    "pause_min": "0",
                    "absence_type": "",
                    "net_hhmm": format_minutes_as_hours(item["total_minutes"]),
                    "net_hours_dec": f"{item['total_minutes'] / 60.0:.2f}".replace(".", ","),
                    "note": "",
                    "fixed_empty": fixed_global,
                }
                rows_out.append([str(rec.get(s["field"], s.get("fixed_value") or "")) for s in specs])
        else:
            d_target = work_date or datetime.now().strftime("%Y-%m-%d")
            entries = self.list_day_entries(d_target, location_filter=location_filter)
            for r in entries:
                rec = {
                    "pos_nr": r.get("pos_nr", ""),
                    "nachname": r.get("nachname", ""),
                    "vorname": r.get("vorname", ""),
                    "work_date": fmt_date(r.get("work_date", "")),
                    "bereich": r.get("bereich", ""),
                    "entry_type": r.get("entry_type", ""),
                    "kommen": r.get("kommen", ""),
                    "gehen": r.get("gehen", ""),
                    "pause_min": str(r.get("pause_min", 0)),
                    "absence_type": r.get("absence_type", ""),
                    "net_hhmm": fmt_net(int(r.get("net_minutes") or 0)),
                    "net_hours_dec": f"{int(r.get('net_minutes') or 0) / 60.0:.2f}".replace(".", ","),
                    "note": r.get("note", ""),
                    "fixed_empty": fixed_global,
                }
                row_vals = []
                for s in specs:
                    fld = s["field"]
                    if fld == "fixed_empty":
                        row_vals.append(str(s.get("fixed_value") or fixed_global))
                    else:
                        row_vals.append(str(rec.get(fld, "")))
                rows_out.append(row_vals)

        with open(out_csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=delim)
            if inc_hdr:
                writer.writerow([s.get("header") or s["field"] for s in specs])
            writer.writerows(rows_out)
        return True, f"CSV exportiert ({len(rows_out)} Zeile(n)):\n{out_csv_path}"

    def list_audit_logs(self, limit: int = 300) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
            return [dict(r) for r in rows]

    def list_crew_compatibility_pairs(self):
        pairs = {}
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='branch_crew_matrix'").fetchone() is not None
            if not has_tbl:
                return pairs
            for r in conn.execute("SELECT emp_a_id, emp_b_id, state, reason FROM branch_crew_matrix").fetchall():
                a, b = min(int(r["emp_a_id"]), int(r["emp_b_id"])), max(int(r["emp_a_id"]), int(r["emp_b_id"]))
                if a != b:
                    pairs[(a, b)] = {"state": r["state"], "reason": r["reason"] or ""}
        return pairs

    def save_crew_compatibility_pair(self, actor_username: str, emp_a_id: int, emp_b_id: int, state: str, reason: str = ""):
        if emp_a_id == emp_b_id:
            return False, "Gleiche Person kann nicht gegen sich selbst gesetzt werden."
        a_id, b_id = min(int(emp_a_id), int(emp_b_id)), max(int(emp_a_id), int(emp_b_id))
        st = state if state in ("ok", "qual", "conflict") else "ok"
        clean_reason = (reason or "").strip()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='branch_crew_matrix'").fetchone() is not None
            if not has_tbl:
                return False, "Tabelle branch_crew_matrix noch nicht vorhanden."
            conn.execute(
                """
                INSERT INTO branch_crew_matrix (branch_id, emp_a_id, emp_b_id, state, reason, updated_at)
                VALUES (NULL, ?, ?, ?, ?, ?)
                ON CONFLICT(branch_id, emp_a_id, emp_b_id) DO UPDATE SET
                    state = excluded.state, reason = excluded.reason, updated_at = excluded.updated_at
                """,
                (a_id, b_id, st, clean_reason, now),
            )
            self._write_audit(conn, actor_username, "EMP_UPDATE", "branch_crew_matrix", None, f"MA #{a_id} ↔ MA #{b_id}", f"Status: {st} ({clean_reason})")
        return True, "Kompatibilitätsmatrix gespeichert."

    def list_subdepartments(self, department_id: Optional[int] = None, department_name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            sql = """
                SELECT s.*, d.name AS department_name
                FROM department_subitems s
                JOIN departments d ON d.id = s.department_id
                WHERE 1=1
            """
            params: List[Any] = []
            if department_id is not None:
                sql += " AND s.department_id = ?"
                params.append(int(department_id))
            if department_name and department_name != "Alle":
                sql += " AND d.name = ?"
                params.append(department_name.strip())
            sql += " ORDER BY d.name ASC, s.sort_order ASC, s.name ASC"
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def get_subdepartment_names(self, department_name: Optional[str] = None) -> List[str]:
        rows = self.list_subdepartments(department_name=department_name)
        seen: List[str] = []
        for r in rows:
            nm = (r.get("name") or "").strip()
            if nm and nm not in seen:
                seen.append(nm)
        return seen

    def create_subdepartment(self, actor_username: str, department_id: int, name: str) -> Tuple[bool, str]:
        clean = (name or "").strip()
        if not clean:
            return False, "Name der Unterabteilung darf nicht leer sein."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                dept = conn.execute("SELECT name FROM departments WHERE id = ?", (int(department_id),)).fetchone()
                if not dept:
                    return False, "Übergeordneter Bereich nicht gefunden."
                cur = conn.execute(
                    "INSERT INTO department_subitems (department_id, name, sort_order, created_at) VALUES (?, ?, 99, ?)",
                    (int(department_id), clean, now),
                )
                self._write_audit(conn, actor_username, "SUBDEPT_CREATE", "department_subitem", cur.lastrowid, f"{dept['name']} / {clean}", f"Unterabteilung '{clean}' angelegt")
            return True, f"Unterabteilung '{clean}' unter '{dept['name']}' angelegt."
        except sqlite3.IntegrityError:
            return False, f"Unterabteilung '{clean}' existiert in diesem Bereich bereits."

    def rename_subdepartment(self, actor_username: str, subdept_id: int, new_name: str) -> Tuple[bool, str]:
        clean = (new_name or "").strip()
        if not clean:
            return False, "Neuer Name darf nicht leer sein."
        with self._connect() as conn:
            row = conn.execute("SELECT name, department_id FROM department_subitems WHERE id = ?", (int(subdept_id),)).fetchone()
            if not row:
                return False, "Unterabteilung nicht gefunden."
            old_name = row["name"]
            try:
                conn.execute("UPDATE department_subitems SET name = ? WHERE id = ?", (clean, int(subdept_id)))
                conn.execute("UPDATE employees SET default_subdept = ? WHERE default_subdept = ?", (clean, old_name))
                conn.execute("UPDATE shift_plan_entries SET subdept = ? WHERE subdept = ?", (clean, old_name))
                self._write_audit(conn, actor_username, "SUBDEPT_RENAME", "department_subitem", int(subdept_id), clean, f"'{old_name}' -> '{clean}'")
                return True, f"Unterabteilung '{old_name}' in '{clean}' umbenannt."
            except sqlite3.IntegrityError:
                return False, f"Unterabteilung '{clean}' existiert in diesem Bereich bereits."

    def delete_subdepartment(self, actor_username: str, subdept_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM department_subitems WHERE id = ?", (int(subdept_id),)).fetchone()
            if not row:
                return False, "Unterabteilung nicht gefunden."
            conn.execute("DELETE FROM department_subitems WHERE id = ?", (int(subdept_id),))
            self._write_audit(conn, actor_username, "SUBDEPT_DELETE", "department_subitem", int(subdept_id), row["name"], "Unterabteilung gelöscht")
        return True, f"Unterabteilung '{row['name']}' gelöscht."

    # --- Dienstplanung (Orientierungs-Vorplanung + freies Nachschieben / Verschieben) ---
    def suggest_shift_plan_candidates(
        self,
        plan_date: str,
        shift_band: str,
        bereich: str,
        subdept: str = "",
        location_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        band = shift_band if shift_band in ("F", "S", "N") else "F"
        try:
            wd_idx = datetime.strptime(plan_date, "%Y-%m-%d").weekday()
        except ValueError:
            wd_idx = 0
        day_key = ["mo", "di", "mi", "do", "fr", "sa", "so"][wd_idx]
        flag_col = f"{day_key}_{band.lower()}"

        av_list = self.list_employee_availabilities(location_filter=location_filter)
        pairs = self.list_crew_compatibility_pairs()
        with self._connect() as conn:
            absent_ids = {
                int(r["employee_id"])
                for r in conn.execute(
                    "SELECT employee_id FROM time_entries WHERE work_date = ? AND entry_type = 'ABSENCE'",
                    (plan_date,),
                ).fetchall()
            }
            already_ids = {
                int(r["employee_id"])
                for r in conn.execute(
                    "SELECT employee_id FROM shift_plan_entries WHERE plan_date = ? AND shift_band = ?",
                    (plan_date, band),
                ).fetchall()
            }

        emp_map = {int(e["id"]): e for e in self.list_employees(include_inactive=False)}
        selected: List[Dict[str, Any]] = []
        notes: List[str] = []
        for av in av_list:
            eid = int(av["employee_id"])
            if eid in absent_ids or eid in already_ids:
                continue
            emp = emp_map.get(eid) or {}
            emp_bereich = (emp.get("default_bereich") or av.get("default_bereich") or "").strip()
            emp_sub = (emp.get("default_subdept") or "").strip()
            if bereich and bereich != "Alle" and emp_bereich != bereich:
                continue
            if subdept and subdept != "Alle" and emp_sub != subdept:
                continue
            if not int(av.get(flag_col, 1) or 0):
                continue

            has_conflict = False
            qual_hint = ""
            for chosen in selected:
                cid = int(chosen["employee_id"])
                pkey = (min(eid, cid), max(eid, cid))
                pinfo = pairs.get(pkey)
                if not pinfo:
                    continue
                if pinfo.get("state") == "conflict":
                    has_conflict = True
                    notes.append(f"Konflikt übersprungen: {av['nachname']} ↔ {chosen['nachname']}")
                    break
                if pinfo.get("state") == "qual":
                    qual_hint = pinfo.get("reason") or "Qualifikationshinweis"
            if has_conflict:
                continue
            selected.append({
                "employee_id": eid,
                "pos_nr": av.get("pos_nr") or "",
                "nachname": av.get("nachname") or "",
                "vorname": av.get("vorname") or "",
                "default_bereich": emp_bereich,
                "default_subdept": emp_sub,
                "location_name": emp.get("location_name") or "",
                "note": qual_hint or "Vorplanung (Orientierung)",
            })
        return {"candidates": selected, "notes": notes}

    def list_shift_plan_entries(
        self,
        plan_date: str,
        shift_band: Optional[str] = None,
        location_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = """
            SELECT sp.*, e.pos_nr, e.nachname, e.vorname, e.default_bereich, e.default_subdept, e.location_name
            FROM shift_plan_entries sp
            JOIN employees e ON e.id = sp.employee_id
            WHERE sp.plan_date = ?
        """
        params: List[Any] = [plan_date]
        if shift_band and shift_band in ("F", "S", "N"):
            sql += " AND sp.shift_band = ?"
            params.append(shift_band)
        if location_filter and location_filter != "Alle":
            sql += " AND e.location_name = ?"
            params.append(location_filter)
        sql += " ORDER BY sp.shift_band ASC, sp.bereich ASC, sp.subdept ASC, e.nachname ASC, e.vorname ASC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def upsert_shift_plan_entry(
        self,
        actor_username: str,
        plan_date: str,
        shift_band: str,
        employee_id: int,
        bereich: str,
        subdept: str = "",
        source: str = "manual",
        note: str = "",
    ) -> Tuple[bool, str]:
        band = shift_band if shift_band in ("F", "S", "N") else "F"
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            emp = conn.execute("SELECT pos_nr, nachname, vorname FROM employees WHERE id = ?", (int(employee_id),)).fetchone()
            if not emp:
                return False, "Mitarbeiter nicht gefunden."
            conn.execute(
                """
                INSERT INTO shift_plan_entries (plan_date, shift_band, bereich, subdept, employee_id, source, note, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(plan_date, shift_band, employee_id) DO UPDATE SET
                    bereich = excluded.bereich,
                    subdept = excluded.subdept,
                    source = excluded.source,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (plan_date, band, (bereich or "").strip(), (subdept or "").strip(), int(employee_id), source, (note or "").strip(), now),
            )
            target_lbl = f"{emp['nachname']}, {emp['vorname']} ({plan_date} {band})"
            dest_lbl = f"{bereich} / {subdept}".strip(" /")
            self._write_audit(conn, actor_username, "SHIFT_PLAN_SAVE", "shift_plan", int(employee_id), target_lbl, f"Zugewiesen: {dest_lbl} ({source})")
        return True, "Dienstplan-Eintrag gespeichert."

    def delete_shift_plan_entry(self, actor_username: str, plan_entry_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM shift_plan_entries WHERE id = ?", (int(plan_entry_id),)).fetchone()
            if not row:
                return False, "Eintrag nicht gefunden."
            conn.execute("DELETE FROM shift_plan_entries WHERE id = ?", (int(plan_entry_id),))
            self._write_audit(conn, actor_username, "SHIFT_PLAN_SAVE", "shift_plan", int(plan_entry_id), f"Plan #{plan_entry_id}", "Aus Schichtplan entfernt")
        return True, "Eintrag aus dem Dienstplan entfernt."

    def import_employees_from_csv(
        self,
        actor_username: str,
        csv_path: str,
        default_bereich_fallback: str = "Bereich 1",
        default_location_fallback: str = "",
    ) -> Tuple[bool, str, int]:
        if not csv_path or not os.path.exists(csv_path):
            return False, "CSV-Datei wurde nicht gefunden.", 0

        raw_bytes = None
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                with open(csv_path, "r", encoding=enc) as f:
                    raw_bytes = f.read()
                break
            except UnicodeDecodeError:
                continue
        if raw_bytes is None:
            return False, "Zeichenkodierung der CSV-Datei konnte nicht gelesen werden.", 0

        sample = raw_bytes[:2048]
        delim = ";" if sample.count(";") >= sample.count(",") else ","
        reader = csv.DictReader(io.StringIO(raw_bytes), delimiter=delim)
        if not reader.fieldnames:
            return False, "CSV-Datei enthält keine Kopfzeile.", 0

        field_map = { (h or "").strip().lower(): h for h in reader.fieldnames if h }

        def pick(row: Dict[str, Any], candidates: List[str], default: str = "") -> str:
            for cand in candidates:
                orig_key = field_map.get(cand.lower())
                if orig_key is not None and row.get(orig_key) is not None:
                    val = str(row.get(orig_key) or "").strip()
                    if val != "":
                        return val
            return default

        existing_depts = {d["name"] for d in self.list_departments()}
        existing_locs = {l["name"] for l in self.list_locations()}
        imported_count = 0
        skipped_count = 0

        for row in reader:
            if not any((str(v or "").strip() for v in row.values())):
                continue
            pos_nr = pick(row, ["personalnummer", "pos", "pos_nr", "pnr", "persnr"], "")
            nachname = pick(row, ["name", "nachname", "lastname", "surname"], "")
            vorname = pick(row, ["vorname", "firstname"], "")
            bereich = pick(row, ["abteilung", "bereich", "default_bereich", "department"], default_bereich_fallback or "Bereich 1")
            subdept = pick(row, ["unterabteilung", "subdept", "default_subdept"], "")
            loc_name = pick(row, ["standort", "location", "location_name"], default_location_fallback or "")
            psa_serial = pick(row, ["seriennummer psa", "psa_serial", "serial", "psa"], "")
            wstd_raw = pick(row, ["wochenstunden", "wochenstd", "wochenstd.", "weekly_hours"], "40")
            astd_raw = pick(row, ["abwesenheitsstunden", "abwesenheitsstd", "absence_hours"], "8")

            if not nachname and not vorname:
                skipped_count += 1
                continue
            if not nachname:
                nachname = vorname
            if not vorname:
                vorname = "-"

            try:
                wstd = float(wstd_raw.replace(",", "."))
            except ValueError:
                wstd = 40.0
            try:
                astd = float(astd_raw.replace(",", "."))
            except ValueError:
                astd = 8.0

            if bereich and bereich not in existing_depts:
                ok_d, _ = self.create_department(actor_username, bereich, location_name=loc_name)
                if ok_d:
                    existing_depts.add(bereich)

            if loc_name and loc_name not in existing_locs:
                ok_l, _ = self.create_location(actor_username, loc_name)
                if ok_l:
                    existing_locs.add(loc_name)

            ok, _ = self.create_employee(
                actor_username,
                {
                    "pos_nr": pos_nr,
                    "nachname": nachname,
                    "vorname": vorname,
                    "wochenstunden": wstd,
                    "abwesenheitsstunden": astd,
                    "default_bereich": bereich,
                    "default_subdept": subdept,
                    "location_name": loc_name,
                    "psa_serial": psa_serial,
                },
            )
            if ok:
                imported_count += 1
            else:
                skipped_count += 1

        if imported_count > 0:
            with self._connect() as conn:
                self._write_audit(
                    conn,
                    actor_username,
                    "CSV_IMPORT",
                    "employees",
                    None,
                    os.path.basename(csv_path),
                    f"{imported_count} Mitarbeiter importiert ({skipped_count} übersprungen)",
                )

        if imported_count == 0:
            return False, f"Keine Mitarbeiter importiert ({skipped_count} Zeile(n) übersprungen). Bitte Kopfzeile prüfen.", 0
        return True, f"{imported_count} Mitarbeiter aus CSV importiert ({skipped_count} übersprungen).", imported_count


    # --- Zeitfenster-Schnittmenge (inkl. Mitternachtsübergang) ---
    @staticmethod
    def _window_to_segments(start_hhmm: str, end_hhmm: str) -> List[Tuple[int, int]]:
        s = _parse_window_minutes(start_hhmm, is_end=False)
        e = _parse_window_minutes(end_hhmm, is_end=True)
        if s is None or e is None:
            return []
        if e == s:
            return [(0, 1440)]
        if e < s:
            return [(s, 1440 + e)]
        return [(s, e)]

    @staticmethod
    def _fmt_seg_time(minute_val: int) -> str:
        m = int(minute_val) % 1440
        return f"{m // 60:02d}:{m % 60:02d}"

    @classmethod
    def compute_shift_coverage(
        cls,
        avail_from: str,
        avail_to: str,
        shift_start: str,
        shift_end: str,
    ) -> Dict[str, Any]:
        sh_segs = cls._window_to_segments(shift_start, shift_end)
        if not sh_segs:
            return {"state": "none", "cover_start": "", "cover_end": "", "missing": []}
        s0, s1 = sh_segs[0]
        av_s = _parse_window_minutes(avail_from, is_end=False)
        av_e = _parse_window_minutes(avail_to, is_end=True)
        if av_s is None or av_e is None:
            return {"state": "none", "cover_start": "", "cover_end": "", "missing": [(s0, s1)]}
        if av_e <= av_s:
            av_segs = [(av_s, 1440 + av_e)]
        else:
            av_segs = [(av_s, av_e), (1440 + av_s, 1440 + av_e)]

        best: Optional[Tuple[int, int]] = None
        for a0, a1 in av_segs:
            ov0, ov1 = max(s0, a0), min(s1, a1)
            if ov1 > ov0:
                if best is None or (ov1 - ov0) > (best[1] - best[0]):
                    best = (ov0, ov1)
        if best is None:
            return {"state": "none", "cover_start": "", "cover_end": "", "missing": [f"{shift_start}-{shift_end}"]}
        c0, c1 = best
        missing: List[str] = []
        if c0 > s0:
            missing.append(f"{cls._fmt_seg_time(s0)}-{cls._fmt_seg_time(c0)}")
        if c1 < s1:
            missing.append(f"{cls._fmt_seg_time(c1)}-{cls._fmt_seg_time(s1)}")
        state = "full" if not missing else "partial"
        return {
            "state": state,
            "cover_start": cls._fmt_seg_time(c0),
            "cover_end": cls._fmt_seg_time(c1),
            "missing": missing,
        }

    # --- Personal-Massenbearbeitung (schützt strikt PNr, Name, Vorname, PSA-Seriennr., Verfügbarkeitsmatrix) ---

    def set_leave_carryover(
        self,
        actor_username: str,
        employee_id: int,
        carryover_days: float,
        allow_carryover: bool = True,
    ) -> Tuple[bool, str]:
        days_val = max(0.0, round(float(carryover_days or 0.0), 1))
        allow_int = 1 if allow_carryover else 0
        with self._connect() as conn:
            emp = conn.execute("SELECT nachname, vorname FROM employees WHERE id = ?", (int(employee_id),)).fetchone()
            if not emp:
                return False, "Mitarbeiter nicht gefunden."
            conn.execute(
                "UPDATE employees SET carryover_leave_days = ?, allow_leave_carryover = ? WHERE id = ?",
                (days_val, allow_int, int(employee_id)),
            )
            self._write_audit(
                conn,
                actor_username,
                "LEAVE_CARRYOVER",
                "employee",
                int(employee_id),
                f"{emp['nachname']}, {emp['vorname']}",
                f"Übertrag={days_val:.1f} AT, Übertrag erlaubt={allow_int}",
            )
        return True, f"Resturlaub-Übertrag ({days_val:.1f} AT, erlaubt={'ja' if allow_int else 'nein'}) gespeichert."

    def bulk_update_employees(
        self,
        actor_username: str,
        employee_ids: List[int],
        updates: Dict[str, Any],
    ) -> Tuple[bool, str, int]:
        allowed_keys = {
            "default_bereich",
            "default_subdept",
            "location_name",
            "wochenstunden",
            "abwesenheitsstunden",
            "annual_leave_days",
        }
        clean_updates = {k: v for k, v in (updates or {}).items() if k in allowed_keys}
        ids = [int(x) for x in (employee_ids or []) if x is not None]
        if not ids:
            return False, "Keine Mitarbeiter für die Massenänderung ausgewählt.", 0
        if not clean_updates:
            return False, "Bitte mindestens ein zu änderndes Feld aktivieren.", 0

        set_parts: List[str] = []
        params: List[Any] = []
        for col, val in clean_updates.items():
            set_parts.append(f"{col} = ?")
            if col in ("wochenstunden", "abwesenheitsstunden", "annual_leave_days"):
                params.append(float(str(val).replace(",", ".")))
            else:
                params.append(str(val or "").strip())

        placeholders = ", ".join(["?"] * len(ids))
        sql = f"UPDATE employees SET {', '.join(set_parts)} WHERE id IN ({placeholders})"
        with self._connect() as conn:
            cur = conn.execute(sql, params + ids)
            changed = int(cur.rowcount or 0)
            self._write_audit(
                conn,
                actor_username,
                "EMP_BULK_UPDATE",
                "employees",
                None,
                f"{changed} Mitarbeiter",
                "Massenänderung: " + ", ".join(f"{k}={v}" for k, v in clean_updates.items()),
            )
        return True, f"Massenänderung auf {changed} Mitarbeiter angewendet (PNr, Name, Vorname, PSA-Seriennr. und Verfügbarkeitsmatrix blieben unverändert).", changed

    # --- Schichtvorlagen & Hilfsschichten (inkl. Min-/Max-Besetzung) ---
    def list_shift_definitions(self, bereich: Optional[str] = None, include_inactive: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM shift_definitions WHERE 1=1"
        params: List[Any] = []
        if not include_inactive:
            sql += " AND is_active = 1"
        if bereich and bereich != "Alle":
            sql += " AND (bereich = '' OR bereich = ?)"
            params.append(bereich.strip())
        sql += " ORDER BY is_helper ASC, code ASC, id ASC"
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        if not rows and not include_inactive:
            return [
                {"id": 0, "code": "F", "name": "Frühschicht", "bereich": "", "subdept": "", "start_hhmm": "06:00", "end_hhmm": "14:00", "min_crew": 1, "max_crew": 3, "is_helper": 0, "active_days": "mo,di,mi,do,fr,sa,so", "is_active": 1},
                {"id": 0, "code": "S", "name": "Spätschicht", "bereich": "", "subdept": "", "start_hhmm": "14:00", "end_hhmm": "22:00", "min_crew": 1, "max_crew": 3, "is_helper": 0, "active_days": "mo,di,mi,do,fr,sa,so", "is_active": 1},
                {"id": 0, "code": "N", "name": "Nachtschicht", "bereich": "", "subdept": "", "start_hhmm": "22:00", "end_hhmm": "06:00", "min_crew": 1, "max_crew": 2, "is_helper": 0, "active_days": "mo,di,mi,do,fr,sa,so", "is_active": 1},
            ]
        return rows

    def save_shift_definition(self, actor_username: str, data: Dict[str, Any], def_id: Optional[int] = None) -> Tuple[bool, str]:
        code = (data.get("code") or "").strip().upper()
        name = (data.get("name") or "").strip()
        if not code or not name:
            return False, "Schichtkürzel und Bezeichnung sind Pflichtfelder."
        min_c = max(0, int(data.get("min_crew", 1) or 0))
        max_c = max(min_c, int(data.get("max_crew", max(1, min_c)) or min_c))
        start_hhmm = (data.get("start_hhmm") or "06:00").strip()
        end_hhmm = (data.get("end_hhmm") or "14:00").strip()
        bereich = (data.get("bereich") or "").strip()
        subdept = (data.get("subdept") or "").strip()
        is_helper = 1 if data.get("is_helper") else 0
        raw_days = data.get("active_days")
        if isinstance(raw_days, (list, tuple, set)):
            active_days = ",".join([str(d).strip().lower() for d in raw_days if str(d).strip().lower() in ("mo", "di", "mi", "do", "fr", "sa", "so")])
        else:
            active_days = str(raw_days or "mo,di,mi,do,fr,sa,so").strip().lower()
        if not active_days:
            return False, "Bitte mindestens einen Wochentag (Mo–So) für die Schichtvorlage auswählen."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                if def_id:
                    conn.execute(
                        "UPDATE shift_definitions SET code=?, name=?, bereich=?, subdept=?, start_hhmm=?, end_hhmm=?, min_crew=?, max_crew=?, is_helper=?, active_days=? WHERE id=?",
                        (code, name, bereich, subdept, start_hhmm, end_hhmm, min_c, max_c, is_helper, active_days, int(def_id)),
                    )
                    self._write_audit(conn, actor_username, "SHIFT_TPL_SAVE", "shift_definition", int(def_id), code, f"{name} ({start_hhmm}-{end_hhmm}, Min {min_c}/Max {max_c}, Tage={active_days})")
                    return True, f"Schichtvorlage '{code}' aktualisiert."
                cur = conn.execute(
                    "INSERT INTO shift_definitions (code, name, bereich, subdept, start_hhmm, end_hhmm, min_crew, max_crew, is_helper, active_days, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                    (code, name, bereich, subdept, start_hhmm, end_hhmm, min_c, max_c, is_helper, active_days, now),
                )
                self._write_audit(conn, actor_username, "SHIFT_TPL_SAVE", "shift_definition", cur.lastrowid, code, f"{name} ({start_hhmm}-{end_hhmm}, Min {min_c}/Max {max_c}, Hilfsschicht={is_helper}, Tage={active_days})")
                return True, f"Schichtvorlage '{code}' gespeichert."
        except sqlite3.IntegrityError:
            return False, f"Schichtkürzel '{code}' existiert bereits."

    def delete_shift_definition(self, actor_username: str, def_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT code FROM shift_definitions WHERE id = ?", (int(def_id),)).fetchone()
            if not row:
                return False, "Schichtvorlage nicht gefunden."
            conn.execute("DELETE FROM shift_definitions WHERE id = ?", (int(def_id),))
            self._write_audit(conn, actor_username, "SHIFT_TPL_DELETE", "shift_definition", int(def_id), row["code"], "Schichtvorlage gelöscht")
        return True, f"Schichtvorlage '{row['code']}' gelöscht."

    # --- Getrennte Vorplanung: Vorschlag erzeugen vs. Übernehmen (1 Schichtart/Arbeitswoche, gelbe Teilabdeckung, rote UB) ---
    def generate_week_proposal(
        self,
        monday_date: str,
        shift_code: str,
        bereich: str = "Alle",
        subdept: str = "",
        location_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        defs = {d["code"]: d for d in self.list_shift_definitions(bereich=bereich)}
        sdef = defs.get(shift_code) or {
            "code": shift_code,
            "name": shift_code,
            "start_hhmm": "06:00",
            "end_hhmm": "14:00",
            "min_crew": 1,
            "max_crew": 2,
            "is_helper": 0,
        }
        start_dt = datetime.strptime(monday_date, "%Y-%m-%d").date()
        week_dates = [(start_dt + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
        day_keys = ["mo", "di", "mi", "do", "fr", "sa", "so"]

        emps = self.list_employees(include_inactive=False, location_filter=location_filter)
        proposals: List[Dict[str, Any]] = []
        day_summaries: List[Dict[str, Any]] = []

        with self._connect() as conn:
            existing_week = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM shift_plan_entries WHERE plan_date IN ({','.join(['?']*7)})",
                    week_dates,
                ).fetchall()
            ]
            approved_leaves = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM leave_requests WHERE status = 'genehmigt' AND date_to >= ? AND date_from <= ?",
                    (week_dates[0], week_dates[-1]),
                ).fetchall()
            ]

        emp_week_shift: Dict[int, str] = {}
        for ew in existing_week:
            emp_week_shift.setdefault(int(ew["employee_id"]), str(ew["shift_band"]))

        min_crew = int(sdef.get("min_crew", 1) or 0)
        max_crew = max(min_crew, int(sdef.get("max_crew", max(1, min_crew)) or min_crew))
        active_day_set = {
            d.strip().lower()
            for d in str(sdef.get("active_days") or "mo,di,mi,do,fr,sa,so").split(",")
            if d.strip()
        }

        for d_idx, ds in enumerate(week_dates):
            dkey = day_keys[d_idx]
            if dkey not in active_day_set:
                day_summaries.append({
                    "date": ds,
                    "shift_code": shift_code,
                    "count": 0,
                    "min_crew": 0,
                    "max_crew": 0,
                    "is_ub": False,
                    "is_inactive_day": True,
                    "label": "frei",
                })
                continue
            existing_today = [
                r for r in existing_week
                if r["plan_date"] == ds and r["shift_band"] == shift_code
                and (bereich == "Alle" or r["bereich"] == bereich)
            ]
            assigned_ids = {int(r["employee_id"]) for r in existing_today}
            day_proposed: List[Dict[str, Any]] = []

            for e in emps:
                if len(assigned_ids) + len(day_proposed) >= max_crew:
                    break
                eid = int(e["id"])
                if eid in assigned_ids:
                    continue
                if bereich != "Alle" and (e.get("default_bereich") or "") != bereich:
                    continue
                if subdept and subdept != "Alle" and (e.get("default_subdept") or "") != subdept:
                    continue
                if any(int(lv["employee_id"]) == eid and lv["date_from"] <= ds <= lv["date_to"] for lv in approved_leaves):
                    continue
                # Regel: max. eine Schichtart pro Arbeitswoche
                bound_shift = emp_week_shift.get(eid)
                if bound_shift and bound_shift != shift_code:
                    continue

                wins = self.get_employee_weekday_windows(eid)
                wspec = wins.get(dkey) or {"enabled": True, "from": "00:00", "to": "24:00"}
                if not wspec.get("enabled", True):
                    continue

                cov = self.compute_shift_coverage(
                    str(wspec.get("from", "00:00")),
                    str(wspec.get("to", "24:00")),
                    str(sdef["start_hhmm"]),
                    str(sdef["end_hhmm"]),
                )
                if cov["state"] == "none":
                    continue

                emp_week_shift[eid] = shift_code
                rec = {
                    "plan_date": ds,
                    "shift_band": shift_code,
                    "employee_id": eid,
                    "pos_nr": e.get("pos_nr") or "",
                    "employee_name": f"{e.get('nachname')}, {e.get('vorname')}",
                    "bereich": (e.get("default_bereich") if bereich == "Alle" else bereich) or "Bereich 1",
                    "subdept": (e.get("default_subdept") if not subdept else subdept) or "",
                    "cover_start": cov["cover_start"],
                    "cover_end": cov["cover_end"],
                    "coverage_state": cov["state"],
                    "missing": cov["missing"],
                    "note": (
                        f"Teilabdeckung {cov['cover_start']}-{cov['cover_end']} (offen: {', '.join(cov['missing'])})"
                        if cov["state"] == "partial"
                        else f"Volle Abdeckung {cov['cover_start']}-{cov['cover_end']}"
                    ),
                }
                day_proposed.append(rec)
                proposals.append(rec)

            total_count = len(assigned_ids) + len(day_proposed)
            is_ub = total_count < min_crew
            day_summaries.append({
                "date": ds,
                "shift_code": shift_code,
                "count": total_count,
                "min_crew": min_crew,
                "max_crew": max_crew,
                "is_ub": is_ub,
                "label": f"{total_count}/{min_crew}..{max_crew} UB" if is_ub else f"{total_count}/{min_crew}..{max_crew}",
            })

        return {"shift": sdef, "week_dates": week_dates, "proposals": proposals, "day_summaries": day_summaries}

    def commit_week_proposal(self, actor_username: str, proposals: List[Dict[str, Any]]) -> Tuple[bool, str, int]:
        if not proposals:
            return False, "Kein Vorschlag zum Übernehmen vorhanden.", 0
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        inserted = 0
        with self._connect() as conn:
            for p in proposals:
                # Manuelle / bestätigte Ausnahme-Einträge niemals blind überschreiben
                existing = conn.execute(
                    "SELECT id, source FROM shift_plan_entries WHERE plan_date = ? AND shift_band = ? AND employee_id = ?",
                    (p["plan_date"], p["shift_band"], int(p["employee_id"])),
                ).fetchone()
                if existing and existing["source"] in ("manual", "exception", "moved"):
                    continue
                conn.execute(
                    """
                    INSERT INTO shift_plan_entries (
                        plan_date, shift_band, bereich, subdept, employee_id, source,
                        note, updated_at, cover_start, cover_end, coverage_state, is_exception
                    ) VALUES (?, ?, ?, ?, ?, 'auto', ?, ?, ?, ?, ?, 0)
                    ON CONFLICT(plan_date, shift_band, employee_id) DO UPDATE SET
                        bereich=excluded.bereich, subdept=excluded.subdept, note=excluded.note,
                        updated_at=excluded.updated_at, cover_start=excluded.cover_start,
                        cover_end=excluded.cover_end, coverage_state=excluded.coverage_state
                    """,
                    (
                        p["plan_date"],
                        p["shift_band"],
                        p.get("bereich") or "Bereich 1",
                        p.get("subdept") or "",
                        int(p["employee_id"]),
                        p.get("note") or "Vorplanung",
                        now,
                        p.get("cover_start") or "",
                        p.get("cover_end") or "",
                        p.get("coverage_state") or "full",
                    ),
                )
                inserted += 1
            self._write_audit(conn, actor_username, "SHIFT_PLAN_SAVE", "shift_plan", None, f"{inserted} Einträge", "Vorplanung übernommen (manuelle Einträge geschützt)")
        return True, f"{inserted} Vorschlagseinträge übernommen (manuelle Einträge blieben unverändert).", inserted

    # --- Urlaubsplanung, Resturlaub & Sperrzeiten ---
    def list_leave_requests(self, location_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = """
            SELECT lr.*, e.pos_nr, e.nachname, e.vorname, e.default_bereich, e.location_name, e.annual_leave_days, e.carryover_leave_days, e.allow_leave_carryover
            FROM leave_requests lr
            JOIN employees e ON e.id = lr.employee_id
            WHERE 1=1
        """
        params: List[Any] = []
        if location_filter and location_filter != "Alle":
            sql += " AND e.location_name = ?"
            params.append(location_filter)
        sql += " ORDER BY lr.date_from DESC, lr.id DESC"
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        # Resturlaub inkl. optionaler Resturlaub-Übertragung berechnen (genehmigte 'U'-Tage)
        used_by_emp: Dict[int, float] = {}
        for r in rows:
            if r.get("leave_type") == "U" and r.get("status") == "genehmigt":
                eid = int(r["employee_id"])
                used_by_emp[eid] = used_by_emp.get(eid, 0.0) + float(r.get("days_count") or 0.0)
        for r in rows:
            eid = int(r["employee_id"])
            annual = float(r.get("annual_leave_days", 30.0) or 30.0)
            allow_co = int(r.get("allow_leave_carryover", 1) or 0) == 1
            co_days = float(r.get("carryover_leave_days", 0.0) or 0.0) if allow_co else 0.0
            r["carryover_leave_days_effective"] = round(co_days, 1)
            r["remaining_leave_days"] = round((annual + co_days) - used_by_emp.get(eid, 0.0), 1)
        return rows

    def save_leave_request(
        self,
        actor_username: str,
        employee_id: int,
        leave_type: str,
        date_from: str,
        date_to: str,
        status: str = "beantragt",
        note: str = "",
    ) -> Tuple[bool, str]:
        d0 = datetime.strptime(date_from, "%Y-%m-%d").date()
        d1 = datetime.strptime(date_to, "%Y-%m-%d").date()
        if d1 < d0:
            return False, "Bis-Datum liegt vor Von-Datum."
        work_days = 0
        cur = d0
        while cur <= d1:
            if cur.weekday() < 5:
                work_days += 1
            cur += timedelta(days=1)
        days_cnt = float(max(1, work_days))
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            emp = conn.execute("SELECT nachname, vorname, default_bereich FROM employees WHERE id = ?", (int(employee_id),)).fetchone()
            if not emp:
                return False, "Mitarbeiter nicht gefunden."
            blocks = conn.execute(
                "SELECT * FROM leave_block_periods WHERE date_to >= ? AND date_from <= ? AND (bereich = 'Alle' OR bereich = ?)",
                (date_from, date_to, emp["default_bereich"]),
            ).fetchall()
            if blocks and leave_type == "U" and status == "genehmigt":
                return False, f"Urlaubssperrzeit aktiv ({blocks[0]['date_from']} bis {blocks[0]['date_to']}: {blocks[0]['reason']})."
            conn.execute(
                "INSERT INTO leave_requests (employee_id, leave_type, date_from, date_to, days_count, status, note, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (int(employee_id), leave_type, date_from, date_to, days_cnt, status, (note or "").strip(), now),
            )
            self._write_audit(conn, actor_username, "LEAVE_SAVE", "leave_request", int(employee_id), f"{emp['nachname']}, {emp['vorname']}", f"{leave_type} {date_from}..{date_to} ({status})")
        return True, f"Eintrag ({leave_type}, {days_cnt:.0f} AT, {status}) gespeichert."

    def update_leave_status(self, actor_username: str, req_id: int, new_status: str) -> Tuple[bool, str]:
        if new_status not in ("beantragt", "genehmigt", "abgelehnt"):
            return False, "Ungültiger Status."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM leave_requests WHERE id = ?", (int(req_id),)).fetchone()
            if not row:
                return False, "Antrag nicht gefunden."
            conn.execute("UPDATE leave_requests SET status = ?, updated_at = ? WHERE id = ?", (new_status, now, int(req_id)))
            self._write_audit(conn, actor_username, "LEAVE_SAVE", "leave_request", int(req_id), f"Antrag #{req_id}", f"Status -> {new_status}")
        return True, f"Status auf '{new_status}' gesetzt."

    def list_leave_block_periods(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM leave_block_periods ORDER BY date_from DESC").fetchall()]

    def add_leave_block_period(self, actor_username: str, bereich: str, date_from: str, date_to: str, reason: str) -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO leave_block_periods (bereich, date_from, date_to, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                ((bereich or "Alle").strip(), date_from, date_to, (reason or "").strip(), now),
            )
            self._write_audit(conn, actor_username, "BLOCK_PERIOD_SAVE", "leave_block_period", None, bereich, f"Sperrzeit {date_from}..{date_to}: {reason}")
        return True, "Urlaubssperrzeit gespeichert."

    # --- Schlüsselbewegungshistorie (Ausgabe / Rücknahme / Sperre / Verlust) ---
    def record_key_movement(
        self,
        actor_username: str,
        key_id: int,
        action: str,
        employee_label: str,
        tour_ref: str = "",
        seal_code: str = "",
        note: str = "",
    ) -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            k = conn.execute("SELECT * FROM assets WHERE id = ?", (int(key_id),)).fetchone()
            if not k:
                return False, "Schlüssel nicht gefunden."
            conn.execute("UPDATE assets SET status = ? WHERE id = ?", (action, int(key_id)))
            conn.execute(
                "INSERT INTO key_movements (key_id, key_code, key_name, action, employee_label, tour_ref, seal_code, note, occurred_at, actor_username) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(key_id),
                    str(k["serial_number"] or ""),
                    str(k["name"] or ""),
                    action,
                    (employee_label or "").strip(),
                    (tour_ref or "").strip(),
                    (seal_code or "").strip(),
                    (note or "").strip(),
                    now,
                    actor_username,
                ),
            )
            self._write_audit(conn, actor_username, "KEY_HANDOVER", "asset", int(key_id), str(k["name"]), f"{action} · MA: {employee_label} · Tour: {tour_ref}")
        return True, f"Bewegung '{action}' für '{k['name']}' verbucht."

    def list_key_movements(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM key_movements ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()]
