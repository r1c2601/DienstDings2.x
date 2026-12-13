# Stempeldings (`v2.1.0`)

Schlanke, kostenfreie Zeiterfassung, Disposition, Fuhrpark- und Ausgabeverwaltung ohne Abo-Zwang und ohne Telemetrie – lokal portabel mit SQLite oder vorbereitet für den eigenen Docker-/PostgreSQL-Stack.

## Enthaltene Module (`v1.5.0` + `v2.1.0`)
- **Portable Pfade & `.env`:** Alle persistenten Ordner (`data/`, `backups/`, `logs/`, `templates/`, `exports/`) sowie `path_config.json`, `table_headers.json` und `.env` werden relativ zum EXE-/App-Verzeichnis aufgelöst.
- **Einmalige DB-Prüf- & Migrationsroutine:** Prüft beim Start `schema_version` und fehlende Tabellen; bietet bei Bedarf ein Vor-Migrations-Backup (`stempeldings_pre-v2-migration_YYYY-MM-DD_HHMMSS.sqlite`) an und migriert danach.
- **Zeiterfassung (`v1.5.0`):** Tageserfassung, Monatsübersicht, QR-Scan mit 30s-Sperre, akustischem Feedback, `#7F1D1D`-Hervorhebung (`in Klärung`), konfigurierbare Autopause (`>6h` / `>9h`), rollierende Backups, PDF-/QR-Exporte und CSV-Export-Composer.
- **Ausgabe / Rücknahme (`v2.0`):** Zwei dynamisch benennbare Umschalt-Buttons (`Hauptobjekt` / `zugehörige Seriennummer`), flexible `asset_codes` (1D-Bestandsbarcode & spätere QR-Umstellung), Sofort-Scan ungebrochener Einmal-Plomben vs. Rückgabe mit optionalem Einzelscan (`require_item_scan_on_return`), Umbuchung auf andere Tour (`asset_handover_transfers`) sowie Verlust-/Mängelanzeigen mit uploadbaren Vorlagen und PDF-Export.
- **Disposition & Touren (`v2.0`):** Betriebswoche `Mo 06:00` bis `Mo 05:59`, `Mo–So` mit `F`/`S`/`N` plus optionalem Zeitfenster, Atteste & Qualifikationen, Besetzungsmatrix, Touren-Nachlaufzeit (`post_tour_buffer_min`) und 4-stufige Ampel (`Grün <= +10`, `Gelb <= +30`, `Hellrot <= +45`, `Tiefrot > +45`).
- **Fuhrpark & Kostenstellen (`v2.0`):** Fahrzeugstamm mit Gewichtsklassen, `Diesel`/`Benzin`/`Gas`/`Elektro (kWh)` plus eigener `AdBlue`-Positionszeile, KM-Historie mit Storno/Neuberechnung, Kostenstellen (intern/extern) und konfigurierbarer Fuhrpark-CSV-Export.
