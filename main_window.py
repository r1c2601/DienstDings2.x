import calendar
import os
import shutil
from datetime import datetime
from typing import Any, Dict, List

from PySide6.QtCore import QByteArray, QDate, Qt
from PySide6.QtGui import QColor, QFont, QPixmap
from PySide6.QtPrintSupport import QPrinterInfo
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config import (
    APP_VERSION,
    AUDIT_ACTION_LABELS,
    GERMAN_STATES,
    ROLE_LABELS,
    load_header_config,
    load_path_config,
    reset_header_config,
    save_header_config,
    save_path_config,
)
from database import DatabaseRepository, format_minutes_as_hours
from pdf_export import export_employee_pdf, export_monthly_pdf, print_pdf_to_printer
from qr_util import export_qr_strip_pdf
from sound_util import play_scan_sound
from ui_dialogs import (
    AuthSessionManager,
    BulkAbsenceDialog,
    BulkClockOutDialog,
    BulkShiftDialog,
    CsvExportComposerDialog,
    EditEntryDialog,
    EmployeeDialog,
)
from ui_pg_migration import PostgresMigrationDialog

STYLESHEET = """
QMainWindow {
    background-color: #F8FAFC;
}
QWidget {
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
    color: #0F172A;
}
#Sidebar {
    background-color: #F1F5F9;
    border-right: 1px solid #E2E8F0;
}
QPushButton#NavBtn {
    text-align: left;
    padding: 10px 14px;
    border: none;
    border-radius: 4px;
    background: transparent;
    color: #334155;
    font-weight: 500;
}
QPushButton#NavBtn:hover {
    background-color: #E2E8F0;
}
QPushButton#NavBtn[active="true"] {
    background-color: #DBEAFE;
    color: #1D4ED8;
    font-weight: 600;
}
QPushButton#PrimaryBtn {
    background-color: #2563EB;
    color: #FFFFFF;
    border: none;
    border-radius: 4px;
    padding: 8px 14px;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1D4ED8;
}
QPushButton#SecondaryBtn {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    padding: 7px 13px;
    font-weight: 500;
}
QPushButton#SecondaryBtn:hover {
    background-color: #F1F5F9;
}
QPushButton#DangerBtn {
    background-color: #FEE2E2;
    color: #B91C1C;
    border: 1px solid #FECACA;
    border-radius: 4px;
    padding: 7px 13px;
    font-weight: 600;
}
QPushButton#DangerBtn:hover {
    background-color: #FECACA;
}
QPushButton#FilterPill {
    background-color: #FFFFFF;
    color: #334155;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton#FilterPill[active="true"] {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border: 1px solid #2563EB;
    font-weight: 600;
}
QLineEdit, QDateEdit, QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    padding: 6px 10px;
}
QLineEdit:focus, QDateEdit:focus, QComboBox:focus {
    border: 1px solid #2563EB;
}
QTableWidget {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 4px;
    gridline-color: #F1F5F9;
    selection-background-color: #EFF6FF;
    selection-color: #0F172A;
}
QHeaderView::section {
    background-color: #F8FAFC;
    color: #475569;
    font-weight: 600;
    padding: 8px 6px;
    border: none;
    border-bottom: 1px solid #E2E8F0;
}
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.repo = DatabaseRepository()
        self.auth = AuthSessionManager(self.repo)
        self.resize(1440, 900)
        self.setStyleSheet(STYLESHEET)

        # Gestaffeltes tägliches Hintergrund-Backup beim Start
        self.repo.run_tiered_background_backup("system")

        self.current_bereich_filter = "ALLE"
        self.month_bereich_filter = "ALLE"
        self.daily_filter_btns: Dict[str, QPushButton] = {}
        self.month_filter_btns: Dict[str, QPushButton] = {}
        self.header_cfg: Dict[str, Any] = load_header_config()
        self._restoring_headers = False

        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QHBoxLayout(root)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(235)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 18, 14, 14)
        sb_layout.setSpacing(6)

        self.logo_label = QLabel()
        self.logo_label.setAlignment(Qt.AlignCenter)
        self.logo_label.setVisible(False)
        sb_layout.addWidget(self.logo_label)

        self.brand_label = QLabel()
        self.brand_label.setWordWrap(True)
        self.brand_label.setStyleSheet("font-size: 16px; font-weight: 700; color: #1E3A8A; padding: 4px 6px 14px 6px;")
        sb_layout.addWidget(self.brand_label)

        self.nav_buttons: List[QPushButton] = []
        nav_items = [
            ("Tageserfassung", 0),
            ("Monatsübersicht", 1),
            ("Stammdaten & CSV", 2),
            ("Änderungsprotokoll", 3),
            ("Benutzer", 4),
            ("Einstellungen & Orte", 5),
        ]
        for label, idx in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.clicked.connect(lambda checked=False, i=idx: self._switch_page(i))
            sb_layout.addWidget(btn)
            self.nav_buttons.append(btn)

        sb_layout.addStretch()

        self.session_label = QLabel("Modus: Offener Betrieb")
        self.session_label.setWordWrap(True)
        self.session_label.setStyleSheet("font-size: 11px; color: #475569; padding: 6px;")
        sb_layout.addWidget(self.session_label)

        self.logout_btn = QPushButton("Anmelden / entsperren")
        self.logout_btn.setObjectName("SecondaryBtn")
        self.logout_btn.clicked.connect(self._manual_logout)
        sb_layout.addWidget(self.logout_btn)

        ver_lbl = QLabel(f"{APP_VERSION} • Manuelle Planung")
        ver_lbl.setStyleSheet("font-size: 11px; color: #64748B; padding: 4px 6px;")
        sb_layout.addWidget(ver_lbl)

        main_layout.addWidget(sidebar)

        self.stack = QStackedWidget()
        main_layout.addWidget(self.stack, 1)

        self.stack.addWidget(self._build_daily_page())
        self.stack.addWidget(self._build_monthly_page())
        self.stack.addWidget(self._build_employees_page())
        self.stack.addWidget(self._build_audit_page())
        self.stack.addWidget(self._build_users_page())
        self.stack.addWidget(self._build_settings_page())

        self._setup_persistent_headers()
        self._refresh_branding()
        self._switch_page(0)
        if getattr(self.repo, "startup_warning", ""):
            QMessageBox.warning(self, "Hinweis zum Datenordner", self.repo.startup_warning)

    def _all_tables(self) -> Dict[str, QTableWidget]:
        return {
            "daily_emp_table": self.daily_emp_table,
            "daily_entries_table": self.daily_entries_table,
            "month_table": self.month_table,
            "month_log_table": self.month_log_table,
            "emp_table": self.emp_table,
            "audit_table": self.audit_table,
            "users_table": self.users_table,
            "dept_table": self.dept_table,
            "loc_table": self.loc_table,
        }

    def _setup_persistent_headers(self) -> None:
        for name, tbl in self._all_tables().items():
            hdr = tbl.horizontalHeader()
            hdr.setSectionsMovable(True)
            hdr.setStretchLastSection(False)
            hdr.sectionResized.connect(lambda idx, old_w, new_w, t_name=name, h=hdr: self._on_header_changed(t_name, h))
            hdr.sectionMoved.connect(lambda log_i, old_v, new_v, t_name=name, h=hdr: self._on_header_changed(t_name, h))

    def _on_header_changed(self, table_name: str, hdr: QHeaderView) -> None:
        if self._restoring_headers:
            return
        try:
            b64 = hdr.saveState().toBase64().data().decode("ascii")
            self.header_cfg[table_name] = b64
            save_header_config(self.header_cfg)
        except Exception:
            pass

    def _apply_saved_header_state(self, table_name: str, hdr: QHeaderView) -> None:
        b64 = self.header_cfg.get(table_name)
        if not b64:
            return
        self._restoring_headers = True
        try:
            hdr.restoreState(QByteArray.fromBase64(b64.encode("ascii")))
        except Exception:
            pass
        finally:
            self._restoring_headers = False

    def _reset_all_table_headers(self) -> None:
        reset_header_config()
        self.header_cfg = {}
        self.refresh_daily_view()
        self.refresh_monthly_view()
        self.refresh_employees_view()
        self.refresh_audit_view()
        self.refresh_users_view()
        self.refresh_settings_view()
        QMessageBox.information(self, "Tabellenansicht", "Alle Spaltenbreiten und Reihenfolgen wurden auf Standard zurückgesetzt.")

    def _refresh_branding(self) -> None:
        title = self.repo.get_app_title()
        self.setWindowTitle(f"{title} ({APP_VERSION})")
        self.brand_label.setText(title)
        lp = self.repo.get_logo_path()
        if lp and os.path.exists(lp):
            pix = QPixmap(lp)
            if not pix.isNull():
                self.logo_label.setPixmap(pix.scaled(190, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self.logo_label.setVisible(True)
                return
        self.logo_label.setPixmap(QPixmap())
        self.logo_label.setVisible(False)

    def _update_session_badge(self) -> None:
        if self.auth.current_user:
            u = self.auth.current_user
            role_de = ROLE_LABELS.get(u["role"], u["role"])
            self.session_label.setText(f"Angemeldet als:\n{u['username']} ({role_de})")
            self.logout_btn.setText("Sitzung sperren")
        else:
            self.session_label.setText("Modus: Offener Betrieb")
            self.logout_btn.setText("Anmelden / entsperren")

    def _manual_logout(self) -> None:
        if self.auth.current_user:
            self.auth.logout()
            self._update_session_badge()
            QMessageBox.information(self, "Abgemeldet", "Die aktive Bearbeitungs-Sitzung wurde gesperrt.")
        else:
            self.auth.require_auth(self, "Bitte anmelden.", require_admin=False)
            self._update_session_badge()

    def _switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self.nav_buttons):
            btn.setProperty("active", "true" if i == index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        if index == 0:
            self.refresh_daily_view()
            self.qr_scan_input.setFocus()
        elif index == 1:
            self.refresh_monthly_view()
        elif index == 2:
            self.refresh_employees_view()
        elif index == 3:
            self.refresh_audit_view()
        elif index == 4:
            self.refresh_users_view()
        elif index == 5:
            self.refresh_settings_view()

    def _rebuild_filter_pills(self, container_layout: QHBoxLayout, btn_dict: Dict[str, QPushButton], current_key: str, callback) -> str:
        while container_layout.count():
            w = container_layout.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        btn_dict.clear()

        bereiche = self.repo.get_department_names()
        if current_key != "ALLE" and current_key not in bereiche:
            current_key = "ALLE"

        for key, lbl in [("ALLE", "Alle")] + [(b, b) for b in bereiche]:
            btn = QPushButton(lbl)
            btn.setObjectName("FilterPill")
            btn.setProperty("active", "true" if key == current_key else "false")
            btn.clicked.connect(lambda checked=False, k=key: callback(k))
            container_layout.addWidget(btn)
            btn_dict[key] = btn

        return current_key

    # ---------------- SEITE 0: TAGESERFASSUNG ----------------

    def _build_daily_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("Tageserfassung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(title)

        self.daily_date = QDateEdit(QDate.currentDate())
        self.daily_date.setCalendarPopup(True)
        self.daily_date.setDisplayFormat("dd.MM.yyyy")
        self.daily_date.setMinimumWidth(145)
        self.daily_date.dateChanged.connect(self.refresh_daily_view)
        top.addWidget(self.daily_date)

        today_btn = QPushButton("Heute")
        today_btn.setObjectName("SecondaryBtn")
        today_btn.clicked.connect(lambda: self.daily_date.setDate(QDate.currentDate()))
        top.addWidget(today_btn)
        top.addStretch()

        btn_clock_in = QPushButton("+ Ausgewählte einstempeln")
        btn_clock_in.setObjectName("PrimaryBtn")
        btn_clock_in.clicked.connect(self._daily_bulk_clock_in)
        top.addWidget(btn_clock_in)

        btn_clock_out = QPushButton("Ausgewählte ausstempeln")
        btn_clock_out.setObjectName("SecondaryBtn")
        btn_clock_out.clicked.connect(self._daily_bulk_clock_out)
        top.addWidget(btn_clock_out)

        btn_absence = QPushButton("Abwesenheit / Bereitschaft")
        btn_absence.setObjectName("SecondaryBtn")
        btn_absence.clicked.connect(self._daily_bulk_absence)
        top.addWidget(btn_absence)

        layout.addLayout(top)

        scan_bar = QHBoxLayout()
        scan_lbl = QLabel("QR-Scan (Kommen/Gehen):")
        scan_lbl.setStyleSheet("font-weight: 600; color: #1E3A8A;")
        scan_bar.addWidget(scan_lbl)

        self.qr_scan_input = QLineEdit()
        self.qr_scan_input.setPlaceholderText("QR-Code hier scannen (Enter) – 30s Doppelbuchungssperre aktiv...")
        self.qr_scan_input.setFixedWidth(380)
        self.qr_scan_input.returnPressed.connect(self._on_qr_scan_enter)
        scan_bar.addWidget(self.qr_scan_input)

        self.scan_status_lbl = QLabel("Scanner bereit.")
        self.scan_status_lbl.setStyleSheet("color: #475569; font-weight: 600; padding-left: 8px;")
        scan_bar.addWidget(self.scan_status_lbl, 1)
        layout.addLayout(scan_bar)

        self.open_prev_banner = QHBoxLayout()
        self.open_prev_lbl = QLabel("")
        self.open_prev_lbl.setStyleSheet("background: #FEF3C7; color: #92400E; padding: 5px 10px; border-radius: 6px; font-weight: 600;")
        self.open_prev_lbl.setVisible(False)
        self.open_prev_jump_btn = QPushButton("Zum offenen Tag springen")
        self.open_prev_jump_btn.setObjectName("SecondaryBtn")
        self.open_prev_jump_btn.setVisible(False)
        self.open_prev_jump_btn.clicked.connect(self._jump_to_open_prev_shift)
        self._open_prev_date_str = ""
        self.open_prev_banner.addWidget(self.open_prev_lbl, 1)
        self.open_prev_banner.addWidget(self.open_prev_jump_btn)
        layout.addLayout(self.open_prev_banner)

        fbar = QHBoxLayout()
        self.daily_search = QLineEdit()
        self.daily_search.setPlaceholderText("Tabelle filtern (Name oder Personal-Nr.)...")
        self.daily_search.setFixedWidth(260)
        self.daily_search.textChanged.connect(self.refresh_daily_view)
        fbar.addWidget(self.daily_search)

        self.daily_pills_layout = QHBoxLayout()
        self.daily_pills_layout.setSpacing(6)
        fbar.addLayout(self.daily_pills_layout)
        fbar.addStretch()

        btn_sel_all = QPushButton("Alle sichtbaren markieren")
        btn_sel_all.setObjectName("SecondaryBtn")
        btn_sel_all.clicked.connect(lambda: self._set_all_daily_checks(True))
        fbar.addWidget(btn_sel_all)

        btn_sel_none = QPushButton("Auswahl aufheben")
        btn_sel_none.setObjectName("SecondaryBtn")
        btn_sel_none.clicked.connect(lambda: self._set_all_daily_checks(False))
        fbar.addWidget(btn_sel_none)

        layout.addLayout(fbar)

        splitter = QSplitter(Qt.Vertical)

        upper_box = QWidget()
        ul = QVBoxLayout(upper_box)
        ul.setContentsMargins(0, 0, 0, 0)
        ul.addWidget(QLabel("Mitarbeiter (Mehrfachauswahl oder QR-Scan für Kommen/Gehen):"))

        self.daily_emp_table = QTableWidget(0, 8)
        self.daily_emp_table.setHorizontalHeaderLabels(
            ["Auswahl", "PNr", "Nachname, Vorname", "Standort", "Std.-Bereich", "Dienste heute", "Netto heute", "Status"]
        )
        self.daily_emp_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.daily_emp_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.daily_emp_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.daily_emp_table.verticalHeader().setVisible(False)
        ul.addWidget(self.daily_emp_table)
        splitter.addWidget(upper_box)

        lower_box = QWidget()
        ll = QVBoxLayout(lower_box)
        ll.setContentsMargins(0, 6, 0, 0)

        lhead = QHBoxLayout()
        lhead.addWidget(QLabel("Einzelbuchungen am gewählten Tag:"))
        lhead.addStretch()

        btn_edit_entry = QPushButton("Ausgewählten Eintrag korrigieren")
        btn_edit_entry.setObjectName("SecondaryBtn")
        btn_edit_entry.clicked.connect(self._daily_edit_selected_entry)
        lhead.addWidget(btn_edit_entry)

        btn_del_entries = QPushButton("Markierte Einträge endgültig löschen")
        btn_del_entries.setObjectName("DangerBtn")
        btn_del_entries.clicked.connect(self._daily_delete_checked_entries)
        lhead.addWidget(btn_del_entries)

        ll.addLayout(lhead)

        self.daily_entries_table = QTableWidget(0, 10)
        self.daily_entries_table.setHorizontalHeaderLabels(
            ["Löschen", "PNr", "Nachname, Vorname", "Bereich", "Typ", "Kommen", "Gehen", "Pause", "Netto (HH:MM)", "Notiz"]
        )
        self.daily_entries_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.daily_entries_table.horizontalHeader().setSectionResizeMode(9, QHeaderView.Stretch)
        self.daily_entries_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.daily_entries_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.daily_entries_table.verticalHeader().setVisible(False)
        self.daily_entries_table.doubleClicked.connect(self._daily_edit_selected_entry)
        ll.addWidget(self.daily_entries_table)
        splitter.addWidget(lower_box)

        splitter.setSizes([430, 320])
        layout.addWidget(splitter, 1)
        return page

    def _on_qr_scan_enter(self) -> None:
        raw = self.qr_scan_input.text().strip()
        self.qr_scan_input.clear()
        if not raw:
            self.qr_scan_input.setFocus()
            return

        work_date = self.daily_date.date().toString("yyyy-MM-dd")
        status, msg = self.repo.scan_clock_toggle(raw, work_date=work_date)
        play_scan_sound(status)
        self.refresh_daily_view()

        if status == "ok":
            self.scan_status_lbl.setStyleSheet("color: #15803D; font-weight: 600; padding-left: 8px;")
            self.scan_status_lbl.setText(msg)
        elif status == "manual":
            self.scan_status_lbl.setStyleSheet("background: #7F1D1D; color: #FFFFFF; font-weight: 600; padding: 3px 8px; border-radius: 5px;")
            self.scan_status_lbl.setText(msg)
            QMessageBox.information(self, "in Klärung", msg)
        else:
            self.scan_status_lbl.setStyleSheet("color: #B91C1C; font-weight: 600; padding-left: 8px;")
            self.scan_status_lbl.setText(msg)
            QMessageBox.warning(self, "QR-Stempelung", msg)

        self.qr_scan_input.setFocus()

    def _jump_to_open_prev_shift(self) -> None:
        if self._open_prev_date_str:
            qd = QDate.fromString(self._open_prev_date_str, "yyyy-MM-dd")
            if qd.isValid():
                self.daily_date.setDate(qd)

    def _set_daily_filter(self, key: str) -> None:
        self.current_bereich_filter = key
        self.refresh_daily_view()

    def _set_all_daily_checks(self, state: bool) -> None:
        for r in range(self.daily_emp_table.rowCount()):
            chk = self.daily_emp_table.cellWidget(r, 0)
            if isinstance(chk, QCheckBox):
                chk.setChecked(state)

    def _get_checked_daily_employee_ids(self) -> List[int]:
        ids = []
        for r in range(self.daily_emp_table.rowCount()):
            chk = self.daily_emp_table.cellWidget(r, 0)
            if isinstance(chk, QCheckBox) and chk.isChecked():
                ids.append(int(chk.property("emp_id")))
        return ids

    def refresh_daily_view(self) -> None:
        self.current_bereich_filter = self._rebuild_filter_pills(
            self.daily_pills_layout, self.daily_filter_btns, self.current_bereich_filter, self._set_daily_filter
        )

        work_date = self.daily_date.date().toString("yyyy-MM-dd")
        prev_open = self.repo.find_earliest_open_shift_before(work_date)
        if prev_open:
            self._open_prev_date_str = prev_open["work_date"]
            self.open_prev_lbl.setText(
                f"Offene Buchung vom {prev_open['work_date']}: {prev_open['nachname']}, {prev_open['vorname']} (Kommen {prev_open['kommen']})"
            )
            self.open_prev_lbl.setVisible(True)
            self.open_prev_jump_btn.setVisible(True)
        else:
            self._open_prev_date_str = ""
            self.open_prev_lbl.setVisible(False)
            self.open_prev_jump_btn.setVisible(False)
        search = self.daily_search.text().strip().lower()
        employees = self.repo.list_employees(include_inactive=False)
        entries = self.repo.get_entries_for_date(work_date)

        if "ALLE" in self.daily_filter_btns:
            self.daily_filter_btns["ALLE"].setText(f"Alle ({len(employees)})")
        for b_name, btn in self.daily_filter_btns.items():
            if b_name != "ALLE":
                cnt = sum(1 for e in employees if e["default_bereich"] == b_name)
                btn.setText(f"{b_name} ({cnt})")

        entries_by_emp: Dict[int, List[Dict[str, Any]]] = {}
        for e in entries:
            entries_by_emp.setdefault(e["employee_id"], []).append(e)

        filtered_emps = [
            emp for emp in employees
            if (self.current_bereich_filter == "ALLE" or emp["default_bereich"] == self.current_bereich_filter)
            and (not search or search in f"{emp['pos_nr']} {emp['nachname']} {emp['vorname']} {emp.get('location_name', '')}".lower())
        ]

        self.daily_emp_table.setRowCount(len(filtered_emps))
        for r, emp in enumerate(filtered_emps):
            eid = emp["id"]
            emp_e = entries_by_emp.get(eid, [])

            chk = QCheckBox()
            chk.setProperty("emp_id", eid)
            chk.setStyleSheet("margin-left: 18px;")
            self.daily_emp_table.setCellWidget(r, 0, chk)

            self.daily_emp_table.setItem(r, 1, QTableWidgetItem(emp["pos_nr"]))
            self.daily_emp_table.setItem(r, 2, QTableWidgetItem(f"{emp['nachname']}, {emp['vorname']}"))
            self.daily_emp_table.setItem(r, 3, QTableWidgetItem(emp.get("location_name") or ""))

            ber_item = QTableWidgetItem(emp["default_bereich"])
            ber_item.setTextAlignment(Qt.AlignCenter)
            self.daily_emp_table.setItem(r, 4, ber_item)

            has_clar = any(int(x.get("needs_clarification") or 0) == 1 for x in emp_e)
            if not emp_e:
                summary, net_str, status = "—", "00:00", "Bereit"
            else:
                parts, work_min, standby_min, has_open = [], 0, 0, False
                for x in emp_e:
                    m_val = int(x["net_minutes"] or 0)
                    if x["entry_type"] == "ABSENCE":
                        parts.append(f"{x['absence_type']} ({x['bereich']})")
                        if x.get("absence_type") == "Bereitschaft":
                            standby_min += m_val
                    else:
                        work_min += m_val
                        g_txt = x["gehen"] if x["gehen"] else "offen"
                        if not x["gehen"]:
                            has_open = True
                        parts.append(f"{x['bereich']} {x['kommen']}-{g_txt}")
                summary = " | ".join(parts)
                net_str = f"{format_minutes_as_hours(work_min)} (B: {format_minutes_as_hours(standby_min)})" if standby_min > 0 else format_minutes_as_hours(work_min)
                status = "in Klärung" if has_clar else ("Aktiv (offen)" if has_open else "Erfasst")

            self.daily_emp_table.setItem(r, 5, QTableWidgetItem(summary))
            self.daily_emp_table.setItem(r, 6, QTableWidgetItem(net_str))
            st_item = QTableWidgetItem(status)
            if status == "in Klärung":
                st_item.setBackground(QColor("#7F1D1D"))
                st_item.setForeground(QColor("#FFFFFF"))
            elif status.startswith("Aktiv"):
                st_item.setBackground(QColor("#DCFCE7"))
            self.daily_emp_table.setItem(r, 7, st_item)

        self._apply_saved_header_state("daily_emp_table", self.daily_emp_table.horizontalHeader())

        filtered_entries = [
            e for e in entries
            if (self.current_bereich_filter == "ALLE" or e["bereich"] == self.current_bereich_filter)
            and (not search or search in f"{e['pos_nr']} {e['nachname']} {e['vorname']}".lower())
        ]

        self.daily_entries_table.setRowCount(len(filtered_entries))
        for r, e in enumerate(filtered_entries):
            chk = QCheckBox()
            chk.setProperty("entry_id", e["id"])
            chk.setStyleSheet("margin-left: 18px;")
            self.daily_entries_table.setCellWidget(r, 0, chk)

            pnr_item = QTableWidgetItem(e["pos_nr"])
            pnr_item.setData(Qt.UserRole, e)
            self.daily_entries_table.setItem(r, 1, pnr_item)
            self.daily_entries_table.setItem(r, 2, QTableWidgetItem(f"{e['nachname']}, {e['vorname']}"))
            self.daily_entries_table.setItem(r, 3, QTableWidgetItem(e["bereich"]))

            if e["entry_type"] == "ABSENCE":
                self.daily_entries_table.setItem(r, 4, QTableWidgetItem(f"Abwesenheit: {e['absence_type']}"))
                self.daily_entries_table.setItem(r, 5, QTableWidgetItem("—"))
                self.daily_entries_table.setItem(r, 6, QTableWidgetItem("—"))
                self.daily_entries_table.setItem(r, 7, QTableWidgetItem("—"))
            else:
                self.daily_entries_table.setItem(r, 4, QTableWidgetItem("Dienst / Schicht"))
                self.daily_entries_table.setItem(r, 5, QTableWidgetItem(e["kommen"] or "—"))
                self.daily_entries_table.setItem(r, 6, QTableWidgetItem(e["gehen"] or "offen"))
                self.daily_entries_table.setItem(r, 7, QTableWidgetItem(f"{e['pause_min']} Min"))

            is_clar = int(e.get("needs_clarification") or 0) == 1
            info = "in Klärung" if is_clar else format_minutes_as_hours(e["net_minutes"])
            if e["is_modified"] and not is_clar:
                info += " [Geändert]"
            info_item = QTableWidgetItem(info)
            if is_clar:
                info_item.setBackground(QColor("#7F1D1D"))
                info_item.setForeground(QColor("#FFFFFF"))
            elif e["is_modified"]:
                info_item.setBackground(QColor("#FEF08A"))
            self.daily_entries_table.setItem(r, 8, info_item)
            self.daily_entries_table.setItem(r, 9, QTableWidgetItem(e.get("note") or ""))

        self._apply_saved_header_state("daily_entries_table", self.daily_entries_table.horizontalHeader())

    def _daily_bulk_clock_in(self) -> None:
        emp_ids = self._get_checked_daily_employee_ids()
        if not emp_ids:
            QMessageBox.information(self, "Auswahl fehlt", "Bitte mindestens einen Mitarbeiter anhaken.")
            return
        now_str = datetime.now().strftime("%H:%M")
        bereiche = self.repo.get_department_names()
        def_ber = self.current_bereich_filter if self.current_bereich_filter in bereiche else bereiche[0]
        dlg = BulkShiftDialog(len(emp_ids), bereiche=bereiche, default_bereich=def_ber, default_kommen=now_str, parent=self)
        if dlg.exec() == QDialog.Accepted:
            work_date = self.daily_date.date().toString("yyyy-MM-dd")
            kommen_v = dlg.kommen_edit.text().strip()
            gehen_v = dlg.gehen_edit.text().strip()
            if gehen_v:
                overlaps = [ov for eid in emp_ids if (ov := self.repo.check_shift_overlap(eid, work_date, kommen_v, gehen_v))]
                if overlaps and QMessageBox.question(self, "Zeitüberschneidung erkannt", "\n".join(overlaps[:3]) + "\n\nTrotzdem eintragen?") != QMessageBox.Yes:
                    return
            cnt = self.repo.add_shift_entries_bulk(emp_ids, work_date, dlg.bereich_cb.currentText(), kommen_v, gehen_v, dlg.pause_spin.value(), dlg.note_edit.text())
            self.refresh_daily_view()
            QMessageBox.information(self, "Gespeichert", f"{cnt} Dienst(e) eingetragen.")

    def _daily_bulk_clock_out(self) -> None:
        emp_ids = self._get_checked_daily_employee_ids()
        if not emp_ids:
            QMessageBox.information(self, "Auswahl fehlt", "Bitte mindestens einen Mitarbeiter anhaken.")
            return
        dlg = BulkClockOutDialog(len(emp_ids), default_gehen=datetime.now().strftime("%H:%M"), parent=self)
        if dlg.exec() == QDialog.Accepted:
            work_date = self.daily_date.date().toString("yyyy-MM-dd")
            cnt = self.repo.clock_out_open_shifts_bulk(emp_ids, work_date, dlg.gehen_edit.text(), dlg.pause_spin.value())
            self.refresh_daily_view()
            QMessageBox.information(self, "Ausgestempelt", f"{cnt} offene(r) Dienst(e) abgeschlossen.")

    def _daily_bulk_absence(self) -> None:
        emp_ids = self._get_checked_daily_employee_ids()
        if not emp_ids:
            QMessageBox.information(self, "Auswahl fehlt", "Bitte mindestens einen Mitarbeiter anhaken.")
            return
        dlg = BulkAbsenceDialog(len(emp_ids), default_date=self.daily_date.date(), parent=self)
        if dlg.exec() == QDialog.Accepted:
            ins, upd = self.repo.add_absence_range_bulk(
                emp_ids,
                dlg.date_from.date().toString("yyyy-MM-dd"),
                dlg.date_to.date().toString("yyyy-MM-dd"),
                dlg.type_cb.currentText(),
                skip_weekends=dlg.skip_weekends_chk.isChecked(),
                note=dlg.note_edit.text(),
            )
            self.refresh_daily_view()
            msg = f"{ins} Tag(e) neu eingetragen" + (f", {upd} bestehende(r) Tag(e) aktualisiert" if upd > 0 else "")
            QMessageBox.information(self, "Gespeichert", msg + ".")

    def _daily_edit_selected_entry(self) -> None:
        row = self.daily_entries_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Hinweis", "Bitte zuerst einen Eintrag in der unteren Tabelle anklicken.")
            return
        entry = self.daily_entries_table.item(row, 1).data(Qt.UserRole)
        user = self.auth.require_auth(self, "Für nachträgliche Änderungen an Zeitbuchungen ist eine Benutzer-Anmeldung erforderlich.", require_admin=False)
        self._update_session_badge()
        if not user:
            return
        dlg = EditEntryDialog(entry, bereiche=self.repo.get_department_names(), parent=self)
        if dlg.exec() == QDialog.Accepted:
            _, msg = self.repo.update_time_entry_audited(
                user["username"],
                entry["id"],
                dlg.bereich_cb.currentText(),
                dlg.type_cb.currentData(),
                dlg.kommen_edit.text(),
                dlg.gehen_edit.text(),
                dlg.pause_spin.value(),
                dlg.absence_cb.currentText(),
                dlg.note_edit.text(),
                clear_clarification=dlg.clear_clar_chk.isChecked(),
            )
            self.refresh_daily_view()
            QMessageBox.information(self, "Korrektur", msg)

    def _daily_delete_checked_entries(self) -> None:
        entry_ids = [
            int(chk.property("entry_id"))
            for r in range(self.daily_entries_table.rowCount())
            if isinstance((chk := self.daily_entries_table.cellWidget(r, 0)), QCheckBox) and chk.isChecked()
        ]
        if not entry_ids:
            QMessageBox.information(self, "Auswahl fehlt", "Bitte mindestens einen Eintrag in der Spalte 'Löschen' anhaken.")
            return
        user = self.auth.require_auth(self, f"Endgültiges Löschen von {len(entry_ids)} Datensatz/Datensätzen erfordert Administrator-Rechte.", require_admin=True)
        self._update_session_badge()
        if not user:
            return
        if QMessageBox.question(self, "Endgültig löschen bestätigen", f"{len(entry_ids)} Datensatz/Datensätze wirklich endgültig löschen?") == QMessageBox.Yes:
            _, msg = self.repo.delete_time_entries_audited(user["username"], entry_ids)
            self.refresh_daily_view()
            QMessageBox.information(self, "Gelöscht", msg)

    # ---------------- SEITE 1: MONATSÜBERSICHT ----------------

    def _build_monthly_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("Monatsübersicht")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(title)

        self.month_combo = QComboBox()
        for idx, m_name in enumerate(["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"], start=1):
            self.month_combo.addItem(m_name, idx)
        self.month_combo.setCurrentIndex(datetime.now().month - 1)
        self.month_combo.currentIndexChanged.connect(self.refresh_monthly_view)
        top.addWidget(self.month_combo)

        self.year_combo = QComboBox()
        cur_y = datetime.now().year
        for y in range(cur_y - 2, cur_y + 3):
            self.year_combo.addItem(str(y), y)
        self.year_combo.setCurrentText(str(cur_y))
        self.year_combo.currentIndexChanged.connect(self.refresh_monthly_view)
        top.addWidget(self.year_combo)

        top.addStretch()

        legend = QLabel("  Dunkelrot = in Klärung  |  Gelb = Geändert  |  Blau = Feiertag  |  Grau = WE  ")
        legend.setStyleSheet("background: #FEF9C3; color: #854D0E; border: 1px solid #FDE047; border-radius: 6px; padding: 5px 10px; font-weight: 600;")
        top.addWidget(legend)

        btn_clear_yellow = QPushButton("Markierungen freigeben")
        btn_clear_yellow.setObjectName("SecondaryBtn")
        btn_clear_yellow.clicked.connect(self._month_clear_yellow_flags)
        top.addWidget(btn_clear_yellow)

        btn_csv_exp = QPushButton("CSV-Export")
        btn_csv_exp.setObjectName("SecondaryBtn")
        btn_csv_exp.clicked.connect(self._month_export_custom_csv)
        top.addWidget(btn_csv_exp)

        btn_emp_pdf = QPushButton("Einzel-PDF (MA)")
        btn_emp_pdf.setObjectName("SecondaryBtn")
        btn_emp_pdf.clicked.connect(self._month_export_single_employee_pdf)
        top.addWidget(btn_emp_pdf)

        btn_pdf = QPushButton("Monats-PDF")
        btn_pdf.setObjectName("PrimaryBtn")
        btn_pdf.clicked.connect(self._month_export_pdf)
        top.addWidget(btn_pdf)

        layout.addLayout(top)

        print_bar = QHBoxLayout()
        print_bar.addStretch()
        self.print_after_export_chk = QCheckBox("PDF nach Export direkt an gewählten Drucker senden")
        print_bar.addWidget(self.print_after_export_chk)
        print_bar.addWidget(QLabel("Drucker:"))
        self.printer_cb = QComboBox()
        printers = [p.printerName() for p in QPrinterInfo.availablePrinters() if p.printerName()]
        self.printer_cb.addItems(printers if printers else ["Standarddrucker"])
        self.printer_cb.setMinimumWidth(220)
        print_bar.addWidget(self.printer_cb)

        btn_reset_hdr = QPushButton("Spaltenansicht zurücksetzen")
        btn_reset_hdr.setObjectName("SecondaryBtn")
        btn_reset_hdr.clicked.connect(self._reset_all_table_headers)
        print_bar.addWidget(btn_reset_hdr)
        layout.addLayout(print_bar)

        fbar = QHBoxLayout()
        self.month_search = QLineEdit()
        self.month_search.setPlaceholderText("Suche Name oder Personal-Nr...")
        self.month_search.setFixedWidth(260)
        self.month_search.textChanged.connect(self.refresh_monthly_view)
        fbar.addWidget(self.month_search)

        self.month_pills_layout = QHBoxLayout()
        self.month_pills_layout.setSpacing(6)
        fbar.addLayout(self.month_pills_layout)
        fbar.addStretch()
        layout.addLayout(fbar)

        splitter = QSplitter(Qt.Vertical)
        self.month_table = QTableWidget(0, 37)
        self.month_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.month_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.month_table.verticalHeader().setVisible(False)
        splitter.addWidget(self.month_table)

        log_box = QWidget()
        ll = QVBoxLayout(log_box)
        ll.setContentsMargins(0, 6, 0, 0)
        ll.addWidget(QLabel("Änderungsprotokoll (letzte nachträgliche Korrekturen & Löschungen):"))
        self.month_log_table = QTableWidget(0, 5)
        self.month_log_table.setHorizontalHeaderLabels(["Zeitpunkt", "Benutzer", "Betroffen", "Aktion", "Änderung (Vorher -> Nachher)"])
        self.month_log_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.month_log_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.month_log_table.verticalHeader().setVisible(False)
        ll.addWidget(self.month_log_table)
        splitter.addWidget(log_box)

        splitter.setSizes([540, 200])
        layout.addWidget(splitter, 1)
        return page

    def _set_month_filter(self, key: str) -> None:
        self.month_bereich_filter = key
        self.refresh_monthly_view()

    def _get_filtered_monthly_rows(self) -> List[Dict[str, Any]]:
        year = int(self.year_combo.currentData())
        month = int(self.month_combo.currentData())
        search = self.month_search.text().strip().lower()
        return [
            r for r in self.repo.get_monthly_matrix(year, month)
            if (self.month_bereich_filter == "ALLE" or r["bereich"] == self.month_bereich_filter)
            and (not search or search in f"{r['pos_nr']} {r['nachname']} {r['vorname']} {r.get('location_name', '')}".lower())
        ]

    def refresh_monthly_view(self) -> None:
        self.month_bereich_filter = self._rebuild_filter_pills(
            self.month_pills_layout, self.month_filter_btns, self.month_bereich_filter, self._set_month_filter
        )
        year = int(self.year_combo.currentData())
        month = int(self.month_combo.currentData())
        days_in_month = calendar.monthrange(year, month)[1]
        weekend_days = {d for d in range(1, days_in_month + 1) if datetime(year, month, d).weekday() >= 5}
        rows = self._get_filtered_monthly_rows()

        headers = ["PNr", "Name, Vorname", "Bereich"] + [f"{d:02d}" for d in range(1, days_in_month + 1)] + ["Ist", "Soll", "Diff"]
        self.month_table.setColumnCount(len(headers))
        self.month_table.setHorizontalHeaderLabels(headers)
        self.month_table.setColumnWidth(0, 62)
        self.month_table.setColumnWidth(1, 180)
        self.month_table.setColumnWidth(2, 86)
        for c in range(3, 3 + days_in_month):
            self.month_table.setColumnWidth(c, 58)
        self.month_table.setColumnWidth(3 + days_in_month, 72)
        self.month_table.setColumnWidth(4 + days_in_month, 72)
        self.month_table.setColumnWidth(5 + days_in_month, 78)

        self.month_table.setRowCount(len(rows))
        bold_font = QFont()
        bold_font.setBold(True)

        for r_idx, r in enumerate(rows):
            emp_hol_days = set(r.get("holiday_days") or [])
            day_clar = r.get("day_clarification") or {}
            pnr_item = QTableWidgetItem(r["pos_nr"])
            pnr_item.setData(Qt.UserRole, r["employee_id"])
            self.month_table.setItem(r_idx, 0, pnr_item)

            name_txt = f"{r['nachname']}, {r['vorname']}" + (f" ({r['bereich']})" if r["is_secondary_row"] else "")
            self.month_table.setItem(r_idx, 1, QTableWidgetItem(name_txt))

            ber_item = QTableWidgetItem(r["bereich"])
            ber_item.setTextAlignment(Qt.AlignCenter)
            self.month_table.setItem(r_idx, 2, ber_item)

            for d in range(1, days_in_month + 1):
                val = r["days"].get(d, "—")
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignCenter)
                if day_clar.get(d, False):
                    item.setBackground(QColor("#7F1D1D"))
                    item.setForeground(QColor("#FFFFFF"))
                    item.setToolTip("in Klärung (bitte in der Tageserfassung prüfen/freigeben)")
                elif r["day_modified"].get(d, False):
                    item.setBackground(QColor("#FEF08A"))
                elif d in emp_hol_days:
                    item.setBackground(QColor("#DBEAFE"))
                elif d in weekend_days:
                    item.setBackground(QColor("#F1F5F9"))
                self.month_table.setItem(r_idx, 2 + d, item)

            ist_item = QTableWidgetItem(r["total_hours_str"])
            ist_item.setFont(bold_font)
            ist_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.month_table.setItem(r_idx, 3 + days_in_month, ist_item)

            soll_item = QTableWidgetItem(r["soll_hours_str"])
            soll_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.month_table.setItem(r_idx, 4 + days_in_month, soll_item)

            diff_item = QTableWidgetItem(r["diff_hours_str"])
            diff_item.setFont(bold_font)
            diff_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if r["diff_hours"] is not None:
                diff_item.setForeground(QColor("#15803D" if r["diff_hours"] >= 0 else "#B91C1C"))
            self.month_table.setItem(r_idx, 5 + days_in_month, diff_item)

        self._apply_saved_header_state("month_table", self.month_table.horizontalHeader())

        logs = self.repo.list_audit_logs(limit=25)
        self.month_log_table.setRowCount(len(logs))
        for i, lg in enumerate(logs):
            self.month_log_table.setItem(i, 0, QTableWidgetItem(lg["timestamp"]))
            self.month_log_table.setItem(i, 1, QTableWidgetItem(lg["username"]))
            self.month_log_table.setItem(i, 2, QTableWidgetItem(lg["target_label"]))
            self.month_log_table.setItem(i, 3, QTableWidgetItem(AUDIT_ACTION_LABELS.get(lg["action"], lg["action"])))
            self.month_log_table.setItem(i, 4, QTableWidgetItem(lg["diff_summary"]))
        self._apply_saved_header_state("month_log_table", self.month_log_table.horizontalHeader())

    def _maybe_print_pdf(self, pdf_path: str) -> str:
        if not self.print_after_export_chk.isChecked():
            return ""
        chosen = self.printer_cb.currentText().strip()
        _, p_msg = print_pdf_to_printer(pdf_path, printer_name=None if chosen in ("", "Standarddrucker") else chosen)
        return f"\n{p_msg}"

    def _month_clear_yellow_flags(self) -> None:
        user = self.auth.require_auth(self, "Das Freigeben gelber Änderungsmarkierungen erfordert Administrator-Rechte.", require_admin=True)
        self._update_session_badge()
        if not user:
            return
        cnt = self.repo.clear_modified_flags_for_month(user["username"], int(self.year_combo.currentData()), int(self.month_combo.currentData()))
        self.refresh_monthly_view()
        QMessageBox.information(self, "Freigegeben", f"{cnt} gelbe Markierung(en) wurden zurückgesetzt.")

    def _month_export_custom_csv(self) -> None:
        user = self.auth.require_auth(self, "Für den CSV-Export bitte anmelden.", require_admin=False)
        self._update_session_badge()
        if not user:
            return
        dlg = CsvExportComposerDialog(self.repo, user["username"], parent=self)
        if dlg.exec() != QDialog.Accepted:
            return
        tpl = dlg.current_template()
        if not tpl.get("columns"):
            QMessageBox.warning(self, "CSV-Export", "Bitte mindestens eine Spalte auswählen.")
            return
        year = int(self.year_combo.currentData())
        month = int(self.month_combo.currentData())
        default_name = f"Export_{year}_{month:02d}_{self.month_bereich_filter}.csv"
        out_path, _ = QFileDialog.getSaveFileName(self, "CSV-Export speichern", default_name, "CSV (*.csv)")
        if not out_path:
            return
        ok, msg = self.repo.export_composer_csv(out_path, year, month, self.month_bereich_filter, tpl)
        if ok:
            QMessageBox.information(self, "CSV-Export", msg)
        else:
            QMessageBox.warning(self, "CSV-Export", msg)

    def _month_export_pdf(self) -> None:
        year = int(self.year_combo.currentData())
        month = int(self.month_combo.currentData())
        rows = self._get_filtered_monthly_rows()
        path, _ = QFileDialog.getSaveFileName(self, "Monatsübersicht als PDF speichern", f"Monatsuebersicht_{year}_{month:02d}_{self.month_bereich_filter}.pdf", "PDF (*.pdf)")
        if not path:
            return
        export_monthly_pdf(path, self.repo.get_app_title(), year, month, self.month_bereich_filter, rows, logo_path=self.repo.get_logo_path())
        QMessageBox.information(self, "PDF erstellt", f"Monats-PDF gespeichert unter:\n{path}{self._maybe_print_pdf(path)}")

    def _month_export_single_employee_pdf(self) -> None:
        row = self.month_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Mitarbeiter wählen", "Bitte zuerst eine Mitarbeiter-Zeile anklicken.")
            return
        emp = self.repo.get_employee_by_id(int(self.month_table.item(row, 0).data(Qt.UserRole)))
        if not emp:
            return
        year = int(self.year_combo.currentData())
        month = int(self.month_combo.currentData())
        safe_name = f"{emp['nachname']}_{emp['vorname']}".replace(" ", "_")
        path, _ = QFileDialog.getSaveFileName(self, "Einzel-Arbeitszeitnachweis speichern", f"Arbeitszeitnachweis_{safe_name}_{year}_{month:02d}.pdf", "PDF (*.pdf)")
        if not path:
            return
        export_employee_pdf(
            path,
            self.repo.get_app_title(),
            emp,
            year,
            month,
            self.repo.get_entries_for_employee_month(emp["id"], year, month),
            state=self.repo.get_state_for_department(emp.get("default_bereich") or ""),
            logo_path=self.repo.get_logo_path(),
        )
        QMessageBox.information(self, "PDF erstellt", f"Arbeitszeitnachweis gespeichert unter:\n{path}{self._maybe_print_pdf(path)}")

    # ---------------- SEITE 2: STAMMDATEN, CSV & QR-ETIKETTEN (EXKLUSIV ADMIN) ----------------

    def _build_employees_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("Stammdaten, CSV & QR-Etiketten")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(title)
        top.addStretch()

        btn_qr_pdf = QPushButton("QR-Streifen PDF (Auswahl)")
        btn_qr_pdf.setObjectName("SecondaryBtn")
        btn_qr_pdf.clicked.connect(self._emp_export_selected_qr_pdf)
        top.addWidget(btn_qr_pdf)

        btn_csv = QPushButton("CSV importieren")
        btn_csv.setObjectName("PrimaryBtn")
        btn_csv.clicked.connect(self._emp_import_csv)
        top.addWidget(btn_csv)

        btn_add = QPushButton("+ Mitarbeiter anlegen")
        btn_add.setObjectName("SecondaryBtn")
        btn_add.clicked.connect(self._emp_add)
        top.addWidget(btn_add)

        btn_edit = QPushButton("Ausgewählten / QR öffnen")
        btn_edit.setObjectName("SecondaryBtn")
        btn_edit.clicked.connect(self._emp_edit)
        top.addWidget(btn_edit)

        btn_del = QPushButton("Markierte endgültig löschen")
        btn_del.setObjectName("DangerBtn")
        btn_del.clicked.connect(self._emp_delete_bulk)
        top.addWidget(btn_del)

        layout.addLayout(top)

        fbar = QHBoxLayout()
        self.emp_search = QLineEdit()
        self.emp_search.setPlaceholderText("Stammdaten filtern (Name, Personal-Nr., Standort, Bereich)...")
        self.emp_search.setFixedWidth(340)
        self.emp_search.textChanged.connect(self.refresh_employees_view)
        fbar.addWidget(self.emp_search)
        fbar.addStretch()

        fbar.addWidget(QLabel("TZe-Band:"))
        self.qr_batch_tape_cb = QComboBox()
        self.qr_batch_tape_cb.addItems(["12 mm", "18 mm", "24 mm"])
        self.qr_batch_tape_cb.setCurrentText("12 mm")
        fbar.addWidget(self.qr_batch_tape_cb)

        fbar.addWidget(QLabel("Abstand:"))
        self.qr_gap_spin = QDoubleSpinBox()
        self.qr_gap_spin.setRange(2.0, 50.0)
        self.qr_gap_spin.setSingleStep(1.0)
        self.qr_gap_spin.setDecimals(0)
        self.qr_gap_spin.setValue(10.0)
        self.qr_gap_spin.setSuffix(" mm")
        self.qr_gap_spin.setFixedWidth(82)
        fbar.addWidget(self.qr_gap_spin)
        layout.addLayout(fbar)

        self.emp_table = QTableWidget(0, 8)
        self.emp_table.setHorizontalHeaderLabels(
            ["Auswahl", "PNr", "Nachname", "Vorname", "Wochenstd.", "Abw.-Std.", "Standort", "Standard-Bereich"]
        )
        self.emp_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.emp_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.emp_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.emp_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.emp_table.verticalHeader().setVisible(False)
        self.emp_table.doubleClicked.connect(self._emp_edit)
        layout.addWidget(self.emp_table, 1)
        return page

    def refresh_employees_view(self) -> None:
        search = self.emp_search.text().strip().lower()
        emps = [
            e for e in self.repo.list_employees(include_inactive=False)
            if not search or search in f"{e['pos_nr']} {e['nachname']} {e['vorname']} {e.get('location_name', '')} {e['default_bereich']}".lower()
        ]
        self.emp_table.setRowCount(len(emps))
        for r, e in enumerate(emps):
            chk = QCheckBox()
            chk.setProperty("emp_id", e["id"])
            chk.setStyleSheet("margin-left: 18px;")
            self.emp_table.setCellWidget(r, 0, chk)

            pnr_item = QTableWidgetItem(e["pos_nr"])
            pnr_item.setData(Qt.UserRole, e)
            self.emp_table.setItem(r, 1, pnr_item)
            self.emp_table.setItem(r, 2, QTableWidgetItem(e["nachname"]))
            self.emp_table.setItem(r, 3, QTableWidgetItem(e["vorname"]))
            self.emp_table.setItem(r, 4, QTableWidgetItem(format_minutes_as_hours(int(round(float(e["wochenstunden"]) * 60)))))
            self.emp_table.setItem(r, 5, QTableWidgetItem(format_minutes_as_hours(int(round(float(e["abwesenheitsstunden"]) * 60)))))
            self.emp_table.setItem(r, 6, QTableWidgetItem(e.get("location_name") or ""))
            self.emp_table.setItem(r, 7, QTableWidgetItem(e["default_bereich"]))
        self._apply_saved_header_state("emp_table", self.emp_table.horizontalHeader())

    def _emp_export_selected_qr_pdf(self) -> None:
        selected_emps = [
            self.emp_table.item(r, 1).data(Qt.UserRole)
            for r in range(self.emp_table.rowCount())
            if isinstance((chk := self.emp_table.cellWidget(r, 0)), QCheckBox) and chk.isChecked()
        ]
        if not selected_emps:
            QMessageBox.information(self, "Auswahl fehlt", "Bitte zuerst die gewünschten Mitarbeiter anhaken.")
            return
        tape_mm = float(self.qr_batch_tape_cb.currentText().replace("mm", "").strip() or "12")
        gap_mm = float(self.qr_gap_spin.value())
        out_path, _ = QFileDialog.getSaveFileName(self, "QR-Streifen als PDF speichern", f"QR_Streifen_{int(tape_mm)}mm_{len(selected_emps)}MA.pdf", "PDF (*.pdf)")
        if not out_path:
            return
        ok, msg = export_qr_strip_pdf(selected_emps, out_path, tape_mm=tape_mm, gap_mm=gap_mm)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "QR-Streifen PDF", msg)

    def _emp_import_csv(self) -> None:
        admin = self.auth.require_auth(self, "Der CSV-Import darf nur durch einen Administrator erfolgen.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Mitarbeiter-CSV auswählen", "", "CSV-Dateien (*.csv)")
        if not path:
            return
        _, _, msg = self.repo.import_employees_csv(admin["username"], path)
        self.refresh_employees_view()
        QMessageBox.information(self, "CSV-Import", msg)

    def _emp_add(self) -> None:
        admin = self.auth.require_auth(self, "Mitarbeiter anlegen darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        dlg = EmployeeDialog(self.repo.get_department_names(), standorte=self.repo.get_location_names(), emp=None, parent=self)
        if dlg.exec() == QDialog.Accepted:
            _, msg = self.repo.create_employee(
                admin["username"], dlg.pos_edit.text(), dlg.nachname_edit.text(), dlg.vorname_edit.text(),
                dlg.wstd_spin.value(), dlg.astd_spin.value(), dlg.bereich_cb.currentText(), location_name=dlg.loc_cb.currentText(),
            )
            self.refresh_employees_view()
            QMessageBox.information(self, "Stammdaten", msg)

    def _emp_edit(self) -> None:
        row = self.emp_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Hinweis", "Bitte zuerst einen Mitarbeiter in der Liste anklicken.")
            return
        emp = self.emp_table.item(row, 1).data(Qt.UserRole)
        admin = self.auth.require_auth(self, "Stammdaten ändern darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        dlg = EmployeeDialog(self.repo.get_department_names(), standorte=self.repo.get_location_names(), emp=emp, parent=self)
        if dlg.exec() == QDialog.Accepted:
            _, msg = self.repo.update_employee(
                admin["username"], emp["id"], dlg.pos_edit.text(), dlg.nachname_edit.text(), dlg.vorname_edit.text(),
                dlg.wstd_spin.value(), dlg.astd_spin.value(), dlg.bereich_cb.currentText(), location_name=dlg.loc_cb.currentText(),
            )
            self.refresh_employees_view()
            QMessageBox.information(self, "Stammdaten", msg)

    def _emp_delete_bulk(self) -> None:
        emp_ids = [
            int(chk.property("emp_id"))
            for r in range(self.emp_table.rowCount())
            if isinstance((chk := self.emp_table.cellWidget(r, 0)), QCheckBox) and chk.isChecked()
        ]
        if not emp_ids:
            QMessageBox.information(self, "Auswahl fehlt", "Bitte mindestens einen Mitarbeiter anhaken.")
            return
        admin = self.auth.require_auth(self, f"Endgültiges Löschen von {len(emp_ids)} Mitarbeiter(n) erfordert Administrator-Rechte.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        if QMessageBox.question(self, "Mitarbeiter endgültig löschen", f"{len(emp_ids)} Mitarbeiter inkl. aller Zeitbuchungen endgültig löschen?") == QMessageBox.Yes:
            _, msg = self.repo.delete_employees_permanently(admin["username"], emp_ids)
            self.refresh_employees_view()
            QMessageBox.information(self, "Gelöscht", msg)

    # ---------------- SEITE 3: ÄNDERUNGSPROTOKOLL ----------------

    def _build_audit_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("Änderungsprotokoll (Audit-Log)")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(title)
        top.addStretch()

        self.audit_search = QLineEdit()
        self.audit_search.setPlaceholderText("Protokoll durchsuchen...")
        self.audit_search.setFixedWidth(320)
        self.audit_search.textChanged.connect(self.refresh_audit_view)
        top.addWidget(self.audit_search)

        btn_ref = QPushButton("Aktualisieren")
        btn_ref.setObjectName("SecondaryBtn")
        btn_ref.clicked.connect(self.refresh_audit_view)
        top.addWidget(btn_ref)
        layout.addLayout(top)

        self.audit_table = QTableWidget(0, 5)
        self.audit_table.setHorizontalHeaderLabels(["Zeitpunkt", "Benutzer", "Aktion", "Betroffener Datensatz", "Details (Vorher -> Nachher)"])
        self.audit_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.audit_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.audit_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.audit_table.verticalHeader().setVisible(False)
        layout.addWidget(self.audit_table, 1)
        return page

    def refresh_audit_view(self) -> None:
        logs = self.repo.list_audit_logs(limit=500, search=self.audit_search.text())
        self.audit_table.setRowCount(len(logs))
        for r, lg in enumerate(logs):
            self.audit_table.setItem(r, 0, QTableWidgetItem(lg["timestamp"]))
            self.audit_table.setItem(r, 1, QTableWidgetItem(lg["username"]))
            self.audit_table.setItem(r, 2, QTableWidgetItem(AUDIT_ACTION_LABELS.get(lg["action"], lg["action"])))
            self.audit_table.setItem(r, 3, QTableWidgetItem(lg["target_label"]))
            self.audit_table.setItem(r, 4, QTableWidgetItem(lg["diff_summary"]))
            if "in klärung" in f"{lg['target_label']} {lg['diff_summary']}".lower():
                for c_i in range(5):
                    cell_it = self.audit_table.item(r, c_i)
                    if cell_it:
                        cell_it.setBackground(QColor("#7F1D1D"))
                        cell_it.setForeground(QColor("#FFFFFF"))
        self._apply_saved_header_state("audit_table", self.audit_table.horizontalHeader())

    # ---------------- SEITE 4: BENUTZERVERWALTUNG ----------------

    def _build_users_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("Benutzerverwaltung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(title)
        top.addStretch()

        btn_add = QPushButton("+ Neuen Benutzer anlegen")
        btn_add.setObjectName("PrimaryBtn")
        btn_add.clicked.connect(self._user_add)
        top.addWidget(btn_add)

        btn_pw = QPushButton("Passwort zurücksetzen")
        btn_pw.setObjectName("SecondaryBtn")
        btn_pw.clicked.connect(self._user_reset_pw)
        top.addWidget(btn_pw)

        btn_del = QPushButton("Benutzer löschen")
        btn_del.setObjectName("DangerBtn")
        btn_del.clicked.connect(self._user_delete)
        top.addWidget(btn_del)

        layout.addLayout(top)

        self.users_table = QTableWidget(0, 5)
        self.users_table.setHorizontalHeaderLabels(["Benutzername", "Anzeigename", "Rolle", "Status", "Angelegt am"])
        self.users_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.users_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.users_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.users_table.verticalHeader().setVisible(False)
        layout.addWidget(self.users_table, 1)
        return page

    def refresh_users_view(self) -> None:
        users = self.repo.list_users()
        self.users_table.setRowCount(len(users))
        for r, u in enumerate(users):
            u_item = QTableWidgetItem(u["username"])
            u_item.setData(Qt.UserRole, u)
            self.users_table.setItem(r, 0, u_item)
            self.users_table.setItem(r, 1, QTableWidgetItem(u["display_name"]))
            self.users_table.setItem(r, 2, QTableWidgetItem(ROLE_LABELS.get(u["role"], u["role"])))
            self.users_table.setItem(r, 3, QTableWidgetItem("Aktiv" if u["is_active"] else "Inaktiv"))
            self.users_table.setItem(r, 4, QTableWidgetItem(u["created_at"]))
        self._apply_saved_header_state("users_table", self.users_table.horizontalHeader())

    def _user_add(self) -> None:
        admin = self.auth.require_auth(self, "Benutzer anlegen darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        uname, ok = QInputDialog.getText(self, "Neuer Benutzer", "Benutzername (Kürzel/Login):")
        if not ok or not uname.strip():
            return
        dname, ok = QInputDialog.getText(self, "Neuer Benutzer", "Anzeigename:", text=uname.strip())
        if not ok:
            return
        role_lbl, ok = QInputDialog.getItem(self, "Rolle wählen", "Rolle:", ["Bediener", "Abteilungsleiter", "Administrator"], 0, False)
        if not ok:
            return
        pw, ok = QInputDialog.getText(self, "Passwort", "Initiales Passwort:", QLineEdit.Password)
        if not ok or not pw:
            return
        role_key = {"Administrator": "admin", "Abteilungsleiter": "dept_lead", "Bediener": "operator"}[role_lbl]
        assigned_depts: List[str] = []
        if role_key == "dept_lead":
            depts_txt, ok_d = QInputDialog.getText(
                self,
                "Zugeordnete Bereiche",
                "Bereiche für Abteilungsleiter (kommagetrennt, z. B. GWT Chemnitz, GBA Chemnitz):",
                text=", ".join(self.repo.get_department_names()[:1]),
            )
            if ok_d:
                assigned_depts = [x.strip() for x in depts_txt.split(",") if x.strip()]
        _, msg = self.repo.create_user(admin["username"], uname, dname, role_key, pw, assigned_departments=assigned_depts)
        self.refresh_users_view()
        QMessageBox.information(self, "Benutzerverwaltung", msg)

    def _user_reset_pw(self) -> None:
        row = self.users_table.currentRow()
        if row < 0:
            return
        target = self.users_table.item(row, 0).data(Qt.UserRole)
        admin = self.auth.require_auth(self, "Passwort zurücksetzen darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        pw, ok = QInputDialog.getText(self, "Passwort zurücksetzen", f"Neues Passwort für '{target['username']}':", QLineEdit.Password)
        if not ok or not pw:
            return
        _, msg = self.repo.reset_user_password(admin["username"], target["id"], pw)
        QMessageBox.information(self, "Benutzerverwaltung", msg)

    def _user_delete(self) -> None:
        row = self.users_table.currentRow()
        if row < 0:
            return
        target = self.users_table.item(row, 0).data(Qt.UserRole)
        admin = self.auth.require_auth(self, "Benutzer löschen darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        if QMessageBox.question(self, "Benutzer löschen", f"Benutzer '{target['username']}' wirklich endgültig löschen?") == QMessageBox.Yes:
            _, msg = self.repo.delete_user(admin["username"], target["id"])
            self.refresh_users_view()
            QMessageBox.information(self, "Benutzerverwaltung", msg)

    # ---------------- SEITE 5: EINSTELLUNGEN, BRANDING, AUTOPAUSE, BACKUP & POSTGRESQL ----------------

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(9)

        top = QHBoxLayout()
        title = QLabel("Einstellungen, Speicherort, Bereiche & Standorte")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(title)
        top.addStretch()

        btn_pg = QPushButton("PostgreSQL Migration")
        btn_pg.setObjectName("SecondaryBtn")
        btn_pg.clicked.connect(self._settings_open_pg_migration)
        top.addWidget(btn_pg)

        btn_backup = QPushButton("Datenbank sichern")
        btn_backup.setObjectName("PrimaryBtn")
        btn_backup.clicked.connect(self._settings_backup_db)
        top.addWidget(btn_backup)
        layout.addLayout(top)

        path_box = QHBoxLayout()
        path_box.addWidget(QLabel("Datenordner (Laufwerk / UNC):"))
        self.db_dir_input = QLineEdit()
        path_box.addWidget(self.db_dir_input, 1)

        btn_browse_dir = QPushButton("Ordner wählen...")
        btn_browse_dir.setObjectName("SecondaryBtn")
        btn_browse_dir.clicked.connect(self._settings_browse_db_dir)
        path_box.addWidget(btn_browse_dir)

        btn_save_dir = QPushButton("Pfad übernehmen")
        btn_save_dir.setObjectName("SecondaryBtn")
        btn_save_dir.clicked.connect(self._settings_save_db_dir)
        path_box.addWidget(btn_save_dir)
        layout.addLayout(path_box)

        self.active_db_lbl = QLabel()
        self.active_db_lbl.setStyleSheet("font-size: 12px; color: #475569;")
        layout.addWidget(self.active_db_lbl)

        title_box = QHBoxLayout()
        title_box.addWidget(QLabel("Firmenname / Titel:"))
        self.title_input = QLineEdit()
        self.title_input.setFixedWidth(250)
        title_box.addWidget(self.title_input)

        btn_save_title = QPushButton("Titel speichern")
        btn_save_title.setObjectName("SecondaryBtn")
        btn_save_title.clicked.connect(self._settings_save_title)
        title_box.addWidget(btn_save_title)

        btn_logo = QPushButton("Logo wählen...")
        btn_logo.setObjectName("SecondaryBtn")
        btn_logo.clicked.connect(self._settings_choose_logo)
        title_box.addWidget(btn_logo)

        btn_logo_rm = QPushButton("Logo entfernen")
        btn_logo_rm.setObjectName("SecondaryBtn")
        btn_logo_rm.clicked.connect(self._settings_remove_logo)
        title_box.addWidget(btn_logo_rm)
        title_box.addStretch()
        layout.addLayout(title_box)

        # Autopause (>6h / >9h) & Backup-Aufbewahrung (14d / 8w / 6-12m)
        rules_box = QHBoxLayout()
        self.ap_enabled_chk = QCheckBox("Autopause aktiv")
        rules_box.addWidget(self.ap_enabled_chk)
        rules_box.addWidget(QLabel(">6h Pause:"))
        self.ap_6h_spin = QSpinBox()
        self.ap_6h_spin.setRange(0, 180)
        self.ap_6h_spin.setSuffix(" Min")
        rules_box.addWidget(self.ap_6h_spin)
        rules_box.addWidget(QLabel(">9h Pause:"))
        self.ap_9h_spin = QSpinBox()
        self.ap_9h_spin.setRange(0, 180)
        self.ap_9h_spin.setSuffix(" Min")
        rules_box.addWidget(self.ap_9h_spin)

        rules_box.addWidget(QLabel("  Backup-Monate (6–12):"))
        self.bk_months_spin = QSpinBox()
        self.bk_months_spin.setRange(6, 12)
        self.bk_months_spin.setSuffix(" Mon.")
        rules_box.addWidget(self.bk_months_spin)

        btn_save_rules = QPushButton("Regeln speichern")
        btn_save_rules.setObjectName("SecondaryBtn")
        btn_save_rules.clicked.connect(self._settings_save_rules)
        rules_box.addWidget(btn_save_rules)
        rules_box.addStretch()
        layout.addLayout(rules_box)

        loc_head = QHBoxLayout()
        loc_head.addWidget(QLabel("Standorte & Bundesland (für gesetzliche Feiertage):"))
        loc_head.addStretch()
        for lbl, slot, obj in [("+ Standort", self._settings_add_loc, "PrimaryBtn"), ("Bearbeiten", self._settings_edit_loc, "SecondaryBtn"), ("Löschen", self._settings_delete_loc, "DangerBtn")]:
            b = QPushButton(lbl)
            b.setObjectName(obj)
            b.clicked.connect(slot)
            loc_head.addWidget(b)
        layout.addLayout(loc_head)

        self.loc_table = QTableWidget(0, 3)
        self.loc_table.setHorizontalHeaderLabels(["Standort", "Bundesland (Feiertage)", "Reihenfolge"])
        self.loc_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.loc_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.loc_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.loc_table.verticalHeader().setVisible(False)
        self.loc_table.setMaximumHeight(135)
        layout.addWidget(self.loc_table)

        dep_head = QHBoxLayout()
        dep_head.addWidget(QLabel("Bereiche / Mitarbeiter-Arten:"))
        dep_head.addStretch()
        for lbl, slot, obj in [("+ Neuer Bereich", self._settings_add_dept, "PrimaryBtn"), ("Umbenennen", self._settings_rename_dept, "SecondaryBtn"), ("Löschen", self._settings_delete_dept, "DangerBtn")]:
            b = QPushButton(lbl)
            b.setObjectName(obj)
            b.clicked.connect(slot)
            dep_head.addWidget(b)
        layout.addLayout(dep_head)

        self.dept_table = QTableWidget(0, 4)
        self.dept_table.setHorizontalHeaderLabels(["Bereich / Mitarbeiter-Art", "Standort", "Bundesland (Feiertage)", "Reihenfolge"])
        self.dept_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.dept_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.dept_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.dept_table.verticalHeader().setVisible(False)
        self.dept_table.doubleClicked.connect(self._settings_rename_dept)
        layout.addWidget(self.dept_table, 1)
        return page

    def refresh_settings_view(self) -> None:
        cfg = load_path_config()
        self.db_dir_input.setText(cfg["data_dir"])
        self.active_db_lbl.setText(f"Aktive Datenbank: {self.repo.db_path}")
        self.title_input.setText(self.repo.get_app_title())

        ap = self.repo.get_autopause_rules()
        self.ap_enabled_chk.setChecked(bool(ap.get("enabled", True)))
        self.ap_6h_spin.setValue(int(ap.get("over_6h_pause_min", 30)))
        self.ap_9h_spin.setValue(int(ap.get("over_9h_pause_min", 45)))
        pol = self.repo.get_backup_policy()
        self.bk_months_spin.setValue(int(pol.get("monthly_keep", 6)))

        locs = self.repo.list_locations()
        self.loc_table.setRowCount(len(locs))
        for r, lc in enumerate(locs):
            it = QTableWidgetItem(lc["name"])
            it.setData(Qt.UserRole, lc)
            self.loc_table.setItem(r, 0, it)
            self.loc_table.setItem(r, 1, QTableWidgetItem(lc["bundesland"]))
            self.loc_table.setItem(r, 2, QTableWidgetItem(str(lc["sort_order"])))
        self._apply_saved_header_state("loc_table", self.loc_table.horizontalHeader())

        depts = self.repo.list_departments()
        self.dept_table.setRowCount(len(depts))
        for r, d in enumerate(depts):
            item = QTableWidgetItem(d["name"])
            item.setData(Qt.UserRole, d)
            loc_name = (d.get("location_name") or "Chemnitz").strip()
            self.dept_table.setItem(r, 0, item)
            self.dept_table.setItem(r, 1, QTableWidgetItem(loc_name))
            self.dept_table.setItem(r, 2, QTableWidgetItem(self.repo.get_state_for_location(loc_name)))
            self.dept_table.setItem(r, 3, QTableWidgetItem(str(d["sort_order"])))
        self._apply_saved_header_state("dept_table", self.dept_table.horizontalHeader())

    def _settings_open_pg_migration(self) -> None:
        admin = self.auth.require_auth(self, "Die PostgreSQL-Migration erfordert Administrator-Rechte.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        dlg = PostgresMigrationDialog(self.repo.db_path, admin["username"], parent=self)
        dlg.exec()
        if dlg.migration_succeeded:
            self.repo.log_external_action(admin["username"], "PG_MIGRATION", "database", "PostgreSQL", dlg.last_summary)

    def _settings_choose_logo(self) -> None:
        admin = self.auth.require_auth(self, "Das Ändern des Firmenlogos erfordert Administrator-Rechte.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        img_path, _ = QFileDialog.getOpenFileName(self, "Firmenlogo auswählen", "", "Bilder (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not img_path:
            return
        ok, msg = self.repo.set_logo_path(admin["username"], img_path)
        self._refresh_branding()
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Logo", msg)

    def _settings_remove_logo(self) -> None:
        admin = self.auth.require_auth(self, "Das Entfernen des Firmenlogos erfordert Administrator-Rechte.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        self.repo.clear_logo_path(admin["username"])
        self._refresh_branding()

    def _settings_save_rules(self) -> None:
        admin = self.auth.require_auth(self, "Autopause- und Backup-Regeln dürfen nur durch einen Administrator geändert werden.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        self.repo.set_autopause_rules(admin["username"], {
            "enabled": self.ap_enabled_chk.isChecked(),
            "over_6h_pause_min": self.ap_6h_spin.value(),
            "over_9h_pause_min": self.ap_9h_spin.value(),
        })
        pol = self.repo.get_backup_policy()
        pol["monthly_keep"] = self.bk_months_spin.value()
        self.repo.set_backup_policy(admin["username"], pol)
        QMessageBox.information(self, "Gespeichert", "Autopause- und Backup-Regeln wurden gespeichert.")

    def _settings_add_loc(self) -> None:
        admin = self.auth.require_auth(self, "Standorte anlegen darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        name, ok = QInputDialog.getText(self, "Neuer Standort", "Name des Standorts:")
        if not ok or not name.strip():
            return
        bl, ok = QInputDialog.getItem(self, "Bundesland wählen", "Bundesland für Feiertage:", GERMAN_STATES, 13, False)
        if not ok:
            return
        _, msg = self.repo.create_location(admin["username"], name, bl)
        self.refresh_settings_view()
        QMessageBox.information(self, "Standorte", msg)

    def _settings_edit_loc(self) -> None:
        row = self.loc_table.currentRow()
        if row < 0:
            return
        lc = self.loc_table.item(row, 0).data(Qt.UserRole)
        admin = self.auth.require_auth(self, "Standorte bearbeiten darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        new_name, ok = QInputDialog.getText(self, "Standort bearbeiten", "Name des Standorts:", text=lc["name"])
        if not ok or not new_name.strip():
            return
        idx = GERMAN_STATES.index(lc["bundesland"]) if lc["bundesland"] in GERMAN_STATES else 0
        new_bl, ok = QInputDialog.getItem(self, "Bundesland wählen", "Bundesland:", GERMAN_STATES, idx, False)
        if not ok:
            return
        _, msg = self.repo.update_location(admin["username"], lc["id"], new_name, new_bl)
        self.refresh_settings_view()
        QMessageBox.information(self, "Standorte", msg)

    def _settings_delete_loc(self) -> None:
        row = self.loc_table.currentRow()
        if row < 0:
            return
        lc = self.loc_table.item(row, 0).data(Qt.UserRole)
        admin = self.auth.require_auth(self, "Standorte löschen darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        if QMessageBox.question(self, "Standort löschen", f"Standort '{lc['name']}' wirklich löschen?") == QMessageBox.Yes:
            _, msg = self.repo.delete_location(admin["username"], lc["id"])
            self.refresh_settings_view()
            QMessageBox.information(self, "Standorte", msg)

    def _settings_browse_db_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Zentralen Datenordner wählen", self.db_dir_input.text() or "")
        if chosen:
            self.db_dir_input.setText(chosen)

    def _settings_save_db_dir(self) -> None:
        new_dir = self.db_dir_input.text().strip()
        if not new_dir:
            return
        admin = self.auth.require_auth(self, "Das Ändern des Datenbankpfads erfordert Administrator-Rechte.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        old_db_path = self.repo.db_path
        cfg = load_path_config()
        target_db_path = os.path.join(new_dir, cfg["db_filename"])
        try:
            os.makedirs(new_dir, exist_ok=True)
            probe_file = os.path.join(new_dir, ".write_test.tmp")
            with open(probe_file, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe_file)
        except Exception as exc:
            QMessageBox.critical(self, "Pfad nicht beschreibbar", str(exc))
            return
        if os.path.abspath(old_db_path) != os.path.abspath(target_db_path) and os.path.exists(old_db_path) and not os.path.exists(target_db_path):
            if QMessageBox.question(self, "Bestehende Datenbank kopieren?", "Bisherige Datenbank in den neuen Ordner kopieren?") == QMessageBox.Yes:
                shutil.copy2(old_db_path, target_db_path)
        save_path_config(new_dir, cfg["db_filename"])
        self.repo = DatabaseRepository(db_path=target_db_path)
        self.auth.repo = self.repo
        self.repo.log_external_action(admin["username"], "DB_PATH_CHANGE", "database", target_db_path, f"Datenbankpfad geändert auf: {target_db_path}")
        self._refresh_branding()
        self.refresh_settings_view()
        QMessageBox.information(self, "Datenbankpfad gespeichert", f"Aktive Datenbank jetzt:\n{target_db_path}")

    def _settings_backup_db(self) -> None:
        user = self.auth.require_auth(self, "Für eine Datenbank-Sicherung bitte kurz anmelden.", require_admin=False)
        self._update_session_badge()
        if not user:
            return
        default_name = f"zeiterfassung_backup_{datetime.now().strftime('%Y-%m-%d_%H%M')}.db"
        path, _ = QFileDialog.getSaveFileName(self, "Datenbank-Backup speichern", default_name, "SQLite Datenbank (*.db)")
        if not path:
            return
        _, msg = self.repo.backup_database(user["username"], path)
        QMessageBox.information(self, "Datenbank-Backup", msg)

    def _settings_save_title(self) -> None:
        admin = self.auth.require_auth(self, "Das Ändern des App-Titels erfordert Administrator-Rechte.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        _, msg = self.repo.set_app_title(admin["username"], self.title_input.text())
        self._refresh_branding()
        QMessageBox.information(self, "Einstellungen", msg)

    def _settings_add_dept(self) -> None:
        admin = self.auth.require_auth(self, "Neue Bereiche dürfen nur durch einen Administrator angelegt werden.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        name, ok = QInputDialog.getText(self, "Neuer Bereich", "Name des neuen Bereichs:")
        if not ok or not name.strip():
            return
        locs = self.repo.get_location_names()
        loc_name, ok = QInputDialog.getItem(self, "Standort zuordnen", "Standort:", locs, 0, False)
        if not ok:
            return
        _, msg = self.repo.create_department(admin["username"], name, location_name=loc_name)
        self.refresh_settings_view()
        QMessageBox.information(self, "Bereiche", msg)

    def _settings_rename_dept(self) -> None:
        row = self.dept_table.currentRow()
        if row < 0:
            return
        dept = self.dept_table.item(row, 0).data(Qt.UserRole)
        admin = self.auth.require_auth(self, "Bereiche bearbeiten darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        new_name, ok = QInputDialog.getText(self, "Bereich bearbeiten", "Name:", text=dept["name"])
        if not ok or not new_name.strip():
            return
        locs = self.repo.get_location_names()
        cur_loc = (dept.get("location_name") or "Chemnitz").strip()
        idx = locs.index(cur_loc) if cur_loc in locs else 0
        new_loc, ok = QInputDialog.getItem(self, "Standort zuordnen", "Standort:", locs, idx, False)
        if not ok:
            return
        _, msg = self.repo.rename_department(admin["username"], dept["id"], new_name, new_location_name=new_loc)
        self.refresh_settings_view()
        QMessageBox.information(self, "Bereiche", msg)

    def _settings_delete_dept(self) -> None:
        row = self.dept_table.currentRow()
        if row < 0:
            return
        dept = self.dept_table.item(row, 0).data(Qt.UserRole)
        admin = self.auth.require_auth(self, "Bereiche löschen darf nur ein Administrator.", require_admin=True)
        self._update_session_badge()
        if not admin:
            return
        if QMessageBox.question(self, "Bereich löschen", f"Bereich '{dept['name']}' wirklich löschen?") == QMessageBox.Yes:
            _, msg = self.repo.delete_department(admin["username"], dept["id"])
            self.refresh_settings_view()
            QMessageBox.information(self, "Bereiche", msg)
