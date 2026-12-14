import json
import os
import sys
from typing import Any, Dict, Tuple

DEFAULT_APP_TITLE = "Zeiterfassung"
APP_VERSION = "v2.3.0"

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
    "monthly_keep": 6,  # 6 bis 12 Monate einstellbar
}

DEFAULT_AUTOPAUSE_RULES: Dict[str, Any] = {
    "enabled": True,
    "over_6h_trigger_min": 360,
    "over_6h_pause_min": 30,
    "over_9h_trigger_min": 540,
    "over_9h_pause_min": 45,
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
        "delimiter": ";",
        "include_header": True,
        "columns": [
            "pos_nr",
            "nachname",
            "vorname",
            "work_date",
            "bereich",
            "kommen",
            "gehen",
            "pause_min",
            "net_hours_dec",
            "note",
        ],
    },
    "Disponic": {
        "delimiter": ";",
        "include_header": True,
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
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_path_config_file() -> str:
    return os.path.join(get_exe_dir(), "path_config.json")


def get_header_config_file() -> str:
    return os.path.join(get_exe_dir(), "table_headers.json")


def get_default_data_dir() -> str:
    return os.path.join(get_exe_dir(), "data")


def get_default_backup_dir() -> str:
    return os.path.join(get_exe_dir(), "backups")


def load_path_config() -> Dict[str, Any]:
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
                    cfg["data_dir"] = str(loaded["data_dir"]).strip()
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


AUTH_SESSION_TIMEOUT_SECONDS = 600  # 10 Minuten
QR_DUPLICATE_LOCK_SECONDS = 30     # 30-Sekunden-Doppelbuchungssperre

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
    "dept_lead": "Abteilungsleiter",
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
    "LOC_CREATE": "Standort angelegt",
    "LOC_RENAME": "Standort umbenannt",
    "LOC_DELETE": "Standort gelöscht",
    "SETTING_UPDATE": "Einstellung geändert",
    "FLAGS_CLEARED": "Markierungen freigegeben",
    "DB_BACKUP": "Datenbank-Backup",
    "DB_PATH_CHANGE": "Datenbankpfad geändert",
    "PG_MIGRATION": "PostgreSQL-Migration",
    "MONTH_CLOSE": "Monatsabschluss geändert",
    "HELPER_CONFIRM": "Aushilfe bestätigt",
}

DEFAULT_DB_BACKEND_CONFIG: Dict[str, Any] = {
    "backend": "sqlite",  # "sqlite" oder "postgres"
    "host": "localhost",
    "port": 5432,
    "dbname": "zeiterfassung",
    "user": "postgres",
    "password": "",
    "sslmode": "prefer",
}


def load_db_backend_config() -> Dict[str, Any]:
    cfg = load_path_config()
    out = dict(DEFAULT_DB_BACKEND_CONFIG)
    pg = cfg.get("postgres")
    if isinstance(pg, dict):
        out.update(pg)
    if cfg.get("backend") in ("sqlite", "postgres"):
        out["backend"] = cfg["backend"]
    return out


def save_db_backend_config(backend_cfg: Dict[str, Any]) -> str:
    cfg_path = get_path_config_file()
    current: Dict[str, Any] = {
        "data_dir": get_default_data_dir(),
        "db_filename": "zeiterfassung.db",
    }
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                current.update(loaded)
        except Exception:
            pass
    merged = dict(DEFAULT_DB_BACKEND_CONFIG)
    merged.update(backend_cfg or {})
    current["backend"] = merged.get("backend", "sqlite")
    current["postgres"] = merged
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(current, f, ensure_ascii=False, indent=2)
    return cfg_path
