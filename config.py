import json
import os
import sys
from typing import Any, Dict, Optional, Tuple

DEFAULT_APP_TITLE = "Zeiterfassung"
APP_VERSION = "v2.2.4"
TARGET_DB_SCHEMA_VERSION = 2

GERMAN_STATES = [
    "Bundeseinheitlich (Bund)",
    "Baden-Württemberg",
    "Bayern",
    "Berlin",
    "Brandenburg",
    "Bremen",
    "Hamburg",
    "Hessen",
    "Mecklenburg-Vorpommern",
    "Niedersachsen",
    "Nordrhein-Westfalen",
    "Rheinland-Pfalz",
    "Saarland",
    "Sachsen",
    "Sachsen-Anhalt",
    "Schleswig-Holstein",
    "Thüringen",
]

DEFAULT_BACKUP_POLICY: Dict[str, Any] = {
    "daily_keep": 14,
    "weekly_keep": 8,
    "monthly_keep": 6,
}

DEFAULT_AUTOPAUSE_RULES: Dict[str, Any] = {
    "enabled": True,
    "over_6h_trigger_min": 360,
    "over_6h_pause_min": 30,
    "over_9h_trigger_min": 540,
    "over_9h_pause_min": 45,
}

DEFAULT_SHIFT_DAY_CONFIG: Dict[str, Any] = {
    "day_start_hhmm": "06:00",
    "default_serial_field_label": "zugehörige Seriennummer",
    "default_main_asset_label": "Hauptobjekt",
    "require_item_scan_on_return": False,
    "allow_legacy_code_grace_period": True,
    "seal_scan_prefixes": ["PL:", "]C1", "]Q1"],
}

DEFAULT_TOUR_DEVIATION_RULES: Dict[str, Any] = {
    "green_max_min": 10,
    "yellow_max_min": 30,
    "light_red_max_min": 45,
}

FUEL_TYPES_CONFIG: Dict[str, Dict[str, Any]] = {
    "diesel": {"label": "Diesel", "default_unit": "L", "units": ["L"], "is_fuel": True},
    "benzin": {"label": "Benzin", "default_unit": "L", "units": ["L"], "is_fuel": True},
    "gas": {"label": "Gas (CNG/LPG)", "default_unit": "kg", "units": ["kg", "L"], "is_fuel": True},
    "elektro": {"label": "Elektro", "default_unit": "kWh", "units": ["kWh"], "is_fuel": True},
    "adblue": {"label": "AdBlue", "default_unit": "L", "units": ["L"], "is_fuel": False},
}

AVAILABLE_EXPORT_COLUMNS = [
    ("pos_nr", "Personalnummer"),
    ("nachname", "Nachname"),
    ("vorname", "Vorname"),
    ("work_date", "Datum"),
    ("bereich", "Bereich"),
    ("entry_type", "Typ"),
    ("kommen", "Kommen"),
    ("gehen", "Gehen"),
    ("pause_min", "Pause (Min)"),
    ("absence_type", "Abwesenheit"),
    ("net_hhmm", "Netto (HH:MM)"),
    ("net_hours_dec", "Netto (Dezimal)"),
    ("note", "Notiz"),
    ("fixed_empty", "Fester Wert / Leer"),
]

DEFAULT_EXPORT_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "Standard (Semikolon)": {
        "mode": "entries",
        "delimiter": ";",
        "include_header": True,
        "date_format": "DD.MM.YYYY",
        "time_format": "HH:MM",
        "fixed_value": "",
        "columns": [
            "pos_nr",
            "nachname",
            "vorname",
            "work_date",
            "bereich",
            "kommen",
            "gehen",
            "pause_min",
            "net_hhmm",
            "note",
        ],
    },
    "Disponic": {
        "mode": "entries",
        "delimiter": ";",
        "include_header": True,
        "date_format": "DD.MM.YYYY",
        "time_format": "HH:MM",
        "fixed_value": "",
        "columns": [
            "pos_nr",
            "work_date",
            "kommen",
            "gehen",
            "pause_min",
            "bereich",
            "absence_type",
            "note",
        ],
    },
}


def get_exe_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resolve_portable_path(*parts: str) -> str:
    base = get_exe_dir()
    if not parts:
        return base
    first = parts[0]
    if os.path.isabs(first):
        return os.path.join(*parts)
    return os.path.join(base, *parts)


def load_dotenv_portable(env_path: Optional[str] = None) -> Dict[str, str]:
    target = env_path or resolve_portable_path(".env")
    loaded: Dict[str, str] = {}
    if not os.path.exists(target):
        return loaded
    try:
        with open(target, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key:
                    loaded[key] = val
                    if key not in os.environ:
                        os.environ[key] = val
    except Exception:
        pass
    return loaded


def get_path_config_file() -> str:
    return resolve_portable_path("path_config.json")


def get_header_config_file() -> str:
    return resolve_portable_path("table_headers.json")


def get_default_data_dir() -> str:
    return resolve_portable_path("data")


def get_default_backup_dir() -> str:
    return resolve_portable_path("backups")


def get_default_logs_dir() -> str:
    return resolve_portable_path("logs")


def get_default_templates_dir() -> str:
    return resolve_portable_path("templates")


def get_default_exports_dir() -> str:
    return resolve_portable_path("exports")


def load_path_config() -> Dict[str, Any]:
    load_dotenv_portable()
    cfg_path = get_path_config_file()
    cfg = {
        "data_dir": get_default_data_dir(),
        "db_filename": "zeiterfassung.db",
    }
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                if loaded.get("data_dir"):
                    raw_dir = str(loaded["data_dir"]).strip()
                    cfg["data_dir"] = raw_dir if os.path.isabs(raw_dir) else resolve_portable_path(raw_dir)
                if loaded.get("db_filename"):
                    cfg["db_filename"] = str(loaded["db_filename"]).strip()
        except Exception:
            pass
    return cfg


def save_path_config(data_dir: str, db_filename: str = "zeiterfassung.db") -> str:
    cfg_path = get_path_config_file()
    payload = {
        "data_dir": data_dir.strip(),
        "db_filename": (db_filename or "zeiterfassung.db").strip(),
    }
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return cfg_path


def load_header_config() -> Dict[str, Any]:
    hp = get_header_config_file()
    if os.path.exists(hp):
        try:
            with open(hp, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_header_config(data: Dict[str, Any]) -> None:
    hp = get_header_config_file()
    try:
        with open(hp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def reset_header_config() -> None:
    hp = get_header_config_file()
    if os.path.exists(hp):
        try:
            os.remove(hp)
        except Exception:
            pass


def resolve_db_path() -> Tuple[str, bool, str]:
    cfg = load_path_config()
    configured_dir = cfg["data_dir"]
    db_name = cfg["db_filename"]
    default_dir = get_default_data_dir()

    try:
        os.makedirs(configured_dir, exist_ok=True)
        probe_file = os.path.join(configured_dir, ".write_test.tmp")
        with open(probe_file, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe_file)
        return os.path.join(configured_dir, db_name), False, ""
    except Exception as exc:
        os.makedirs(default_dir, exist_ok=True)
        fallback_path = os.path.join(default_dir, db_name)
        msg = (
            f"Der konfigurierte Datenordner '{configured_dir}' ist aktuell nicht erreichbar "
            f"({exc}). Es wird vorübergehend die lokale Datenbank verwendet: {fallback_path}"
        )
        return fallback_path, True, msg


def get_db_path() -> str:
    path, _, _ = resolve_db_path()
    return path


AUTH_SESSION_TIMEOUT_SECONDS = 600
QR_DUPLICATE_LOCK_SECONDS = 30

DEFAULT_AREAS = ["Bereich 1", "Bereich 2"]

ABWESENHEITS_TYPEN = ["Urlaub", "Krank", "Kindkrank", "DF", "WF", "Bereitschaft"]
ABWESENHEITS_KUERZEL = {
    "Urlaub": "U",
    "Krank": "K",
    "Kindkrank": "KK",
    "DF": "DF",
    "WF": "WF",
    "Bereitschaft": "B",
}

ROLE_LABELS = {
    "operator": "Bediener",
    "admin": "Administrator",
}

AUDIT_ACTION_LABELS = {
    "ENTRY_UPDATE": "Zeitbuchung geändert",
    "ENTRY_DELETE": "Zeitbuchung gelöscht",
    "EMP_CREATE": "Mitarbeiter angelegt",
    "EMP_UPDATE": "Stammdaten geändert",
    "EMP_DELETE": "Mitarbeiter gelöscht",
    "CSV_IMPORT": "CSV-Import",
    "USER_CREATE": "Benutzer angelegt",
    "USER_PW_RESET": "Passwort zurückgesetzt",
    "USER_DELETE": "Benutzer gelöscht",
    "DEPT_CREATE": "Bereich angelegt",
    "DEPT_RENAME": "Bereich umbenannt",
    "DEPT_DELETE": "Bereich gelöscht",
    "SUBDEPT_CREATE": "Unterabteilung angelegt",
    "SUBDEPT_RENAME": "Unterabteilung umbenannt",
    "SUBDEPT_DELETE": "Unterabteilung gelöscht",
    "SHIFT_PLAN_SAVE": "Dienstplanung gespeichert",
    "LOC_CREATE": "Standort angelegt",
    "LOC_RENAME": "Standort umbenannt",
    "LOC_DELETE": "Standort gelöscht",
    "SETTING_UPDATE": "Einstellung geändert",
    "FLAGS_CLEARED": "Markierungen freigegeben",
    "DB_BACKUP": "Datenbank-Backup",
    "DB_MIGRATION": "DB-Schema-Migration",
    "DB_PATH_CHANGE": "Datenbankpfad geändert",
    "PG_MIGRATION": "PostgreSQL-Migration",
    "ASSET_HANDOVER": "Ausgabe / Rücknahme",
    "ASSET_TRANSFER": "Hauptobjekt-Umbuchung",
    "INCIDENT_REPORT": "Verlust- / Mängelanzeige",
    "FLEET_EXPENSE_VOID": "Fuhrparkbeleg storniert/korrigiert",
    "FLEET_ODO_VOID": "KM-Eintrag storniert/korrigiert",
    "FEED_TOKEN_ROTATE": "Fahrer-Feed-Token rotiert",
    "KEY_CREATE": "Schlüssel angelegt",
    "KEY_UPDATE": "Schlüssel geändert",
    "KEY_DELETE": "Schlüssel gelöscht",
    "TOUR_CREATE": "Tour angelegt",
    "TOUR_UPDATE": "Tour geändert",
    "TOUR_DELETE": "Tour gelöscht",
    "VEHICLE_CREATE": "Fahrzeug angelegt",
    "VEHICLE_UPDATE": "Fahrzeug geändert",
    "VEHICLE_DELETE": "Fahrzeug gelöscht",
    "FLEET_EXPENSE_ADD": "Tank-/Kostenbeleg erfasst",
    "EMP_BULK_UPDATE": "Personal-Massenänderung",
    "SHIFT_TPL_SAVE": "Schichtvorlage gespeichert",
    "SHIFT_TPL_DELETE": "Schichtvorlage gelöscht",
    "LEAVE_SAVE": "Urlaub/Abwesenheit gespeichert",
    "LEAVE_DELETE": "Urlaub/Abwesenheit gelöscht",
    "BLOCK_PERIOD_SAVE": "Urlaubssperrzeit gespeichert",
    "KEY_HANDOVER": "Schlüsselbewegung verbucht",
    "LEAVE_CARRYOVER": "Resturlaub-Übertrag geändert",
}

DEFAULT_ITEM_MODULE_LABEL = "Schlüsselverwaltung"

WEEKDAY_DEFS = [
    ("mo", "Montag"),
    ("di", "Dienstag"),
    ("mi", "Mittwoch"),
    ("do", "Donnerstag"),
    ("fr", "Freitag"),
    ("sa", "Samstag"),
    ("so", "Sonntag"),
]

DEFAULT_WEEKDAY_WINDOWS: Dict[str, Dict[str, Any]] = {
    key: {"enabled": True, "from": "00:00", "to": "24:00"}
    for key, _ in WEEKDAY_DEFS
}

def get_db_backend_config_file() -> str:
    return resolve_portable_path("db_backend.json")


def load_db_backend_config() -> Dict[str, Any]:
    cfg_file = get_db_backend_config_file()
    cfg: Dict[str, Any] = {
        "backend": "sqlite",
        "host": "localhost",
        "port": 5432,
        "dbname": "zeiterfassung",
        "user": "postgres",
        "password": "",
        "sslmode": "prefer",
    }
    if os.path.exists(cfg_file):
        try:
            with open(cfg_file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def save_db_backend_config(cfg: Dict[str, Any]) -> str:
    cfg_file = get_db_backend_config_file()
    payload = load_db_backend_config()
    payload.update(cfg or {})
    with open(cfg_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return cfg_file


def get_table_layout_config_file() -> str:
    return resolve_portable_path("table_layout.json")


def load_table_layout_config() -> Dict[str, Any]:
    lp = get_table_layout_config_file()
    if os.path.exists(lp):
        try:
            with open(lp, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_table_layout_config(data: Dict[str, Any]) -> None:
    lp = get_table_layout_config_file()
    try:
        with open(lp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
