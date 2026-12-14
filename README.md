# Zeiterfassung & Einsatzplanung (`v2.3.0`)

Schlanke, lizenzkostenfreie Desktop-Anwendung auf Basis von Python, PySide6 und SQLite (inkl. Migrations- und Verbindungsmaske für PostgreSQL).

## Neuerungen in `v2.3.0`

- **Kein Vorplan-Automatismus:** Bewusst manuelle, ruhige Einsatz- und Zeitplanung ohne fehleranfällige Vorplan-Generierung.
- **3-Rollen-Modell (`operator`, `dept_lead`, `admin`):**
  - **Bediener (`operator`):** Tageserfassung und QR-Scan.
  - **Abteilungsleiter (`dept_lead`):** Zugeordnete Bereiche (`assigned_departments`), Abruf/Bestätigung von Aushilfen und Zusatzbuchungen.
  - **Administrator (`admin`):** Systemweite Verwaltung, abteilungsübergreifende Verschiebungen, Stammdaten, Benutzer und Monatsabschlüsse.
- **Monatsabschluss-Tabelle (`month_closures`):** Abschluss-Status pro Jahr, Monat und Bereich inkl. Audit-Log-Eintrag.
- **Schlanker Bearbeitungsdialog:** Kommen, Gehen, einfache unbezahlte Pause (zzgl. konfigurierbarer Autopause > 6 Std. / > 9 Std.), Notiz und Klärungsstatus – ohne überladene Zusatz- oder Mehrfach-Pausenblöcke.
- **Windows-Build-Workflow:** `.github/workflows/build.yml` baut gezielt `Zeiterfassung_v2.3.0_Windows` (`windows-latest`); Linux ist vorerst ausgeklammert.
