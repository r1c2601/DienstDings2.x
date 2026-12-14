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
    candidate = hash_password(password, salt)
    return hmac.compare_digest(candidate, stored_hash)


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
                    role TEXT NOT NULL CHECK(role IN ('operator', 'dept_lead', 'admin')),
                    password_hash TEXT NOT NULL,
                    assigned_departments TEXT NOT NULL DEFAULT '[]',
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

                CREATE INDEX IF NOT EXISTS idx_employees_active_name
                    ON employees(is_active, nachname, vorname);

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

                CREATE INDEX IF NOT EXISTS idx_time_entries_date
                    ON time_entries(work_date);

                CREATE INDEX IF NOT EXISTS idx_time_entries_emp_date
                    ON time_entries(employee_id, work_date);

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

                CREATE INDEX IF NOT EXISTS idx_audit_log_ts
                    ON audit_log(timestamp DESC);

                CREATE TABLE IF NOT EXISTS month_closures (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    year INTEGER NOT NULL,
                    month INTEGER NOT NULL,
                    bereich TEXT NOT NULL,
                    closed_by TEXT NOT NULL,
                    closed_at TEXT NOT NULL,
                    UNIQUE(year, month, bereich)
                );
                """
            )

            te_cols = {row["name"] for row in conn.execute("PRAGMA table_info(time_entries)").fetchall()}
            if "note" not in te_cols:
                conn.execute("ALTER TABLE time_entries ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            if "needs_clarification" not in te_cols:
                conn.execute("ALTER TABLE time_entries ADD COLUMN needs_clarification INTEGER NOT NULL DEFAULT 0")

            emp_cols = {row["name"] for row in conn.execute("PRAGMA table_info(employees)").fetchall()}
            if "location_name" not in emp_cols:
                conn.execute("ALTER TABLE employees ADD COLUMN location_name TEXT NOT NULL DEFAULT 'Chemnitz'")
            conn.execute("UPDATE employees SET location_name = 'Chemnitz' WHERE location_name IS NULL OR TRIM(location_name) = ''")

            dept_cols = {row["name"] for row in conn.execute("PRAGMA table_info(departments)").fetchall()}
            if "location_name" not in dept_cols:
                conn.execute("ALTER TABLE departments ADD COLUMN location_name TEXT NOT NULL DEFAULT 'Chemnitz'")
            conn.execute("UPDATE departments SET location_name = 'Chemnitz' WHERE location_name IS NULL OR TRIM(location_name) = ''")

            user_tbl_sql_row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
            user_tbl_sql = (user_tbl_sql_row["sql"] or "") if user_tbl_sql_row else ""
            if "dept_lead" not in user_tbl_sql:
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.execute(
                    """
                    CREATE TABLE users_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL UNIQUE,
                        display_name TEXT NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('operator', 'dept_lead', 'admin')),
                        password_hash TEXT NOT NULL,
                        assigned_departments TEXT NOT NULL DEFAULT '[]',
                        is_active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                old_u_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
                ad_expr = "assigned_departments" if "assigned_departments" in old_u_cols else "'[]'"
                conn.execute(
                    f"""
                    INSERT INTO users_new (id, username, display_name, role, password_hash, assigned_departments, is_active, created_at)
                    SELECT id, username, display_name, role, password_hash, {ad_expr}, is_active, created_at FROM users
                    """
                )
                conn.execute("DROP TABLE users;")
                conn.execute("ALTER TABLE users_new RENAME TO users;")
                conn.execute("PRAGMA foreign_keys = ON;")
            else:
                u_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
                if "assigned_departments" not in u_cols:
                    conn.execute("ALTER TABLE users ADD COLUMN assigned_departments TEXT NOT NULL DEFAULT '[]'")

            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('app_title', ?)", (DEFAULT_APP_TITLE,))
            conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('logo_path', '')")
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES ('autopause_rules', ?)",
                (json.dumps(DEFAULT_AUTOPAUSE_RULES, ensure_ascii=False),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES ('backup_policy', ?)",
                (json.dumps(DEFAULT_BACKUP_POLICY, ensure_ascii=False),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES ('export_templates', ?)",
                (json.dumps(DEFAULT_EXPORT_TEMPLATES, ensure_ascii=False),),
            )

            if conn.execute("SELECT COUNT(*) AS cnt FROM departments").fetchone()["cnt"] == 0:
                for idx, area_name in enumerate(DEFAULT_AREAS, start=1):
                    conn.execute("INSERT INTO departments (name, sort_order, created_at) VALUES (?, ?, ?)", (area_name, idx, now))

            if conn.execute("SELECT COUNT(*) AS cnt FROM locations").fetchone()["cnt"] == 0:
                for lname, bl, s_ord in [("Chemnitz", "Sachsen", 1), ("Dresden", "Sachsen", 2), ("Weimar", "Thüringen", 3), ("Regensburg", "Bayern", 4)]:
                    conn.execute("INSERT INTO locations (name, bundesland, sort_order, created_at) VALUES (?, ?, ?, ?)", (lname, bl, s_ord, now))

            if conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"] == 0:
                conn.execute(
                    "INSERT INTO users (username, display_name, role, password_hash, is_active, created_at) VALUES (?, ?, 'admin', ?, 1, ?)",
                    ("admin", "Administrator", hash_password("admin123"), now),
                )

    def _write_audit(
        self,
        conn: sqlite3.Connection,
        username: str,
        action: str,
        entity_type: str,
        entity_id: Optional[int],
        target_label: str,
        diff_summary: str,
        before_data: Optional[Dict[str, Any]] = None,
        after_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            """
            INSERT INTO audit_log (
                timestamp, username, action, entity_type, entity_id,
                target_label, diff_summary, before_json, after_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                username,
                action,
                entity_type,
                entity_id,
                target_label,
                diff_summary,
                json.dumps(before_data, ensure_ascii=False) if before_data else "",
                json.dumps(after_data, ensure_ascii=False) if after_data else "",
            ),
        )

    def log_external_action(self, actor_username: str, action: str, entity_type: str, target_label: str, diff_summary: str) -> None:
        with self._connect() as conn:
            self._write_audit(conn, actor_username, action, entity_type, None, target_label, diff_summary)

    def get_setting_json(self, key: str, default_obj: Dict[str, Any]) -> Dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
            if row and row["value"]:
                try:
                    parsed = json.loads(row["value"])
                    if isinstance(parsed, dict):
                        merged = dict(default_obj)
                        merged.update(parsed)
                        return merged
                except Exception:
                    pass
        return dict(default_obj)

    def set_setting_json(self, actor_username: str, key: str, label: str, data: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(data, ensure_ascii=False)),
            )
            self._write_audit(conn, actor_username, "SETTING_UPDATE", "setting", None, label, f"{label} aktualisiert")

    def get_autopause_rules(self) -> Dict[str, Any]:
        return self.get_setting_json("autopause_rules", DEFAULT_AUTOPAUSE_RULES)

    def set_autopause_rules(self, actor_username: str, rules: Dict[str, Any]) -> None:
        merged = dict(DEFAULT_AUTOPAUSE_RULES)
        merged.update(rules)
        self.set_setting_json(actor_username, "autopause_rules", "Autopause-Regeln", merged)

    def get_backup_policy(self) -> Dict[str, Any]:
        pol = self.get_setting_json("backup_policy", DEFAULT_BACKUP_POLICY)
        pol["daily_keep"] = max(1, int(pol.get("daily_keep", 14) or 14))
        pol["weekly_keep"] = max(1, int(pol.get("weekly_keep", 8) or 8))
        pol["monthly_keep"] = max(6, min(12, int(pol.get("monthly_keep", 6) or 6)))
        return pol

    def set_backup_policy(self, actor_username: str, policy: Dict[str, Any]) -> None:
        pol = {
            "daily_keep": max(1, int(policy.get("daily_keep", 14) or 14)),
            "weekly_keep": max(1, int(policy.get("weekly_keep", 8) or 8)),
            "monthly_keep": max(6, min(12, int(policy.get("monthly_keep", 6) or 6))),
        }
        self.set_setting_json(actor_username, "backup_policy", "Backup-Aufbewahrung", pol)

    def get_export_templates(self) -> Dict[str, Dict[str, Any]]:
        raw = self.get_setting_json("export_templates", DEFAULT_EXPORT_TEMPLATES)
        out: Dict[str, Dict[str, Any]] = {}
        for k, v in raw.items():
            if isinstance(v, dict) and isinstance(v.get("columns"), list):
                out[k] = {
                    "delimiter": str(v.get("delimiter") or ";")[:1] or ";",
                    "include_header": bool(v.get("include_header", True)),
                    "columns": list(v["columns"]),
                }
        return out or dict(DEFAULT_EXPORT_TEMPLATES)

    def save_export_template(self, actor_username: str, name: str, tpl: Dict[str, Any]) -> Tuple[bool, str]:
        clean = (name or "").strip()
        if not clean:
            return False, "Vorlagenname darf nicht leer sein."
        cols = [c for c in (tpl.get("columns") or []) if c]
        if not cols:
            return False, "Mindestens eine Export-Spalte wählen."
        all_t = self.get_export_templates()
        all_t[clean] = {
            "delimiter": (str(tpl.get("delimiter") or ";")[:1] or ";"),
            "include_header": bool(tpl.get("include_header", True)),
            "columns": cols,
        }
        self.set_setting_json(actor_username, "export_templates", f"Export-Vorlage '{clean}'", all_t)
        return True, f"Export-Vorlage '{clean}' gespeichert."

    def get_logo_path(self) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'logo_path'").fetchone()
            return (row["value"] or "").strip() if row else ""

    def set_logo_path(self, actor_username: str, source_img_path: str) -> Tuple[bool, str]:
        if not source_img_path or not os.path.exists(source_img_path):
            return False, "Bilddatei nicht gefunden."
        ext = os.path.splitext(source_img_path)[1].lower() or ".png"
        brand_dir = os.path.join(os.path.dirname(self.db_path), "branding")
        os.makedirs(brand_dir, exist_ok=True)
        target_path = os.path.join(brand_dir, f"logo{ext}")
        try:
            shutil.copy2(source_img_path, target_path)
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO app_settings (key, value) VALUES ('logo_path', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (target_path,),
                )
                self._write_audit(conn, actor_username, "SETTING_UPDATE", "setting", None, "Firmenlogo", f"Logo gesetzt: {target_path}")
            return True, f"Logo gespeichert unter:\n{target_path}"
        except Exception as exc:
            return False, f"Logo konnte nicht kopiert werden: {exc}"

    def clear_logo_path(self, actor_username: str) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO app_settings (key, value) VALUES ('logo_path', '') ON CONFLICT(key) DO UPDATE SET value = ''")
            self._write_audit(conn, actor_username, "SETTING_UPDATE", "setting", None, "Firmenlogo", "Logo entfernt")

    def backup_database(self, actor_username: str, dest_path: str) -> Tuple[bool, str]:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
            with self._connect() as src_conn:
                dst_conn = sqlite3.connect(dest_path)
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                self._write_audit(
                    src_conn,
                    actor_username,
                    "DB_BACKUP",
                    "database",
                    None,
                    os.path.basename(dest_path),
                    f"Datenbank-Sicherung erstellt unter: {dest_path}",
                )
            return True, f"Datenbank erfolgreich gesichert unter:\n{dest_path}"
        except Exception as exc:
            return False, f"Fehler beim Sichern der Datenbank: {exc}"

    def run_tiered_background_backup(self, actor_username: str = "system") -> Tuple[bool, str]:
        policy = self.get_backup_policy()
        bdir = get_default_backup_dir()
        os.makedirs(bdir, exist_ok=True)
        today_str = datetime.now().strftime("%Y-%m-%d")
        daily_file = os.path.join(bdir, f"zeiterfassung_{today_str}.db")
        if os.path.exists(daily_file):
            self._prune_tiered_backups(bdir, policy)
            return True, f"Tages-Backup für {today_str} bereits vorhanden."
        ok, msg = self.backup_database(actor_username, daily_file)
        if ok:
            self._prune_tiered_backups(bdir, policy)
        return ok, msg

    def _prune_tiered_backups(self, bdir: str, policy: Dict[str, Any]) -> None:
        files = []
        for fn in os.listdir(bdir):
            if fn.startswith("zeiterfassung_") and fn.endswith(".db"):
                full = os.path.join(bdir, fn)
                dt = datetime.fromtimestamp(os.path.getmtime(full))
                files.append((dt, full))
        files.sort(key=lambda x: x[0], reverse=True)

        keep_set = set()
        for _, path in files[: int(policy["daily_keep"])]:
            keep_set.add(path)

        seen_weeks = set()
        for dt, path in files:
            iso = dt.isocalendar()
            wk_key = (iso[0], iso[1])
            if wk_key not in seen_weeks:
                seen_weeks.add(wk_key)
                keep_set.add(path)
                if len(seen_weeks) >= int(policy["weekly_keep"]):
                    break

        seen_months = set()
        for dt, path in files:
            m_key = (dt.year, dt.month)
            if m_key not in seen_months:
                seen_months.add(m_key)
                keep_set.add(path)
                if len(seen_months) >= int(policy["monthly_keep"]):
                    break

        for _, path in files:
            if path not in keep_set:
                try:
                    os.remove(path)
                except Exception:
                    pass

    def get_entries_for_month_export(self, year: int, month: int, bereich_filter: str = "ALLE") -> List[Dict[str, Any]]:
        prefix = f"{year:04d}-{month:02d}-"
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT t.*, e.pos_nr, e.nachname, e.vorname
                FROM time_entries t
                JOIN employees e ON e.id = t.employee_id
                WHERE t.work_date LIKE ?
                ORDER BY t.work_date ASC, e.nachname COLLATE NOCASE, e.vorname COLLATE NOCASE, t.id ASC
                """,
                (prefix + "%",),
            ).fetchall()
        out = [dict(r) for r in rows]
        if bereich_filter and bereich_filter != "ALLE":
            out = [r for r in out if r.get("bereich") == bereich_filter]
        return out

    def export_entries_custom_csv(self, out_path: str, entries: List[Dict[str, Any]], template: Dict[str, Any]) -> Tuple[bool, str]:
        cols = list(template.get("columns") or [])
        delim = (template.get("delimiter") or ";")[:1] or ";"
        inc_hdr = bool(template.get("include_header", True))
        labels = {
            "pos_nr": "Personalnummer", "nachname": "Nachname", "vorname": "Vorname",
            "work_date": "Datum", "bereich": "Bereich", "entry_type": "Typ",
            "kommen": "Kommen", "gehen": "Gehen", "pause_min": "Pause_Min",
            "absence_type": "Abwesenheit", "net_hhmm": "Netto_HHMM",
            "net_hours_dec": "Netto_Stunden_Dez", "note": "Notiz",
        }

        def row_val(e: Dict[str, Any], col: str) -> str:
            mins = int(e.get("net_minutes") or 0)
            if col == "net_hhmm":
                return format_minutes_as_hours(mins)
            if col == "net_hours_dec":
                return f"{mins / 60.0:.2f}".replace(".", ",")
            return str(e.get(col) if e.get(col) is not None else "")

        try:
            with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f, delimiter=delim)
                if inc_hdr:
                    writer.writerow([labels.get(c, c) for c in cols])
                for e in entries:
                    writer.writerow([row_val(e, c) for c in cols])
            return True, f"CSV-Export ({len(entries)} Einträge) gespeichert unter:\n{out_path}"
        except Exception as exc:
            return False, f"CSV-Export fehlgeschlagen: {exc}"

    def get_app_title(self) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'app_title'").fetchone()
            return row["value"] if row and row["value"].strip() else DEFAULT_APP_TITLE

    def set_app_title(self, actor_username: str, new_title: str) -> Tuple[bool, str]:
        new_title = new_title.strip()
        if not new_title:
            return False, "Der Firmenname / Titel darf nicht leer sein."
        with self._connect() as conn:
            old_row = conn.execute("SELECT value FROM app_settings WHERE key = 'app_title'").fetchone()
            old_val = old_row["value"] if old_row else DEFAULT_APP_TITLE
            if old_val == new_title:
                return True, "Keine Änderung am Titel."
            conn.execute("INSERT INTO app_settings (key, value) VALUES ('app_title', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (new_title,))
            self._write_audit(conn, actor_username, "SETTING_UPDATE", "setting", None, "App-Titel", f"Titel geändert: '{old_val}' -> '{new_title}'")
        return True, f"Titel auf '{new_title}' aktualisiert."

    def list_departments(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM departments ORDER BY sort_order ASC, name COLLATE NOCASE ASC").fetchall()]

    def get_department_names(self) -> List[str]:
        names = [d["name"] for d in self.list_departments()]
        return names if names else list(DEFAULT_AREAS)

    def _ensure_department_exists(self, conn: sqlite3.Connection, name: str) -> str:
        clean = (name or "").strip()
        if not clean:
            row = conn.execute("SELECT name FROM departments ORDER BY sort_order ASC, id ASC LIMIT 1").fetchone()
            return row["name"] if row else DEFAULT_AREAS[0]
        existing = conn.execute("SELECT name FROM departments WHERE LOWER(name) = LOWER(?)", (clean,)).fetchone()
        if existing:
            return existing["name"]
        max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM departments").fetchone()["m"]
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute("INSERT INTO departments (name, sort_order, created_at) VALUES (?, ?, ?)", (clean, max_ord + 1, now))
        return clean

    def get_location_for_department(self, dept_name: str) -> str:
        clean = (dept_name or "").strip()
        with self._connect() as conn:
            if clean:
                row = conn.execute("SELECT location_name FROM departments WHERE LOWER(name) = LOWER(?)", (clean,)).fetchone()
                if row and (row["location_name"] or "").strip():
                    return row["location_name"].strip()
        return "Chemnitz"

    def get_state_for_department(self, dept_name: str) -> str:
        return self.get_state_for_location(self.get_location_for_department(dept_name))

    def create_department(self, actor_username: str, name: str, location_name: str = "Chemnitz") -> Tuple[bool, str]:
        name = name.strip()
        if not name:
            return False, "Der Bereichsname darf nicht leer sein."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                if conn.execute("SELECT id FROM departments WHERE LOWER(name) = LOWER(?)", (name,)).fetchone():
                    return False, f"Der Bereich '{name}' existiert bereits."
                loc = self._ensure_location_exists(conn, location_name or "Chemnitz")
                max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM departments").fetchone()["m"]
                cur = conn.execute("INSERT INTO departments (name, location_name, sort_order, created_at) VALUES (?, ?, ?, ?)", (name, loc, max_ord + 1, now))
                self._write_audit(conn, actor_username, "DEPT_CREATE", "department", cur.lastrowid, name, f"Neuer Bereich angelegt: '{name}' ({loc})")
            return True, f"Bereich '{name}' (Standort: {loc}) wurde angelegt."
        except sqlite3.IntegrityError:
            return False, f"Der Bereich '{name}' existiert bereits."

    def rename_department(self, actor_username: str, dept_id: int, new_name: str, new_location_name: Optional[str] = None) -> Tuple[bool, str]:
        new_name = new_name.strip()
        if not new_name:
            return False, "Der neue Name darf nicht leer sein."
        with self._connect() as conn:
            old = conn.execute("SELECT * FROM departments WHERE id = ?", (dept_id,)).fetchone()
            if not old:
                return False, "Bereich nicht gefunden."
            old_name, old_loc = old["name"], (old["location_name"] or "Chemnitz").strip()
            target_loc = self._ensure_location_exists(conn, new_location_name) if new_location_name else old_loc
            if old_name == new_name and old_loc == target_loc:
                return True, "Keine Änderung vorgenommen."
            if conn.execute("SELECT id FROM departments WHERE LOWER(name) = LOWER(?) AND id != ?", (new_name, dept_id)).fetchone():
                return False, f"Ein anderer Bereich heißt bereits '{new_name}'."
            conn.execute("UPDATE departments SET name = ?, location_name = ? WHERE id = ?", (new_name, target_loc, dept_id))
            emp_cnt = entry_cnt = 0
            if old_name != new_name:
                emp_cnt = conn.execute("UPDATE employees SET default_bereich = ? WHERE default_bereich = ?", (new_name, old_name)).rowcount
                entry_cnt = conn.execute("UPDATE time_entries SET bereich = ? WHERE bereich = ?", (new_name, old_name)).rowcount
            self._write_audit(conn, actor_username, "DEPT_RENAME", "department", dept_id, f"{old_name} -> {new_name}", f"Bereich aktualisiert ({emp_cnt} MA, {entry_cnt} Buchungen)")
        return True, f"Bereich '{new_name}' (Standort: {target_loc}) gespeichert."

    def delete_department(self, actor_username: str, dept_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            if conn.execute("SELECT COUNT(*) AS cnt FROM departments").fetchone()["cnt"] <= 1:
                return False, "Mindestens ein Bereich muss erhalten bleiben."
            old = conn.execute("SELECT * FROM departments WHERE id = ?", (dept_id,)).fetchone()
            if not old:
                return False, "Bereich nicht gefunden."
            name = old["name"]
            emp_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM employees WHERE default_bereich = ?", (name,)).fetchone()["cnt"]
            entry_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM time_entries WHERE bereich = ?", (name,)).fetchone()["cnt"]
            if emp_cnt > 0 or entry_cnt > 0:
                return False, f"'{name}' wird noch verwendet ({emp_cnt} Mitarbeiter, {entry_cnt} Buchungen)."
            conn.execute("DELETE FROM departments WHERE id = ?", (dept_id,))
            self._write_audit(conn, actor_username, "DEPT_DELETE", "department", dept_id, name, f"Ungenutzten Bereich gelöscht: '{name}'")
        return True, f"Bereich '{name}' wurde gelöscht."

    def list_locations(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM locations ORDER BY sort_order ASC, name COLLATE NOCASE ASC").fetchall()]

    def get_location_names(self) -> List[str]:
        locs = [loc["name"] for loc in self.list_locations()]
        return locs if locs else ["Chemnitz"]

    def get_state_for_location(self, loc_name: str) -> str:
        clean = (loc_name or "").strip()
        with self._connect() as conn:
            if clean:
                row = conn.execute("SELECT bundesland FROM locations WHERE LOWER(name) = LOWER(?)", (clean,)).fetchone()
                if row and row["bundesland"]:
                    return row["bundesland"]
            first = conn.execute("SELECT bundesland FROM locations ORDER BY sort_order ASC, id ASC LIMIT 1").fetchone()
            return first["bundesland"] if first and first["bundesland"] else "Sachsen"

    def _ensure_location_exists(self, conn: sqlite3.Connection, name: str, bundesland: str = "Sachsen") -> str:
        clean = (name or "").strip()
        if not clean:
            row = conn.execute("SELECT name FROM locations ORDER BY sort_order ASC, id ASC LIMIT 1").fetchone()
            return row["name"] if row else "Chemnitz"
        existing = conn.execute("SELECT name FROM locations WHERE LOWER(name) = LOWER(?)", (clean,)).fetchone()
        if existing:
            return existing["name"]
        max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM locations").fetchone()["m"]
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute("INSERT INTO locations (name, bundesland, sort_order, created_at) VALUES (?, ?, ?, ?)", (clean, bundesland or "Sachsen", max_ord + 1, now))
        return clean

    def create_location(self, actor_username: str, name: str, bundesland: str) -> Tuple[bool, str]:
        name, bundesland = name.strip(), bundesland.strip() or "Sachsen"
        if not name:
            return False, "Der Standortname darf nicht leer sein."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                if conn.execute("SELECT id FROM locations WHERE LOWER(name) = LOWER(?)", (name,)).fetchone():
                    return False, f"Der Standort '{name}' existiert bereits."
                max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM locations").fetchone()["m"]
                cur = conn.execute("INSERT INTO locations (name, bundesland, sort_order, created_at) VALUES (?, ?, ?, ?)", (name, bundesland, max_ord + 1, now))
                self._write_audit(conn, actor_username, "LOC_CREATE", "location", cur.lastrowid, name, f"Neuer Standort angelegt: '{name}' ({bundesland})")
            return True, f"Standort '{name}' ({bundesland}) wurde angelegt."
        except sqlite3.IntegrityError:
            return False, f"Der Standort '{name}' existiert bereits."

    def update_location(self, actor_username: str, loc_id: int, new_name: str, new_bundesland: str) -> Tuple[bool, str]:
        new_name, new_bundesland = new_name.strip(), new_bundesland.strip() or "Sachsen"
        if not new_name:
            return False, "Der Standortname darf nicht leer sein."
        with self._connect() as conn:
            old = conn.execute("SELECT * FROM locations WHERE id = ?", (loc_id,)).fetchone()
            if not old:
                return False, "Standort nicht gefunden."
            old_name, old_bl = old["name"], old["bundesland"]
            if old_name == new_name and old_bl == new_bundesland:
                return True, "Keine Änderung vorgenommen."
            if conn.execute("SELECT id FROM locations WHERE LOWER(name) = LOWER(?) AND id != ?", (new_name, loc_id)).fetchone():
                return False, f"Ein anderer Standort heißt bereits '{new_name}'."
            conn.execute("UPDATE locations SET name = ?, bundesland = ? WHERE id = ?", (new_name, new_bundesland, loc_id))
            emp_cnt = conn.execute("UPDATE employees SET location_name = ? WHERE location_name = ?", (new_name, old_name)).rowcount if old_name != new_name else 0
            self._write_audit(conn, actor_username, "LOC_RENAME", "location", loc_id, f"{old_name} -> {new_name}", f"Standort aktualisiert ({emp_cnt} MA)")
        return True, f"Standort '{new_name}' gespeichert."

    def delete_location(self, actor_username: str, loc_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            if conn.execute("SELECT COUNT(*) AS cnt FROM locations").fetchone()["cnt"] <= 1:
                return False, "Mindestens ein Standort muss erhalten bleiben."
            old = conn.execute("SELECT * FROM locations WHERE id = ?", (loc_id,)).fetchone()
            if not old:
                return False, "Standort nicht gefunden."
            name = old["name"]
            emp_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM employees WHERE location_name = ?", (name,)).fetchone()["cnt"]
            if emp_cnt > 0:
                return False, f"Standort '{name}' wird noch von {emp_cnt} Mitarbeiter(n) verwendet."
            conn.execute("DELETE FROM locations WHERE id = ?", (loc_id,))
            self._write_audit(conn, actor_username, "LOC_DELETE", "location", loc_id, name, f"Standort gelöscht: '{name}'")
        return True, f"Standort '{name}' wurde gelöscht."

    def authenticate_user(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?) AND is_active = 1", (username.strip(),)).fetchone()
            if row and verify_password(password, row["password_hash"]):
                return dict(row)
        return None

    def list_users(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT id, username, display_name, role, assigned_departments, is_active, created_at FROM users ORDER BY username").fetchall()]

    def create_user(self, actor_username: str, username: str, display_name: str, role: str, password: str, assigned_departments: Optional[List[str]] = None) -> Tuple[bool, str]:
        username = username.strip()
        display_name = display_name.strip() or username
        if not username or not password:
            return False, "Benutzername und Passwort dürfen nicht leer sein."
        if role not in ("operator", "dept_lead", "admin"):
            return False, "Ungültige Rolle."
        depts_clean = sorted({str(d).strip() for d in (assigned_departments or []) if str(d).strip()})
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        role_de = {"admin": "Administrator", "dept_lead": "Abteilungsleiter", "operator": "Bediener"}[role]
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    "INSERT INTO users (username, display_name, role, password_hash, assigned_departments, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                    (username, display_name, role, hash_password(password), json.dumps(depts_clean, ensure_ascii=False), now),
                )
                extra = f", Bereiche: {', '.join(depts_clean)}" if depts_clean else ""
                self._write_audit(conn, actor_username, "USER_CREATE", "user", cur.lastrowid, f"{username} ({display_name})", f"Neuer Benutzer angelegt (Rolle: {role_de}{extra})")
            return True, f"Benutzer '{username}' wurde angelegt."
        except sqlite3.IntegrityError:
            return False, f"Benutzername '{username}' existiert bereits."

    def reset_user_password(self, actor_username: str, user_id: int, new_password: str) -> Tuple[bool, str]:
        if not new_password:
            return False, "Neues Passwort darf nicht leer sein."
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return False, "Benutzer nicht gefunden."
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_password), user_id))
            self._write_audit(conn, actor_username, "USER_PW_RESET", "user", user_id, f"{row['username']} ({row['display_name']})", "Passwort wurde neu gesetzt")
        return True, f"Passwort für '{row['username']}' aktualisiert."

    def delete_user(self, actor_username: str, user_id: int) -> Tuple[bool, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return False, "Benutzer nicht gefunden."
            if row["role"] == "admin" and conn.execute("SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1").fetchone()["cnt"] <= 1:
                return False, "Der letzte aktive Administrator kann nicht gelöscht werden."
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            role_de = "Administrator" if row["role"] == "admin" else "Bediener"
            self._write_audit(conn, actor_username, "USER_DELETE", "user", user_id, f"{row['username']} ({row['display_name']})", f"Benutzer gelöscht (Rolle war: {role_de})")
        return True, f"Benutzer '{row['username']}' wurde endgültig gelöscht."

    def list_employees(self, include_inactive: bool = False) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            sql = "SELECT * FROM employees ORDER BY nachname COLLATE NOCASE, vorname COLLATE NOCASE" if include_inactive else "SELECT * FROM employees WHERE is_active = 1 ORDER BY nachname COLLATE NOCASE, vorname COLLATE NOCASE"
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def get_employee_by_id(self, emp_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM employees WHERE id = ?", (emp_id,)).fetchone()
            return dict(row) if row else None

    def find_employee_by_pos_nr(self, pos_nr: str) -> Optional[Dict[str, Any]]:
        clean = (pos_nr or "").strip().lower()
        if not clean:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM employees WHERE is_active = 1 AND LOWER(TRIM(pos_nr)) = ? LIMIT 1", (clean,)).fetchone()
            return dict(row) if row else None

    def create_employee(self, actor_username: str, pos_nr: str, nachname: str, vorname: str, wochenstunden: float = 40.0, abwesenheitsstunden: float = 8.0, default_bereich: str = "", location_name: str = "Chemnitz") -> Tuple[bool, str]:
        nachname, vorname, pos_nr = nachname.strip(), vorname.strip(), pos_nr.strip()
        if not nachname and not vorname:
            return False, "Nachname oder Vorname muss angegeben werden."
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            bereich = self._ensure_department_exists(conn, default_bereich)
            loc = self._ensure_location_exists(conn, location_name)
            cur = conn.execute(
                "INSERT INTO employees (pos_nr, nachname, vorname, wochenstunden, abwesenheitsstunden, default_bereich, location_name, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (pos_nr, nachname, vorname, float(wochenstunden), float(abwesenheitsstunden), bereich, loc, now),
            )
            self._write_audit(conn, actor_username, "EMP_CREATE", "employee", cur.lastrowid, f"{pos_nr} - {nachname}, {vorname}", f"Mitarbeiter angelegt ({bereich}, {loc})")
        return True, f"Mitarbeiter '{nachname}, {vorname}' angelegt."

    def update_employee(self, actor_username: str, emp_id: int, pos_nr: str, nachname: str, vorname: str, wochenstunden: float, abwesenheitsstunden: float, default_bereich: str, location_name: str = "Chemnitz", is_active: int = 1) -> Tuple[bool, str]:
        with self._connect() as conn:
            old = conn.execute("SELECT * FROM employees WHERE id = ?", (emp_id,)).fetchone()
            if not old:
                return False, "Mitarbeiter nicht gefunden."
            bereich = self._ensure_department_exists(conn, default_bereich)
            loc = self._ensure_location_exists(conn, location_name)
            old_d = dict(old)
            new_d = {
                "pos_nr": pos_nr.strip(), "nachname": nachname.strip(), "vorname": vorname.strip(),
                "wochenstunden": float(wochenstunden), "abwesenheitsstunden": float(abwesenheitsstunden),
                "default_bereich": bereich, "location_name": loc, "is_active": int(is_active),
            }
            diffs = [f"{lbl}: {old_d.get(k)} -> {new_d[k]}" for k, lbl in [("pos_nr", "PNr"), ("nachname", "Nachname"), ("vorname", "Vorname"), ("wochenstunden", "Wochenstd."), ("abwesenheitsstunden", "Abw.-Std."), ("default_bereich", "Bereich"), ("location_name", "Standort"), ("is_active", "Aktiv")] if old_d.get(k) != new_d[k]]
            if not diffs:
                return True, "Keine Änderungen vorgenommen."
            conn.execute(
                "UPDATE employees SET pos_nr = ?, nachname = ?, vorname = ?, wochenstunden = ?, abwesenheitsstunden = ?, default_bereich = ?, location_name = ?, is_active = ? WHERE id = ?",
                (new_d["pos_nr"], new_d["nachname"], new_d["vorname"], new_d["wochenstunden"], new_d["abwesenheitsstunden"], new_d["default_bereich"], new_d["location_name"], new_d["is_active"], emp_id),
            )
            self._write_audit(conn, actor_username, "EMP_UPDATE", "employee", emp_id, f"{new_d['pos_nr']} - {new_d['nachname']}, {new_d['vorname']}", "; ".join(diffs), old_d, new_d)
        return True, "Stammdaten gespeichert und protokolliert."

    def delete_employees_permanently(self, actor_username: str, emp_ids: List[int]) -> Tuple[int, str]:
        if not emp_ids:
            return 0, "Keine Mitarbeiter ausgewählt."
        deleted = 0
        with self._connect() as conn:
            for eid in emp_ids:
                old = conn.execute("SELECT * FROM employees WHERE id = ?", (eid,)).fetchone()
                if not old:
                    continue
                old_d = dict(old)
                conn.execute("DELETE FROM employees WHERE id = ?", (eid,))
                self._write_audit(conn, actor_username, "EMP_DELETE", "employee", eid, f"{old_d['pos_nr']} - {old_d['nachname']}, {old_d['vorname']}", "Mitarbeiter endgültig gelöscht", old_d, None)
                deleted += 1
        return deleted, f"{deleted} Mitarbeiter endgültig gelöscht."

    def import_employees_csv(self, actor_username: str, csv_path: str) -> Tuple[int, int, str]:
        with open(csv_path, "rb") as f:
            raw_bytes = f.read()
        text = None
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            return 0, 0, "Datei-Kodierung konnte nicht gelesen werden."
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if not lines:
            return 0, 0, "Die CSV-Datei ist leer."
        delimiter = ";" if ";" in lines[0] else ","
        reader = csv.reader(lines, delimiter=delimiter)
        created = skipped = 0
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        def parse_num(val: str, default: float) -> float:
            try:
                return float((val or "").strip().replace(",", "."))
            except ValueError:
                return default

        with self._connect() as conn:
            existing = conn.execute("SELECT LOWER(TRIM(pos_nr)) AS p, LOWER(TRIM(nachname)) AS nn, LOWER(TRIM(vorname)) AS vn FROM employees").fetchall()
            existing_names = {(r["nn"], r["vn"]) for r in existing if r["nn"] and r["vn"]}
            existing_pos = {r["p"] for r in existing if r["p"]}
            for row_idx, row in enumerate(reader):
                if len(row) < 2:
                    continue
                pos_raw = row[0].strip()
                nachname = row[1].strip() if len(row) > 1 else ""
                vorname = row[2].strip() if len(row) > 2 else ""
                if row_idx == 0 and pos_raw.lower() in ("pos", "pnr", "personalnummer") and nachname.lower() == "nachname":
                    continue
                if not nachname and not vorname:
                    continue
                key_name = (nachname.lower(), vorname.lower())
                if (nachname and vorname and key_name in existing_names) or (not nachname and pos_raw.lower() in existing_pos):
                    skipped += 1
                    continue
                w_std = parse_num(row[3], 40.0) if len(row) > 3 else 40.0
                a_std = parse_num(row[4], 8.0) if len(row) > 4 else 8.0
                bereich = self._ensure_department_exists(conn, row[5].strip() if len(row) > 5 else "")
                loc = self._ensure_location_exists(conn, row[6].strip() if len(row) > 6 else "Chemnitz")
                conn.execute(
                    "INSERT INTO employees (pos_nr, nachname, vorname, wochenstunden, abwesenheitsstunden, default_bereich, location_name, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
                    (pos_raw, nachname, vorname, w_std, a_std, bereich, loc, now),
                )
                existing_names.add(key_name)
                if pos_raw:
                    existing_pos.add(pos_raw.lower())
                created += 1
            self._write_audit(conn, actor_username, "CSV_IMPORT", "employee", None, os.path.basename(csv_path), f"CSV-Import: {created} neu, {skipped} übersprungen")
        return created, skipped, f"Import abgeschlossen: {created} neu angelegt, {skipped} übersprungen."

    def _shift_minutes_on_date(self, conn: sqlite3.Connection, employee_id: int, work_date: str) -> int:
        same_day = conn.execute(
            "SELECT kommen, gehen, pause_min, net_minutes FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'SHIFT'",
            (employee_id, work_date),
        ).fetchall()
        total = 0
        for r in same_day:
            segs = split_shift_minutes_across_midnight(work_date, r["kommen"] or "", r["gehen"] or "", int(r["pause_min"] or 0))
            if segs:
                total += sum(m_len for d_str, m_len in segs if d_str == work_date)
            else:
                total += int(r["net_minutes"] or 0)

        prev_date = (datetime.strptime(work_date, "%Y-%m-%d").date() - timedelta(days=1)).strftime("%Y-%m-%d")
        prev_day = conn.execute(
            "SELECT kommen, gehen, pause_min FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'SHIFT'",
            (employee_id, prev_date),
        ).fetchall()
        for r in prev_day:
            segs = split_shift_minutes_across_midnight(prev_date, r["kommen"] or "", r["gehen"] or "", int(r["pause_min"] or 0))
            total += sum(m_len for d_str, m_len in segs if d_str == work_date)
        return total

    def _recalc_day_special_entries(self, conn: sqlite3.Connection, employee_id: int, work_date: str) -> None:
        emp = conn.execute("SELECT abwesenheitsstunden, location_name FROM employees WHERE id = ?", (employee_id,)).fetchone()
        if not emp:
            return
        worked_mins = self._shift_minutes_on_date(conn, employee_id, work_date)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for sr in conn.execute("SELECT id FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'ABSENCE' AND absence_type = 'Bereitschaft'", (employee_id, work_date)).fetchall():
            conn.execute("UPDATE time_entries SET net_minutes = ?, updated_at = ? WHERE id = ?", (max(0, 1440 - worked_mins), now, sr["id"]))
        hol_rows = conn.execute("SELECT id FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'ABSENCE' AND absence_type = 'Feiertag'", (employee_id, work_date)).fetchall()
        if hol_rows:
            base_ft = int(round(float(emp["abwesenheitsstunden"] or 8.0) * 60))
            rem_ft = max(0, base_ft - worked_mins)
            for hr in hol_rows:
                conn.execute("UPDATE time_entries SET net_minutes = ?, updated_at = ? WHERE id = ?", (rem_ft, now, hr["id"]))

    def check_shift_overlap(self, employee_id: int, work_date: str, kommen: str, gehen: str) -> Optional[str]:
        s_new, e_new = _parse_hhmm(kommen), _parse_hhmm(gehen)
        if s_new is None or e_new is None:
            return None
        if e_new < s_new:
            e_new += 24 * 60
        with self._connect() as conn:
            rows = conn.execute("SELECT kommen, gehen, bereich FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'SHIFT'", (employee_id, work_date)).fetchall()
        for r in rows:
            s_old, e_old = _parse_hhmm(r["kommen"] or ""), _parse_hhmm(r["gehen"] or "")
            if s_old is None or e_old is None:
                continue
            if e_old < s_old:
                e_old += 24 * 60
            if max(s_new, s_old) < min(e_new, e_old):
                return f"Überschneidung mit bestehendem Dienst ({r['bereich']} {r['kommen']}-{r['gehen']})."
        return None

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
        prev_date_str = (datetime.strptime(d_str, "%Y-%m-%d").date() - timedelta(days=1)).strftime("%Y-%m-%d")
        now_hm = now_dt.strftime("%H:%M")
        now_ts = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        full_name = f"{emp['nachname']}, {emp['vorname']} (PNr {emp['pos_nr']})"
        ap_rules = self.get_autopause_rules()

        with self._connect() as conn:
            stale_prev = conn.execute(
                """
                SELECT id FROM time_entries
                WHERE employee_id = ? AND work_date = ? AND entry_type = 'SHIFT'
                  AND (gehen IS NULL OR TRIM(gehen) = '')
                """,
                (eid, prev_date_str),
            ).fetchall()
            for sp in stale_prev:
                conn.execute(
                    "UPDATE time_entries SET needs_clarification = 1, note = CASE WHEN note = '' THEN 'in Klärung: Vortag offen' ELSE note || ' | in Klärung: Vortag offen' END, updated_at = ? WHERE id = ?",
                    (now_ts, sp["id"]),
                )

            day_shifts = conn.execute(
                "SELECT * FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'SHIFT' ORDER BY id ASC",
                (eid, d_str),
            ).fetchall()

            if len(day_shifts) == 0:
                note_txt = "QR-Scan (Vortag war offen)" if stale_prev else "QR-Scan"
                clar_flag = 1 if stale_prev else 0
                conn.execute(
                    """
                    INSERT INTO time_entries (
                        employee_id, work_date, bereich, entry_type,
                        kommen, gehen, pause_min, absence_type, net_minutes,
                        note, is_modified, needs_clarification, created_at, updated_at
                    )
                    VALUES (?, ?, ?, 'SHIFT', ?, '', 0, '', 0, ?, 0, ?, ?, ?)
                    """,
                    (eid, d_str, emp["default_bereich"], now_hm, note_txt, clar_flag, now_ts, now_ts),
                )
                self._recalc_day_special_entries(conn, eid, d_str)
                if clar_flag:
                    return "manual", f"in Klärung ({full_name}): KOMMEN {now_hm} erfasst, Vortag war noch offen."
                return "ok", f"1. Scan (KOMMEN {now_hm}): {full_name} [{emp['default_bereich']}]"

            if len(day_shifts) == 1 and not (day_shifts[0]["gehen"] or "").strip():
                open_row = day_shifts[0]
                eff_pause = apply_autopause_minutes(open_row["kommen"], now_hm, int(open_row["pause_min"] or 0), rules=ap_rules)
                net_min = calc_net_minutes(open_row["kommen"], now_hm, int(open_row["pause_min"] or 0), autopause_rules=ap_rules)
                conn.execute(
                    "UPDATE time_entries SET gehen = ?, pause_min = ?, net_minutes = ?, updated_at = ? WHERE id = ?",
                    (now_hm, eff_pause, net_min, now_ts, open_row["id"]),
                )
                self._recalc_day_special_entries(conn, eid, open_row["work_date"])
                return "ok", f"2. Scan (GEHEN {now_hm}): {full_name} [{open_row['bereich']}]"

            conn.execute(
                """
                INSERT INTO time_entries (
                    employee_id, work_date, bereich, entry_type,
                    kommen, gehen, pause_min, absence_type, net_minutes,
                    note, is_modified, needs_clarification, created_at, updated_at
                )
                VALUES (?, ?, ?, 'SHIFT', ?, '', 0, '', 0, 'in Klärung: Mehrfach-/Zusatzscan', 0, 1, ?, ?)
                """,
                (eid, d_str, "in Klärung", now_hm, now_ts, now_ts),
            )
            return "manual", f"in Klärung ({full_name}): Zusatzscan {now_hm} am {d_str} unter 'in Klärung' markiert."

    def get_entries_for_date(self, work_date: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT t.*, e.pos_nr, e.nachname, e.vorname, e.abwesenheitsstunden, e.location_name
                FROM time_entries t
                JOIN employees e ON e.id = t.employee_id
                WHERE t.work_date = ?
                ORDER BY e.nachname COLLATE NOCASE, e.vorname COLLATE NOCASE, t.id ASC
                """,
                (work_date,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_entries_for_employee_month(self, employee_id: int, year: int, month: int) -> List[Dict[str, Any]]:
        prefix = f"{year:04d}-{month:02d}-"
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM time_entries WHERE employee_id = ? AND work_date LIKE ? ORDER BY work_date ASC, id ASC",
                (employee_id, prefix + "%"),
            ).fetchall()
            return [dict(r) for r in rows]

    def add_shift_entries_bulk(self, employee_ids: List[int], work_date: str, bereich: str, kommen: str, gehen: str = "", pause_min: int = 0, note: str = "") -> int:
        if not employee_ids:
            return 0
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ap_rules = self.get_autopause_rules()
        eff_pause = apply_autopause_minutes(kommen, gehen, pause_min, rules=ap_rules) if gehen.strip() else int(pause_min or 0)
        net_min = calc_net_minutes(kommen, gehen, pause_min, autopause_rules=ap_rules) if gehen.strip() else 0
        note_clean = (note or "").strip()
        inserted = 0
        d_cur = datetime.strptime(work_date, "%Y-%m-%d").date()
        d_next = (d_cur + timedelta(days=1)).strftime("%Y-%m-%d")

        with self._connect() as conn:
            bereich_clean = self._ensure_department_exists(conn, bereich)
            for eid in employee_ids:
                conn.execute(
                    """
                    INSERT INTO time_entries (
                        employee_id, work_date, bereich, entry_type,
                        kommen, gehen, pause_min, absence_type, net_minutes,
                        note, is_modified, needs_clarification, created_at, updated_at
                    )
                    VALUES (?, ?, ?, 'SHIFT', ?, ?, ?, '', ?, ?, 0, 0, ?, ?)
                    """,
                    (eid, work_date, bereich_clean, kommen.strip(), gehen.strip(), eff_pause, net_min, note_clean, now, now),
                )
                inserted += 1
            for eid in employee_ids:
                self._recalc_day_special_entries(conn, eid, work_date)
                self._recalc_day_special_entries(conn, eid, d_next)
        return inserted

    def add_absence_range_bulk(self, employee_ids: List[int], date_from: str, date_to: str, absence_type: str, skip_weekends: bool = False, note: str = "") -> Tuple[int, int]:
        if not employee_ids:
            return 0, 0
        d_start = datetime.strptime(date_from, "%Y-%m-%d").date()
        d_end = datetime.strptime(date_to, "%Y-%m-%d").date()
        if d_end < d_start:
            d_start, d_end = d_end, d_start
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        note_clean = (note or "").strip()
        inserted = updated = 0

        with self._connect() as conn:
            for eid in employee_ids:
                emp = conn.execute("SELECT default_bereich, abwesenheitsstunden FROM employees WHERE id = ?", (eid,)).fetchone()
                if not emp:
                    continue
                base_min = 1440 if absence_type == "Bereitschaft" else int(round(float(emp["abwesenheitsstunden"]) * 60))
                cur_d = d_start
                while cur_d <= d_end:
                    if skip_weekends and cur_d.weekday() >= 5:
                        cur_d += timedelta(days=1)
                        continue
                    d_str = cur_d.strftime("%Y-%m-%d")
                    worked_m = self._shift_minutes_on_date(conn, eid, d_str)
                    net_min = max(0, base_min - worked_m) if absence_type in ("Bereitschaft", "Feiertag") else base_min
                    existing = conn.execute("SELECT id, note FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'ABSENCE' LIMIT 1", (eid, d_str)).fetchone()
                    if existing:
                        new_note = note_clean if note_clean else (existing["note"] or "")
                        conn.execute("UPDATE time_entries SET absence_type = ?, net_minutes = ?, note = ?, updated_at = ? WHERE id = ?", (absence_type, net_min, new_note, now, existing["id"]))
                        updated += 1
                    else:
                        conn.execute(
                            """
                            INSERT INTO time_entries (
                                employee_id, work_date, bereich, entry_type,
                                kommen, gehen, pause_min, absence_type, net_minutes,
                                note, is_modified, needs_clarification, created_at, updated_at
                            )
                            VALUES (?, ?, ?, 'ABSENCE', '', '', 0, ?, ?, ?, 0, 0, ?, ?)
                            """,
                            (eid, d_str, emp["default_bereich"], absence_type, net_min, note_clean, now, now),
                        )
                        inserted += 1
                    cur_d += timedelta(days=1)
        return inserted, updated

    def clock_out_open_shifts_bulk(self, employee_ids: List[int], work_date: str, gehen: str, pause_min: Optional[int] = None) -> int:
        if not employee_ids:
            return 0
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ap_rules = self.get_autopause_rules()
        updated = 0
        d_cur = datetime.strptime(work_date, "%Y-%m-%d").date()
        d_next = (d_cur + timedelta(days=1)).strftime("%Y-%m-%d")

        with self._connect() as conn:
            for eid in employee_ids:
                open_rows = conn.execute(
                    "SELECT * FROM time_entries WHERE employee_id = ? AND work_date = ? AND entry_type = 'SHIFT' AND (gehen IS NULL OR TRIM(gehen) = '')",
                    (eid, work_date),
                ).fetchall()
                for r in open_rows:
                    base_p = int(pause_min) if pause_min is not None else int(r["pause_min"] or 0)
                    eff_p = apply_autopause_minutes(r["kommen"], gehen, base_p, rules=ap_rules)
                    net_min = calc_net_minutes(r["kommen"], gehen, base_p, autopause_rules=ap_rules)
                    conn.execute("UPDATE time_entries SET gehen = ?, pause_min = ?, net_minutes = ?, updated_at = ? WHERE id = ?", (gehen.strip(), eff_p, net_min, now, r["id"]))
                    updated += 1
            for eid in employee_ids:
                self._recalc_day_special_entries(conn, eid, work_date)
                self._recalc_day_special_entries(conn, eid, d_next)
        return updated

    def update_time_entry_audited(
        self,
        actor_username: str,
        entry_id: int,
        bereich: str,
        entry_type: str,
        kommen: str,
        gehen: str,
        pause_min: int,
        absence_type: str,
        note: str = "",
        clear_clarification: bool = False,
    ) -> Tuple[bool, str]:
        ap_rules = self.get_autopause_rules()
        with self._connect() as conn:
            old = conn.execute(
                """
                SELECT t.*, e.pos_nr, e.nachname, e.vorname, e.abwesenheitsstunden
                FROM time_entries t
                JOIN employees e ON e.id = t.employee_id
                WHERE t.id = ?
                """,
                (entry_id,),
            ).fetchone()
            if not old:
                return False, "Datensatz nicht gefunden."

            old_d = dict(old)
            bereich_clean = self._ensure_department_exists(conn, bereich or old_d["bereich"])
            kommen, gehen = kommen.strip(), gehen.strip()
            pause_min = int(pause_min or 0)
            absence_type = absence_type.strip()
            note_clean = (note or "").strip()
            clar_val = 0 if (clear_clarification or (bereich_clean and bereich_clean != "in Klärung")) else int(old_d.get("needs_clarification") or 0)

            if entry_type == "ABSENCE":
                kommen = gehen = ""
                pause_min = 0
                worked_m = self._shift_minutes_on_date(conn, old_d["employee_id"], old_d["work_date"])
                if absence_type == "Bereitschaft":
                    net_min = max(0, 1440 - worked_m)
                elif absence_type == "Feiertag":
                    net_min = max(0, int(round(float(old_d["abwesenheitsstunden"] or 8.0) * 60)) - worked_m)
                else:
                    net_min = int(round(float(old_d["abwesenheitsstunden"]) * 60))
            else:
                entry_type = "SHIFT"
                absence_type = ""
                pause_min = apply_autopause_minutes(kommen, gehen, pause_min, rules=ap_rules) if gehen else pause_min
                net_min = calc_net_minutes(kommen, gehen, pause_min, autopause_rules=ap_rules) if gehen else 0

            type_de = {"SHIFT": "Dienst/Schicht", "ABSENCE": "Abwesenheit"}
            diffs = []
            if old_d["bereich"] != bereich_clean:
                diffs.append(f"Bereich: {old_d['bereich']} -> {bereich_clean}")
            if old_d["entry_type"] != entry_type:
                diffs.append(f"Typ: {type_de.get(old_d['entry_type'])} -> {type_de.get(entry_type)}")
            if (old_d["kommen"] or "") != kommen:
                diffs.append(f"Kommen: {old_d['kommen'] or '-'} -> {kommen or '-'}")
            if (old_d["gehen"] or "") != gehen:
                diffs.append(f"Gehen: {old_d['gehen'] or '-'} -> {gehen or '-'}")
            if int(old_d["pause_min"] or 0) != pause_min:
                diffs.append(f"Pause: {old_d['pause_min']} Min -> {pause_min} Min")
            if (old_d["absence_type"] or "") != absence_type:
                diffs.append(f"Abwesenheit: {old_d['absence_type'] or '-'} -> {absence_type or '-'}")
            if (old_d.get("note") or "") != note_clean:
                diffs.append(f"Notiz: '{old_d.get('note') or '-'}' -> '{note_clean or '-'}'")
            if int(old_d.get("needs_clarification") or 0) != clar_val:
                diffs.append("Klärung erledigt")

            if not diffs:
                return True, "Keine Änderungen festgestellt."

            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                """
                UPDATE time_entries
                SET bereich = ?, entry_type = ?, kommen = ?, gehen = ?,
                    pause_min = ?, absence_type = ?, net_minutes = ?,
                    note = ?, is_modified = 1, needs_clarification = ?, updated_at = ?
                WHERE id = ?
                """,
                (bereich_clean, entry_type, kommen, gehen, pause_min, absence_type, net_min, note_clean, clar_val, now, entry_id),
            )
            after_d = {"work_date": old_d["work_date"], "bereich": bereich_clean, "entry_type": entry_type, "kommen": kommen, "gehen": gehen, "pause_min": pause_min, "absence_type": absence_type, "net_minutes": net_min, "note": note_clean}
            target_label = f"{old_d['pos_nr']} - {old_d['nachname']}, {old_d['vorname']} ({old_d['work_date']})"
            d_next = (datetime.strptime(old_d["work_date"], "%Y-%m-%d").date() + timedelta(days=1)).strftime("%Y-%m-%d")
            self._recalc_day_special_entries(conn, old_d["employee_id"], old_d["work_date"])
            self._recalc_day_special_entries(conn, old_d["employee_id"], d_next)
            self._write_audit(conn, actor_username, "ENTRY_UPDATE", "time_entry", entry_id, target_label, "; ".join(diffs), old_d, after_d)
        return True, "Änderung gespeichert, im Audit-Log erfasst und gelb markiert."

    def delete_time_entries_audited(self, actor_username: str, entry_ids: List[int]) -> Tuple[int, str]:
        if not entry_ids:
            return 0, "Keine Datensätze zum Löschen ausgewählt."
        deleted = 0
        affected_pairs = set()
        with self._connect() as conn:
            for eid in entry_ids:
                old = conn.execute("SELECT t.*, e.pos_nr, e.nachname, e.vorname FROM time_entries t JOIN employees e ON e.id = t.employee_id WHERE t.id = ?", (eid,)).fetchone()
                if not old:
                    continue
                old_d = dict(old)
                desc = f"Abwesenheit '{old_d['absence_type']}' ({old_d['bereich']})" if old_d["entry_type"] == "ABSENCE" else f"Dienst {old_d['bereich']} ({old_d['kommen'] or '-'} bis {old_d['gehen'] or '-'})"
                conn.execute("DELETE FROM time_entries WHERE id = ?", (eid,))
                d_cur = datetime.strptime(old_d["work_date"], "%Y-%m-%d").date()
                affected_pairs.add((old_d["employee_id"], old_d["work_date"]))
                affected_pairs.add((old_d["employee_id"], (d_cur + timedelta(days=1)).strftime("%Y-%m-%d")))
                self._write_audit(conn, actor_username, "ENTRY_DELETE", "time_entry", eid, f"{old_d['pos_nr']} - {old_d['nachname']}, {old_d['vorname']} ({old_d['work_date']})", f"Endgültig gelöscht: {desc}", old_d, None)
                deleted += 1
        with self._connect() as conn:
            for a_eid, a_date in affected_pairs:
                self._recalc_day_special_entries(conn, a_eid, a_date)
        return deleted, f"{deleted} Datensatz/Datensätze endgültig gelöscht."

    def get_monthly_matrix(self, year: int, month: int) -> List[Dict[str, Any]]:
        prefix = f"{year:04d}-{month:02d}-"
        employees = self.list_employees(include_inactive=False)
        with self._connect() as conn:
            entries = conn.execute("SELECT * FROM time_entries WHERE work_date LIKE ? ORDER BY work_date ASC, id ASC", (prefix + "%",)).fetchall()

        by_emp: Dict[int, List[Dict[str, Any]]] = {}
        for r in entries:
            by_emp.setdefault(r["employee_id"], []).append(dict(r))

        matrix_rows: List[Dict[str, Any]] = []
        for emp in employees:
            eid = emp["id"]
            emp_entries = by_emp.get(eid, [])
            primary_loc = self.get_location_for_department(emp.get("default_bereich") or "")
            workdays = count_workdays_in_month(year, month, state=self.get_state_for_location(primary_loc))

            non_standby = [e for e in emp_entries if not (e["entry_type"] == "ABSENCE" and e["absence_type"] == "Bereitschaft")]
            standby = [e for e in emp_entries if e["entry_type"] == "ABSENCE" and e["absence_type"] == "Bereitschaft"]

            soll_hours = (float(emp["wochenstunden"]) / 5.0) * workdays
            diff_hours = (sum(int(e["net_minutes"] or 0) for e in non_standby) / 60.0) - soll_hours

            used_bereiche = sorted({e["bereich"] for e in non_standby}) or [emp["default_bereich"]]
            if emp["default_bereich"] in used_bereiche:
                used_bereiche.remove(emp["default_bereich"])
                used_bereiche.insert(0, emp["default_bereich"])

            row_specs: List[Tuple[str, str, List[Dict[str, Any]]]] = [("WORK_ABS", ber, [e for e in non_standby if e["bereich"] == ber]) for ber in used_bereiche]
            if standby:
                row_specs.append(("STANDBY", "Bereitschaft", standby))

            for idx_b, (row_kind, row_label, r_entries) in enumerate(row_specs):
                days: Dict[int, Dict[str, Any]] = {}
                total_minutes = 0
                for e in r_entries:
                    day_num = int(e["work_date"].split("-")[2])
                    cell = days.setdefault(day_num, {"minutes": 0, "labels": [], "is_modified": False, "clarification": False})
                    if e["is_modified"]:
                        cell["is_modified"] = True
                    if int(e.get("needs_clarification") or 0) == 1:
                        cell["clarification"] = True
                    if e["entry_type"] == "ABSENCE":
                        kuerzel = ABWESENHEITS_KUERZEL.get(e["absence_type"], e["absence_type"])
                        if kuerzel not in cell["labels"]:
                            cell["labels"].append(kuerzel)
                        total_minutes += int(e["net_minutes"] or 0)
                    else:
                        mins = int(e["net_minutes"] or 0)
                        cell["minutes"] += mins
                        total_minutes += mins

                day_display: Dict[int, str] = {}
                day_modified: Dict[int, bool] = {}
                day_clarification: Dict[int, bool] = {}
                for d_num, c_data in days.items():
                    day_modified[d_num] = c_data["is_modified"]
                    day_clarification[d_num] = c_data["clarification"]
                    if c_data["clarification"]:
                        day_display[d_num] = "in Klärung"
                    elif c_data["labels"]:
                        day_display[d_num] = "/".join(c_data["labels"])
                    elif c_data["minutes"] > 0:
                        day_display[d_num] = format_minutes_as_hours(c_data["minutes"])
                    else:
                        day_display[d_num] = "offen"

                is_primary = (idx_b == 0)
                is_standby_row = (row_kind == "STANDBY")
                row_loc = self.get_location_for_department(emp.get("default_bereich") or "") if is_standby_row else self.get_location_for_department(row_label)
                row_hol_days = get_holiday_dates_for_month(year, month, state=self.get_state_for_location(row_loc))
                matrix_rows.append({
                    "employee_id": eid, "pos_nr": emp["pos_nr"], "nachname": emp["nachname"], "vorname": emp["vorname"],
                    "location_name": row_loc, "holiday_days": sorted(row_hol_days), "bereich": row_label,
                    "is_secondary_row": not is_primary, "is_standby_row": is_standby_row,
                    "days": day_display, "day_modified": day_modified, "day_clarification": day_clarification,
                    "total_minutes": total_minutes, "total_hours_str": format_minutes_as_hours(total_minutes),
                    "soll_hours": soll_hours if is_primary else None,
                    "soll_hours_str": format_hours_signed(soll_hours).lstrip("+") if is_primary else "—",
                    "diff_hours": diff_hours if is_primary else None,
                    "diff_hours_str": format_hours_signed(diff_hours) if is_primary else "—",
                })
        return matrix_rows

    def clear_modified_flags_for_month(self, actor_username: str, year: int, month: int) -> int:
        prefix = f"{year:04d}-{month:02d}-"
        with self._connect() as conn:
            cnt = conn.execute("UPDATE time_entries SET is_modified = 0 WHERE work_date LIKE ? AND is_modified = 1", (prefix + "%",)).rowcount
            if cnt > 0:
                self._write_audit(conn, actor_username, "FLAGS_CLEARED", "month", None, f"Monat {month:02d}/{year}", f"{cnt} gelbe Markierungen freigegeben")
        return cnt

    def list_audit_logs(self, limit: int = 300, search: str = "") -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if search.strip():
                q = f"%{search.strip()}%"
                rows = conn.execute("SELECT * FROM audit_log WHERE username LIKE ? OR target_label LIKE ? OR diff_summary LIKE ? OR action LIKE ? ORDER BY id DESC LIMIT ?", (q, q, q, q, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    def find_earliest_open_shift_before(self, before_date: str) -> Optional[Dict[str, Any]]:
        """Liefert den ältesten noch offenen Dienst vor dem angegebenen Datum (YYYY-MM-DD)."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT t.id, t.work_date, t.kommen, t.bereich, e.pos_nr, e.nachname, e.vorname
                FROM time_entries t
                JOIN employees e ON e.id = t.employee_id
                WHERE t.work_date < ?
                  AND t.entry_type = 'SHIFT'
                  AND (t.gehen IS NULL OR TRIM(t.gehen) = '')
                ORDER BY t.work_date ASC, t.id ASC
                LIMIT 1
                """,
                (before_date,),
            ).fetchone()
            return dict(row) if row else None

    def export_composer_csv(
        self,
        out_path: str,
        year: int,
        month: int,
        bereich_filter: str,
        template: Dict[str, Any],
    ) -> Tuple[bool, str]:
        """Flexibler CSV-Export-Composer: Einzelbuchungen oder Monatssummen, Alias-Spalten, Fester Wert/Leer, Datums-/Zeitformat."""
        mode = template.get("mode", "entries")  # "entries" oder "monthly"
        delim = (template.get("delimiter") or ";")[:1] or ";"
        inc_hdr = bool(template.get("include_header", True))
        date_fmt = template.get("date_format", "DD.MM.YYYY")
        time_fmt = template.get("time_format", "HH:MM")  # "HH:MM" oder "DEC"
        col_specs = template.get("column_specs")
        if not isinstance(col_specs, list) or not col_specs:
            col_specs = [
                {"field": c, "header": c, "fixed_value": ""}
                for c in (template.get("columns") or [])
            ]

        def fmt_date(d_str: str) -> str:
            if not d_str or len(d_str) != 10 or "-" not in d_str:
                return d_str
            y, m, d = d_str.split("-")
            if date_fmt == "DD.MM.YYYY":
                return f"{d}.{m}.{y}"
            return d_str

        def fmt_mins(mins: int) -> str:
            if time_fmt == "DEC":
                return f"{int(mins or 0) / 60.0:.2f}".replace(".", ",")
            return format_minutes_as_hours(int(mins or 0))

        try:
            with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f, delimiter=delim)
                if inc_hdr:
                    writer.writerow([str(s.get("header") or s.get("field") or "") for s in col_specs])

                if mode == "monthly":
                    rows = [
                        r for r in self.get_monthly_matrix(year, month)
                        if bereich_filter == "ALLE" or r["bereich"] == bereich_filter
                    ]
                    month_label = f"{month:02d}/{year}" if date_fmt == "DD.MM.YYYY" else f"{year:04d}-{month:02d}"
                    for r in rows:
                        out_row = []
                        for s in col_specs:
                            fld = s.get("field", "")
                            if fld == "fixed_empty":
                                out_row.append(str(s.get("fixed_value") or ""))
                            elif fld == "work_date":
                                out_row.append(month_label)
                            elif fld in ("net_hhmm", "net_hours_dec"):
                                out_row.append(fmt_mins(int(r.get("total_minutes") or 0)))
                            else:
                                out_row.append(str(r.get(fld) if r.get(fld) is not None else ""))
                        writer.writerow(out_row)
                    return True, f"CSV-Export (Monatssummen, {len(rows)} Zeilen) gespeichert unter:\n{out_path}"
                else:
                    entries = self.get_entries_for_month_export(year, month, bereich_filter=bereich_filter)
                    for e in entries:
                        mins = int(e.get("net_minutes") or 0)
                        out_row = []
                        for s in col_specs:
                            fld = s.get("field", "")
                            if fld == "fixed_empty":
                                out_row.append(str(s.get("fixed_value") or ""))
                            elif fld == "work_date":
                                out_row.append(fmt_date(str(e.get("work_date") or "")))
                            elif fld == "net_hhmm":
                                out_row.append(format_minutes_as_hours(mins) if time_fmt == "HH:MM" else fmt_mins(mins))
                            elif fld == "net_hours_dec":
                                out_row.append(f"{mins / 60.0:.2f}".replace(".", ",") if time_fmt == "DEC" else fmt_mins(mins))
                            else:
                                out_row.append(str(e.get(fld) if e.get(fld) is not None else ""))
                        writer.writerow(out_row)
                    return True, f"CSV-Export (Einzelbuchungen, {len(entries)} Zeilen) gespeichert unter:\n{out_path}"
        except Exception as exc:
            return False, f"CSV-Export fehlgeschlagen: {exc}"

    def is_month_closed(self, year: int, month: int, bereich: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM month_closures WHERE year = ? AND month = ? AND bereich = ?",
                (int(year), int(month), bereich),
            ).fetchone()
            return row is not None

    def set_month_closed(self, actor_username: str, year: int, month: int, bereich: str, closed: bool) -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            if closed:
                conn.execute(
                    "INSERT INTO month_closures (year, month, bereich, closed_by, closed_at) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(year, month, bereich) DO UPDATE SET closed_by = excluded.closed_by, closed_at = excluded.closed_at",
                    (int(year), int(month), bereich, actor_username, now),
                )
                self._write_audit(conn, actor_username, "MONTH_CLOSE", "month", None, f"{bereich} ({month:02d}/{year})", "Monat abgeschlossen")
                return True, f"Monat {month:02d}/{year} für '{bereich}' abgeschlossen."
            conn.execute("DELETE FROM month_closures WHERE year = ? AND month = ? AND bereich = ?", (int(year), int(month), bereich))
            self._write_audit(conn, actor_username, "MONTH_CLOSE", "month", None, f"{bereich} ({month:02d}/{year})", "Monatsabschluss wieder geöffnet")
            return True, f"Monat {month:02d}/{year} für '{bereich}' wieder geöffnet."
