import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from config import (
    DEFAULT_SHIFT_DAY_CONFIG,
    DEFAULT_TOUR_DEVIATION_RULES,
    FUEL_TYPES_CONFIG,
    TARGET_DB_SCHEMA_VERSION,
    get_default_backup_dir,
)

V2_REQUIRED_TABLES = [
    "employee_availability",
    "qualification_groups",
    "qualifications",
    "employee_qualifications",
    "branch_crew_matrix",
    "tour_templates",
    "tour_runs",
    "tour_handovers",
    "assets",
    "asset_subitems",
    "asset_codes",
    "asset_handovers",
    "asset_handover_transfers",
    "incident_reports",
    "vehicles",
    "vehicle_odometer_logs",
    "vehicle_expenses",
    "vehicle_expense_items",
    "tour_phones",
    "cost_centers",
    "vehicle_loans",
    "driver_feed_tokens",
]


def classify_tour_delay_minutes(
    delay_min: Optional[int],
    rules: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if delay_min is None:
        return {"code": "pending", "label": "Offen / Vorläufig", "hex": "#E2E8F0", "fg": "#0F172A"}
    cfg = dict(DEFAULT_TOUR_DEVIATION_RULES)
    if rules:
        cfg.update(rules)
    g_max = int(cfg.get("green_max_min", 10))
    y_max = int(cfg.get("yellow_max_min", 30))
    lr_max = int(cfg.get("light_red_max_min", 45))

    if delay_min <= g_max:
        return {"code": "green", "label": "Grün", "hex": "#DCFCE7", "fg": "#14532D"}
    if delay_min <= y_max:
        return {"code": "yellow", "label": "Gelb", "hex": "#FEF08A", "fg": "#713F12"}
    if delay_min <= lr_max:
        return {"code": "light_red", "label": "Hellrot", "hex": "#FECACA", "fg": "#7F1D1D"}
    return {"code": "deep_red", "label": "Tiefrot", "hex": "#7F1D1D", "fg": "#FFFFFF"}


def compute_effective_tour_end_hhmm(clock_out_hhmm: str, post_tour_buffer_min: int) -> Optional[str]:
    raw = (clock_out_hhmm or "").strip()
    if ":" not in raw:
        return None
    parts = raw.split(":")
    if len(parts) != 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
        if not (0 <= h <= 23 and 0 <= m <= 59):
            return None
    except ValueError:
        return None
    total = (h * 60 + m - max(0, int(post_tour_buffer_min or 0))) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


class StempeldingsV2Kernel:
    def __init__(self, db_path: str):
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def inspect_migration_status(self) -> Dict[str, Any]:
        if not os.path.exists(self.db_path):
            return {
                "needs_migration": False,
                "is_fresh_db": True,
                "current_version": TARGET_DB_SCHEMA_VERSION,
                "target_version": TARGET_DB_SCHEMA_VERSION,
                "missing_tables": [],
                "summary": "Neue Datenbank wird mit v2.0-Schema initialisiert.",
            }

        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'schema_version'").fetchone()
            cur_ver = 1
            if row and row["value"]:
                try:
                    cur_ver = int(str(row["value"]).strip())
                except ValueError:
                    cur_ver = 1

            existing_tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            missing_tables = [t for t in V2_REQUIRED_TABLES if t not in existing_tables]

        needs = (cur_ver < TARGET_DB_SCHEMA_VERSION) or bool(missing_tables)
        parts = []
        if cur_ver < TARGET_DB_SCHEMA_VERSION:
            parts.append(f"Schema-Version v{cur_ver} -> v{TARGET_DB_SCHEMA_VERSION}")
        if missing_tables:
            parts.append(f"{len(missing_tables)} neue v2.0-Tabellen anlegen")
        return {
            "needs_migration": needs,
            "is_fresh_db": False,
            "current_version": cur_ver,
            "target_version": TARGET_DB_SCHEMA_VERSION,
            "missing_tables": missing_tables,
            "summary": ", ".join(parts) if parts else "Datenbank ist auf aktuellem Stand.",
        }

    def create_pre_migration_backup(self, backup_dir: Optional[str] = None) -> Tuple[bool, str]:
        if not os.path.exists(self.db_path):
            return True, "Keine bestehende Datenbankdatei vorhanden."
        target_dir = backup_dir or get_default_backup_dir()
        os.makedirs(target_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        out_path = os.path.join(target_dir, f"stempeldings_pre-v2-migration_{ts}.sqlite")
        try:
            with self._connect() as src:
                dst = sqlite3.connect(out_path)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            return True, out_path
        except Exception as exc:
            return False, f"Vor-Migrations-Backup fehlgeschlagen: {exc}"

    def apply_v2_schema_and_backfill(self, actor_username: str = "system") -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS employee_availability (
                        employee_id INTEGER PRIMARY KEY,
                        mo_f INTEGER NOT NULL DEFAULT 1, mo_s INTEGER NOT NULL DEFAULT 1, mo_n INTEGER NOT NULL DEFAULT 1,
                        di_f INTEGER NOT NULL DEFAULT 1, di_s INTEGER NOT NULL DEFAULT 1, di_n INTEGER NOT NULL DEFAULT 1,
                        mi_f INTEGER NOT NULL DEFAULT 1, mi_s INTEGER NOT NULL DEFAULT 1, mi_n INTEGER NOT NULL DEFAULT 1,
                        do_f INTEGER NOT NULL DEFAULT 1, do_s INTEGER NOT NULL DEFAULT 1, do_n INTEGER NOT NULL DEFAULT 1,
                        fr_f INTEGER NOT NULL DEFAULT 1, fr_s INTEGER NOT NULL DEFAULT 1, fr_n INTEGER NOT NULL DEFAULT 1,
                        sa_f INTEGER NOT NULL DEFAULT 1, sa_s INTEGER NOT NULL DEFAULT 1, sa_n INTEGER NOT NULL DEFAULT 1,
                        so_f INTEGER NOT NULL DEFAULT 1, so_s INTEGER NOT NULL DEFAULT 1, so_n INTEGER NOT NULL DEFAULT 1,
                        earliest_start TEXT NOT NULL DEFAULT '',
                        latest_end TEXT NOT NULL DEFAULT '',
                        medical_notes TEXT NOT NULL DEFAULT '',
                        assigned_serial TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL,
                        FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS qualification_groups (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL UNIQUE,
                        sort_order INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS qualifications (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        group_id INTEGER,
                        name TEXT NOT NULL,
                        code TEXT NOT NULL DEFAULT '',
                        has_expiry INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (group_id) REFERENCES qualification_groups(id) ON DELETE SET NULL
                    );

                    CREATE TABLE IF NOT EXISTS employee_qualifications (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        employee_id INTEGER NOT NULL,
                        qualification_id INTEGER NOT NULL,
                        expires_on TEXT NOT NULL DEFAULT '',
                        note TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        UNIQUE(employee_id, qualification_id),
                        FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE,
                        FOREIGN KEY (qualification_id) REFERENCES qualifications(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS branch_crew_matrix (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        branch_id INTEGER,
                        emp_a_id INTEGER NOT NULL,
                        emp_b_id INTEGER NOT NULL,
                        state TEXT NOT NULL CHECK(state IN ('ok', 'qual', 'conflict')),
                        reason TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL,
                        UNIQUE(branch_id, emp_a_id, emp_b_id)
                    );

                    CREATE TABLE IF NOT EXISTS tour_templates (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        code TEXT NOT NULL,
                        name TEXT NOT NULL,
                        branch_id INTEGER,
                        shift_band TEXT NOT NULL DEFAULT 'F',
                        planned_start TEXT NOT NULL DEFAULT '06:00',
                        planned_end TEXT NOT NULL DEFAULT '14:00',
                        post_tour_buffer_min INTEGER NOT NULL DEFAULT 0,
                        required_crew INTEGER NOT NULL DEFAULT 2,
                        weight_class TEXT NOT NULL DEFAULT '',
                        min_zgg_kg INTEGER NOT NULL DEFAULT 0,
                        required_license TEXT NOT NULL DEFAULT '',
                        min_seats INTEGER NOT NULL DEFAULT 2,
                        default_vehicle_id INTEGER,
                        default_phone_id INTEGER,
                        is_active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS tour_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        tour_template_id INTEGER,
                        run_date TEXT NOT NULL,
                        shift_band TEXT NOT NULL DEFAULT 'F',
                        planned_start TEXT NOT NULL DEFAULT '',
                        planned_end TEXT NOT NULL DEFAULT '',
                        post_tour_buffer_min INTEGER NOT NULL DEFAULT 0,
                        actual_clock_out TEXT NOT NULL DEFAULT '',
                        delay_min INTEGER,
                        delay_tier TEXT NOT NULL DEFAULT 'pending',
                        vehicle_id INTEGER,
                        phone_id INTEGER,
                        status TEXT NOT NULL DEFAULT 'planned',
                        notes TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS tour_handovers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        tour_run_id INTEGER NOT NULL,
                        partner_tour_run_id INTEGER,
                        meeting_location TEXT NOT NULL DEFAULT '',
                        window_start TEXT NOT NULL DEFAULT '',
                        window_end TEXT NOT NULL DEFAULT '',
                        contact_phone TEXT NOT NULL DEFAULT '',
                        note TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (tour_run_id) REFERENCES tour_runs(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS assets (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        branch_id INTEGER,
                        kind TEXT NOT NULL DEFAULT 'main',
                        name TEXT NOT NULL,
                        category TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'ready',
                        current_seal_code TEXT NOT NULL DEFAULT '',
                        serial_number TEXT NOT NULL DEFAULT '',
                        notes TEXT NOT NULL DEFAULT '',
                        is_active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS asset_subitems (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        parent_asset_id INTEGER NOT NULL,
                        child_asset_id INTEGER NOT NULL,
                        qty_required INTEGER NOT NULL DEFAULT 1,
                        valid_from TEXT NOT NULL,
                        valid_to TEXT,
                        FOREIGN KEY (parent_asset_id) REFERENCES assets(id) ON DELETE CASCADE,
                        FOREIGN KEY (child_asset_id) REFERENCES assets(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS asset_codes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        asset_id INTEGER NOT NULL,
                        code_value TEXT NOT NULL,
                        code_type TEXT NOT NULL DEFAULT 'barcode_1d',
                        is_primary INTEGER NOT NULL DEFAULT 1,
                        valid_from TEXT NOT NULL,
                        valid_to TEXT,
                        FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS asset_handovers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        asset_id INTEGER NOT NULL,
                        employee_id INTEGER NOT NULL,
                        assign_to_tour INTEGER NOT NULL DEFAULT 0,
                        tour_run_id INTEGER,
                        seal_out TEXT NOT NULL DEFAULT '',
                        seal_in TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'issued',
                        note TEXT NOT NULL DEFAULT '',
                        issued_at TEXT NOT NULL,
                        returned_at TEXT,
                        created_by TEXT NOT NULL DEFAULT '',
                        FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE,
                        FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS asset_handover_transfers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        handover_id INTEGER NOT NULL,
                        from_tour_run_id INTEGER,
                        to_tour_run_id INTEGER,
                        from_employee_id INTEGER,
                        to_employee_id INTEGER,
                        transferred_at TEXT NOT NULL,
                        note TEXT NOT NULL DEFAULT '',
                        actor_username TEXT NOT NULL DEFAULT '',
                        FOREIGN KEY (handover_id) REFERENCES asset_handovers(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS incident_reports (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        handover_id INTEGER,
                        asset_id INTEGER,
                        employee_id INTEGER,
                        report_type TEXT NOT NULL,
                        serial_label TEXT NOT NULL DEFAULT '',
                        serial_value TEXT NOT NULL DEFAULT '',
                        description TEXT NOT NULL DEFAULT '',
                        template_id INTEGER,
                        pdf_path TEXT NOT NULL DEFAULT '',
                        sha256_hash TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        created_by TEXT NOT NULL DEFAULT '',
                        signed_scan_uploaded_at TEXT
                    );

                    CREATE TABLE IF NOT EXISTS vehicles (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        license_plate TEXT NOT NULL UNIQUE,
                        weight_class TEXT NOT NULL DEFAULT '',
                        zgg_kg INTEGER NOT NULL DEFAULT 3500,
                        seats INTEGER NOT NULL DEFAULT 3,
                        required_license TEXT NOT NULL DEFAULT 'B',
                        default_fuel_type TEXT NOT NULL DEFAULT 'diesel',
                        status TEXT NOT NULL DEFAULT 'einsatzbereit',
                        home_branch_id INTEGER,
                        default_cost_center_id INTEGER,
                        odometer_km INTEGER NOT NULL DEFAULT 0,
                        odometer_updated_at TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS vehicle_odometer_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        vehicle_id INTEGER NOT NULL,
                        recorded_at TEXT NOT NULL,
                        odometer_km INTEGER NOT NULL,
                        source TEXT NOT NULL DEFAULT 'manuell',
                        tour_run_id INTEGER,
                        employee_id INTEGER,
                        is_voided INTEGER NOT NULL DEFAULT 0,
                        void_reason TEXT NOT NULL DEFAULT '',
                        created_by TEXT NOT NULL DEFAULT '',
                        FOREIGN KEY (vehicle_id) REFERENCES vehicles(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS cost_centers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        branch_id INTEGER,
                        code TEXT NOT NULL,
                        label TEXT NOT NULL,
                        owner_type TEXT NOT NULL DEFAULT 'internal',
                        valid_from TEXT NOT NULL DEFAULT '',
                        valid_to TEXT NOT NULL DEFAULT '',
                        is_active INTEGER NOT NULL DEFAULT 1
                    );

                    CREATE TABLE IF NOT EXISTS vehicle_loans (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        vehicle_id INTEGER NOT NULL,
                        lender_tenant_label TEXT NOT NULL DEFAULT '',
                        lender_branch_id INTEGER,
                        borrower_branch_id INTEGER,
                        billing_cost_center_code TEXT NOT NULL DEFAULT '',
                        valid_from TEXT NOT NULL,
                        valid_to TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (vehicle_id) REFERENCES vehicles(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS vehicle_expenses (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        vehicle_id INTEGER NOT NULL,
                        occurred_at TEXT NOT NULL,
                        odometer_km INTEGER,
                        receipt_no TEXT NOT NULL DEFAULT '',
                        branch_id INTEGER,
                        paying_branch_id INTEGER,
                        cost_center_code TEXT NOT NULL DEFAULT '',
                        cost_center_label TEXT NOT NULL DEFAULT '',
                        is_external_cost_center INTEGER NOT NULL DEFAULT 0,
                        is_voided INTEGER NOT NULL DEFAULT 0,
                        void_reason TEXT NOT NULL DEFAULT '',
                        notes TEXT NOT NULL DEFAULT '',
                        created_by TEXT NOT NULL DEFAULT '',
                        FOREIGN KEY (vehicle_id) REFERENCES vehicles(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS vehicle_expense_items (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        expense_id INTEGER NOT NULL,
                        category TEXT NOT NULL DEFAULT 'kraftstoff',
                        fuel_type TEXT NOT NULL DEFAULT '',
                        quantity REAL NOT NULL DEFAULT 0.0,
                        quantity_unit TEXT NOT NULL DEFAULT 'L',
                        unit_price REAL NOT NULL DEFAULT 0.0,
                        total_price REAL NOT NULL DEFAULT 0.0,
                        FOREIGN KEY (expense_id) REFERENCES vehicle_expenses(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS tour_phones (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        label TEXT NOT NULL,
                        phone_number TEXT NOT NULL,
                        short_dial TEXT NOT NULL DEFAULT '',
                        asset_ref TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'einsatzbereit',
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS driver_feed_tokens (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        employee_id INTEGER NOT NULL UNIQUE,
                        token_hash TEXT NOT NULL,
                        is_active INTEGER NOT NULL DEFAULT 1,
                        rotated_at TEXT NOT NULL,
                        FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
                    );
                    """
                )

                for er in conn.execute("SELECT id FROM employees").fetchall():
                    conn.execute(
                        "INSERT OR IGNORE INTO employee_availability (employee_id, updated_at) VALUES (?, ?)",
                        (er["id"], now),
                    )

                conn.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value) VALUES ('shift_day_config', ?)",
                    (json.dumps(DEFAULT_SHIFT_DAY_CONFIG, ensure_ascii=False),),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value) VALUES ('tour_deviation_rules', ?)",
                    (json.dumps(DEFAULT_TOUR_DEVIATION_RULES, ensure_ascii=False),),
                )
                conn.execute(
                    "INSERT INTO app_settings (key, value) VALUES ('schema_version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (str(TARGET_DB_SCHEMA_VERSION),),
                )
                conn.execute(
                    """
                    INSERT INTO audit_log (
                        timestamp, username, action, entity_type, entity_id,
                        target_label, diff_summary, before_json, after_json
                    )
                    VALUES (?, ?, 'DB_MIGRATION', 'database', NULL, 'SQLite Schema', ?, '', '')
                    """,
                    (now, actor_username, f"Schema auf v{TARGET_DB_SCHEMA_VERSION} aktualisiert"),
                )

            return True, f"Datenbank erfolgreich auf Schema v{TARGET_DB_SCHEMA_VERSION} migriert."
        except Exception as exc:
            return False, f"Migration fehlgeschlagen: {exc}"

    def void_odometer_entry_and_recalc(self, actor_username: str, log_id: int, reason: str = "Korrektur") -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM vehicle_odometer_logs WHERE id = ?", (log_id,)).fetchone()
            if not row:
                return False, "KM-Eintrag nicht gefunden."
            veh_id = row["vehicle_id"]
            conn.execute(
                "UPDATE vehicle_odometer_logs SET is_voided = 1, void_reason = ? WHERE id = ?",
                ((reason or "Korrektur").strip(), log_id),
            )
            latest = conn.execute(
                "SELECT odometer_km, recorded_at FROM vehicle_odometer_logs WHERE vehicle_id = ? AND is_voided = 0 ORDER BY recorded_at DESC, id DESC LIMIT 1",
                (veh_id,),
            ).fetchone()
            new_km = int(latest["odometer_km"]) if latest else 0
            new_ts = str(latest["recorded_at"]) if latest else now
            conn.execute(
                "UPDATE vehicles SET odometer_km = ?, odometer_updated_at = ? WHERE id = ?",
                (new_km, new_ts, veh_id),
            )
            veh = conn.execute("SELECT license_plate FROM vehicles WHERE id = ?", (veh_id,)).fetchone()
            plate = veh["license_plate"] if veh else str(veh_id)
            conn.execute(
                """
                INSERT INTO audit_log (
                    timestamp, username, action, entity_type, entity_id,
                    target_label, diff_summary, before_json, after_json
                )
                VALUES (?, ?, 'FLEET_ODO_VOID', 'vehicle_odometer_log', ?, ?, ?, '', '')
                """,
                (now, actor_username, log_id, f"Fahrzeug {plate} (Log #{log_id})", f"Storniert ({reason}); neuer KM-Stand: {new_km}"),
            )
        return True, f"KM-Eintrag #{log_id} storniert. Neuer Stand für {plate}: {new_km} km."

    def void_expense_and_recalc(self, actor_username: str, expense_id: int, reason: str = "Storno/Korrektur") -> Tuple[bool, str]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            exp = conn.execute("SELECT * FROM vehicle_expenses WHERE id = ?", (expense_id,)).fetchone()
            if not exp:
                return False, "Beleg nicht gefunden."
            conn.execute(
                "UPDATE vehicle_expenses SET is_voided = 1, void_reason = ? WHERE id = ?",
                ((reason or "Storno/Korrektur").strip(), expense_id),
            )
            conn.execute(
                "UPDATE vehicle_odometer_logs SET is_voided = 1, void_reason = ? WHERE vehicle_id = ? AND source = 'tankung' AND recorded_at = ? AND is_voided = 0",
                (f"Beleg #{expense_id} storniert", exp["vehicle_id"], exp["occurred_at"]),
            )
            latest = conn.execute(
                "SELECT odometer_km, recorded_at FROM vehicle_odometer_logs WHERE vehicle_id = ? AND is_voided = 0 ORDER BY recorded_at DESC, id DESC LIMIT 1",
                (exp["vehicle_id"],),
            ).fetchone()
            if latest:
                conn.execute(
                    "UPDATE vehicles SET odometer_km = ?, odometer_updated_at = ? WHERE id = ?",
                    (int(latest["odometer_km"]), str(latest["recorded_at"]), exp["vehicle_id"]),
                )
            conn.execute(
                """
                INSERT INTO audit_log (
                    timestamp, username, action, entity_type, entity_id,
                    target_label, diff_summary, before_json, after_json
                )
                VALUES (?, ?, 'FLEET_EXPENSE_VOID', 'vehicle_expense', ?, ?, ?, '', '')
                """,
                (now, actor_username, expense_id, f"Beleg #{expense_id}", f"Beleg storniert: {reason}"),
            )
        return True, f"Beleg #{expense_id} wurde storniert und protokolliert."

    def rotate_driver_feed_token(self, actor_username: str, employee_id: int) -> Tuple[bool, str, str]:
        raw_token = secrets.token_urlsafe(24)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            emp = conn.execute("SELECT pos_nr, nachname, vorname FROM employees WHERE id = ?", (employee_id,)).fetchone()
            if not emp:
                return False, "Mitarbeiter nicht gefunden.", ""
            conn.execute(
                """
                INSERT INTO driver_feed_tokens (employee_id, token_hash, is_active, rotated_at)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(employee_id) DO UPDATE SET
                    token_hash = excluded.token_hash, is_active = 1, rotated_at = excluded.rotated_at
                """,
                (employee_id, token_hash, now),
            )
            label = f"{emp['pos_nr']} - {emp['nachname']}, {emp['vorname']}"
            conn.execute(
                """
                INSERT INTO audit_log (
                    timestamp, username, action, entity_type, entity_id,
                    target_label, diff_summary, before_json, after_json
                )
                VALUES (?, ?, 'FEED_TOKEN_ROTATE', 'driver_feed_token', ?, ?, 'Feed-Token rotiert (Token nicht im Klartext protokolliert)', '', '')
                """,
                (now, actor_username, employee_id, label),
            )
        return True, f"Neues Token für {label} erzeugt.", raw_token

    def get_fuel_type_spec(self, fuel_type: str) -> Dict[str, Any]:
        return FUEL_TYPES_CONFIG.get(
            (fuel_type or "diesel").strip().lower(),
            {"label": "Diesel", "default_unit": "L", "units": ["L"], "is_fuel": True},
        )
