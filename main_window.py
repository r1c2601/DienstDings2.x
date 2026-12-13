import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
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
    get_default_backup_dir,
    get_default_exports_dir,
    load_header_config,
    load_table_layout_config,
    reset_header_config,
    save_header_config,
    save_table_layout_config,
)
from core_v2 import StempeldingsV2Kernel
from database import DatabaseRepository, format_hours_signed, format_minutes_as_hours
from sound_util import play_scan_sound
from ui_dialogs import (
    AuthSessionManager,
    BulkAbsenceDialog,
    BulkClockOutDialog,
    BulkEmployeeEditDialog,
    BulkShiftDialog,
    CsvExportComposerDialog,
    EditEntryDialog,
    EmployeeDialog,
)
from ui_handover_v2 import HandoverModuleWidget
from ui_v2_modules import (
    CompatibilityMatrixTabWidget,
    EmployeeMatrixTabWidget,
    FleetManagerWidget,
    KeyManagementWidget,
    PlanningV2WorkbenchWidget,
    PlanningWidget,
    TourPlanningWidget,
)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.repo = DatabaseRepository()
        self.auth = AuthSessionManager(self.repo)
        self._run_startup_v2_db_check()
        self.repo.run_tiered_background_backup("system")

        self.resize(1460, 920)
        self.setWindowTitle(f"{self.repo.get_app_title()} ({APP_VERSION})")

        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QHBoxLayout(root)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setFixedWidth(245)
        sidebar.setStyleSheet("background-color: #F1F5F9; border-right: 1px solid #CBD5E1;")
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(12, 16, 12, 14)
        sb_layout.setSpacing(6)

        self.logo_lbl = QLabel()
        self.logo_lbl.setAlignment(Qt.AlignCenter)
        sb_layout.addWidget(self.logo_lbl)

        self.brand_lbl = QLabel(f"{self.repo.get_app_title()}")
        self.brand_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #1E3A8A; padding: 4px;")
        self.brand_lbl.setAlignment(Qt.AlignCenter)
        sb_layout.addWidget(self.brand_lbl)

        ver_lbl = QLabel(APP_VERSION)
        ver_lbl.setStyleSheet("font-size: 11px; color: #64748B;")
        ver_lbl.setAlignment(Qt.AlignCenter)
        sb_layout.addWidget(ver_lbl)

        self.loc_filter_cb = QComboBox()
        self.loc_filter_cb.addItem("Alle")
        self.loc_filter_cb.addItems(self.repo.get_location_names())
        self.loc_filter_cb.currentTextChanged.connect(self._refresh_all)
        sb_layout.addWidget(QLabel("Standortfilter:"))
        sb_layout.addWidget(self.loc_filter_cb)

        self.stack = QStackedWidget()
        self.planning_widget = PlanningWidget(
            on_auto_propose_cb=self._on_auto_propose_plan,
            on_manual_assign_cb=self._on_manual_assign_plan,
            on_move_entry_cb=self._on_move_plan_entry,
            on_delete_entry_cb=self._on_delete_plan_entry,
            on_filter_changed_cb=self._load_planning_table,
        )
        self.planning_v2 = PlanningV2WorkbenchWidget(
            self.repo, self._actor, self._cur_loc, self._ensure_unlocked, self._load_audit_table
        )
        self.stack.addWidget(self.planning_v2)                     # 0: Dienst-/Urlaubsplanung
        self.tour_widget = TourPlanningWidget(
            on_save_tour_cb=self._on_save_tour,
            on_delete_tour_cb=self._on_delete_tour,
        )
        self.stack.addWidget(self.tour_widget)                     # 1: Tourenplanung
        self.fleet_widget = FleetManagerWidget(
            on_save_vehicle_cb=self._on_save_vehicle,
            on_delete_vehicle_cb=self._on_delete_vehicle,
            on_save_expense_cb=self._on_save_expense,
        )
        self.stack.addWidget(self.fleet_widget)                    # 2: Fuhrparkverwaltung
        self.stack.addWidget(self._build_time_tracking_tabs())     # 3: Zeiterfassung (Tabs: Tageserfassung & Monatsübersicht)
        self.handover_widget = HandoverModuleWidget(app_title=self.repo.get_app_title())
        self.handover_widget.on_book_cb = self._on_book_key_movement
        self.stack.addWidget(self.handover_widget)                 # 4: Ausgabe / Rücknahme
        self.keys_widget = KeyManagementWidget(
            on_save_key_cb=self._on_save_key,
            on_delete_key_cb=self._on_delete_key,
        )
        self.stack.addWidget(self.keys_widget)                     # 5: Schlüsselverwaltung
        self.stack.addWidget(self._build_employees_tabs())         # 6: Personalstammdaten (Tabs: Stammdaten & Einsatzmatrix)
        self.stack.addWidget(self._build_settings_tabs())          # 7: Einstellungen (inkl. Bereiche & Standorte)
        self.stack.addWidget(self._build_audit_page())             # 8: Änderungsprotokoll

        item_lbl = self.repo.get_item_module_label()
        self.keys_widget.set_module_label(item_lbl)
        nav_items = [
            ("Dienst- / Urlaubsplanung", 0),
            ("Tourenplanung", 1),
            ("Fuhrparkverwaltung", 2),
            ("Zeiterfassung", 3),
            ("Ausgabe / Rücknahme", 4),
            (item_lbl, 5),
            ("Personalstammdaten", 6),
            ("Einstellungen", 7),
            ("Änderungsprotokoll", 8),
        ]
        self._nav_buttons: Dict[int, QPushButton] = {}
        for text, idx in nav_items:
            btn = QPushButton(text)
            btn.clicked.connect(lambda checked=False, i=idx: self._switch_page(i))
            sb_layout.addWidget(btn)
            self._nav_buttons[idx] = btn

        sb_layout.addStretch()
        self.session_lbl = QLabel("Status: Gesperrt / Abgemeldet")
        self.session_lbl.setStyleSheet("font-size: 11px; color: #334155; font-weight: 600;")
        sb_layout.addWidget(self.session_lbl)

        self.btn_auth = QPushButton("Sperren / Anmelden")
        self.btn_auth.clicked.connect(self._toggle_auth)
        sb_layout.addWidget(self.btn_auth)

        main_layout.addWidget(sidebar)
        main_layout.addWidget(self.stack, 1)

        if self.repo.startup_warning:
            QMessageBox.warning(self, "Datenbank-Hinweis", self.repo.startup_warning)

        self._apply_branding()
        self._refresh_all()

    def _run_startup_v2_db_check(self) -> None:
        kernel = StempeldingsV2Kernel(self.repo.db_path)
        status = kernel.inspect_migration_status()
        if status.get("is_fresh_db"):
            kernel.apply_v2_schema_and_backfill("system")
            return
        if not status.get("needs_migration"):
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Datenbank-Aktualisierung")
        msg_body = (
            "Für den Start mit dem erweiterten Schema stehen Datenbank-Anpassungen an:\n\n"
            f"• {status.get('summary')}\n\n"
            "Empfohlen: Zuerst ein Backup anlegen und danach migrieren."
        )
        box.setText(msg_body)
        btn_bm = box.addButton("Backup erstellen & aktualisieren", QMessageBox.AcceptRole)
        box.addButton("Ohne neues Backup fortfahren", QMessageBox.ActionRole)
        btn_cancel = box.addButton("Abbrechen", QMessageBox.RejectRole)
        box.setDefaultButton(btn_bm)
        box.exec()

        if box.clickedButton() == btn_cancel:
            raise SystemExit(0)
        if box.clickedButton() == btn_bm:
            ok_b, b_res = kernel.create_pre_migration_backup(get_default_backup_dir())
            if not ok_b:
                QMessageBox.critical(self, "Backup fehlgeschlagen", b_res)
                raise SystemExit(1)
        ok_m, m_msg = kernel.apply_v2_schema_and_backfill("system")
        if not ok_m:
            QMessageBox.critical(self, "Migration fehlgeschlagen", m_msg)
            raise SystemExit(1)

    def _apply_branding(self) -> None:
        title = self.repo.get_app_title()
        self.setWindowTitle(f"{title} ({APP_VERSION})")
        self.brand_lbl.setText(title)
        self.handover_widget.app_title = title
        lp = self.repo.get_logo_path()
        if lp and os.path.exists(lp):
            pm = QPixmap(lp)
            if not pm.isNull():
                self.logo_lbl.setPixmap(pm.scaledToWidth(150, Qt.SmoothTransformation))
                self.logo_lbl.show()
                return
        self.logo_lbl.clear()
        self.logo_lbl.hide()

    def _toggle_auth(self) -> None:
        if self.auth.is_valid():
            self.auth.logout()
            self.session_lbl.setText("Status: Gesperrt / Abgemeldet")
        else:
            u = self.auth.require_auth(self, "Anmeldung für Bearbeitungen, Stornos und Exports.")
            if u:
                self.session_lbl.setText(f"Status: Aktiv ({u['username']} · {ROLE_LABELS.get(u['role'], u['role'])})")

    def _switch_page(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self._refresh_all()

    def _cur_loc(self) -> str:
        return self.loc_filter_cb.currentText()

    def _actor(self) -> str:
        return self.auth.current_user["username"] if self.auth.current_user else "operator"

    def _refresh_all(self) -> None:
        if self.auth.is_valid():
            u = self.auth.current_user
            self.session_lbl.setText(f"Status: Aktiv ({u['username']} · {ROLE_LABELS.get(u['role'], u['role'])})")
        else:
            self.session_lbl.setText("Status: Gesperrt / Abgemeldet")
        self._load_daily_table()
        self._load_month_table()
        self._load_employees_table()
        self._load_matrix_tab()
        self._load_compat_tab()
        self._load_planning_table()
        self._load_tours_widget()
        self._load_fleet_widget()
        self._load_keys_widget()
        self._load_areas_lists()
        self._load_settings_form()
        self._load_audit_table()

    def _build_time_tracking_tabs(self) -> QWidget:
        tabs = QTabWidget()
        tabs.addTab(self._build_daily_page(), "Tageserfassung")
        tabs.addTab(self._build_month_page(), "Monatsübersicht")
        return tabs

    def _build_employees_tabs(self) -> QWidget:
        tabs = QTabWidget()
        tabs.addTab(self._build_employees_page(), "Personalstammdaten")
        self.matrix_tab = EmployeeMatrixTabWidget(on_save_cb=self._on_save_matrix_row)
        tabs.addTab(self.matrix_tab, "Einsatzmatrix")
        self.compat_tab = CompatibilityMatrixTabWidget(on_save_cell_cb=self._on_save_compat_cell)
        tabs.addTab(self.compat_tab, "Kompatibilitätsmatrix")
        return tabs

    def _build_settings_tabs(self) -> QWidget:
        tabs = QTabWidget()
        tabs.addTab(self._build_settings_page(), "Allgemein & Backup")
        tabs.addTab(self._build_areas_page(), "Bereiche & Standorte")
        tabs.addTab(self._build_item_settings_page(), "Itemverwaltung")
        return tabs

    def _build_item_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        lbl = QLabel("Itemverwaltung – Menübezeichnung anpassen")
        lbl.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(lbl)

        hint = QLabel(
            "Hier kann der Menüpunkt 'Schlüsselverwaltung' frei umbenannt werden "
            "(z. B. Schlüsselverwaltung, Waffen- & Geräteverwaltung, PSA-Ausgabe, Itemverwaltung)."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(hint)

        form = QFormLayout()
        self.item_label_edit = QLineEdit(self.repo.get_item_module_label())
        self.item_label_edit.setPlaceholderText("z. B. Schlüsselverwaltung")
        form.addRow("Anzeigename im Menü & Titel:", self.item_label_edit)
        layout.addLayout(form)

        btn_save_item = QPushButton("Bezeichnung übernehmen")
        btn_save_item.clicked.connect(self._save_item_module_label)
        layout.addWidget(btn_save_item, 0, Qt.AlignLeft)
        layout.addStretch()
        return page

    def _save_item_module_label(self) -> None:
        ok, msg = self.repo.set_item_module_label(self._actor(), self.item_label_edit.text())
        if ok:
            new_lbl = self.repo.get_item_module_label()
            if 5 in self._nav_buttons:
                self._nav_buttons[5].setText(new_lbl)
            self.keys_widget.set_module_label(new_lbl)
            self._load_audit_table()
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Itemverwaltung", msg)

    # --- Fahrzeuge / Touren / Schlüssel ---
    def _load_fleet_widget(self) -> None:
        if hasattr(self, "fleet_widget"):
            self.fleet_widget.load_data(self.repo.list_vehicles(), self.repo.list_vehicle_expenses())

    def _on_save_vehicle(self, data: Dict[str, Any], vid: Optional[int]) -> None:
        ok, msg = self.repo.create_or_update_vehicle(self._actor(), data, vehicle_id=vid)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Fuhrpark", msg)
        if ok:
            self.fleet_widget.clear_vehicle_form()
            self._refresh_all()

    def _on_delete_vehicle(self, vid: int) -> None:
        if QMessageBox.question(self, "Fahrzeug löschen", "Ausgewähltes Fahrzeug wirklich löschen?") == QMessageBox.Yes:
            ok, msg = self.repo.delete_vehicle(self._actor(), vid)
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Fuhrpark", msg)
            self._refresh_all()

    def _on_save_expense(self, data: Dict[str, Any]) -> None:
        ok, msg = self.repo.record_vehicle_expense(self._actor(), data)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Beleg übernehmen", msg)
        if ok:
            self._refresh_all()

    def _load_tours_widget(self) -> None:
        if hasattr(self, "tour_widget"):
            self.tour_widget.load_tours(self.repo.list_tours())

    def _on_save_tour(self, data: Dict[str, Any], tid: Optional[int]) -> None:
        ok, msg = self.repo.create_or_update_tour(self._actor(), data, tour_id=tid)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Tourenplanung", msg)
        if ok:
            self.tour_widget.clear_form()
            self._refresh_all()

    def _on_delete_tour(self, tid: int) -> None:
        if QMessageBox.question(self, "Tour löschen", "Ausgewählte Tour wirklich löschen?") == QMessageBox.Yes:
            ok, msg = self.repo.delete_tour(self._actor(), tid)
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Tourenplanung", msg)
            self._refresh_all()

    def _load_keys_widget(self) -> None:
        if hasattr(self, "keys_widget"):
            ks = self.repo.list_keys()
            self.keys_widget.load_keys(ks)
            if hasattr(self, "handover_widget"):
                self.handover_widget.load_keys_and_history(ks, self.repo.list_key_movements())

    def _on_book_key_movement(self, key_id: int, action: str, emp_lbl: str, tour_ref: str, seal_code: str, note: str) -> None:
        if not self._ensure_unlocked():
            return
        ok, msg = self.repo.record_key_movement(self._actor(), key_id, action, emp_lbl, tour_ref, seal_code, note)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Ausgabe / Rücknahme", msg)
        if ok:
            self._refresh_all()

    def _on_save_key(self, data: Dict[str, Any], kid: Optional[int]) -> None:
        ok, msg = self.repo.create_or_update_key(self._actor(), data, key_id=kid)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Schlüsselverwaltung", msg)
        if ok:
            self.keys_widget.clear_form()
            self._refresh_all()

    def _on_delete_key(self, kid: int) -> None:
        if QMessageBox.question(self, "Schlüssel löschen", "Ausgewählten Schlüssel wirklich löschen?") == QMessageBox.Yes:
            ok, msg = self.repo.delete_key(self._actor(), kid)
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Schlüsselverwaltung", msg)
            self._refresh_all()

    # --- Tageserfassung & Monatsübersicht ---
    def _build_daily_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        top = QHBoxLayout()
        lbl = QLabel("Tageserfassung")
        lbl.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(lbl)

        self.daily_date = QDateEdit(QDate.currentDate())
        self.daily_date.setCalendarPopup(True)
        self.daily_date.dateChanged.connect(self._load_daily_table)
        top.addWidget(self.daily_date)

        btn_shift = QPushButton("Dienst eintragen")
        btn_shift.clicked.connect(self._on_bulk_shift)
        btn_out = QPushButton("Ausstempeln")
        btn_out.clicked.connect(self._on_bulk_clock_out)
        btn_abs = QPushButton("Abwesenheit")
        btn_abs.clicked.connect(self._on_bulk_absence)
        btn_csv = QPushButton("CSV-Export (Composer)")
        btn_csv.clicked.connect(self._on_export_csv)
        top.addWidget(btn_shift)
        top.addWidget(btn_out)
        top.addWidget(btn_abs)
        top.addWidget(btn_csv)
        layout.addLayout(top)

        self.qr_input = QLineEdit()
        self.qr_input.setPlaceholderText("Personalnummer / QR-Code scannen (30s Doppelbuchungssperre aktiv)...")
        self.qr_input.returnPressed.connect(self._on_qr_scan)
        layout.addWidget(self.qr_input)

        self.scan_feedback = QLabel("Bereit für Scan oder Auswahl in der Tabelle.")
        self.scan_feedback.setStyleSheet("font-weight: 600; color: #1E293B;")
        layout.addWidget(self.scan_feedback)

        self.daily_table = QTableWidget(0, 9)
        self.daily_table.setHorizontalHeaderLabels(["PNr", "Nachname", "Vorname", "Bereich", "Kommen", "Gehen", "Pause", "Netto", "Notiz"])
        self.daily_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.daily_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.daily_table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.daily_table.cellDoubleClicked.connect(lambda r, c: self._on_edit_selected_entry())
        layout.addWidget(self.daily_table, 1)

        act = QHBoxLayout()
        btn_edit = QPushButton("Ausgewählte Buchung korrigieren")
        btn_edit.clicked.connect(self._on_edit_selected_entry)
        btn_del = QPushButton("Ausgewählte Buchung löschen")
        btn_del.clicked.connect(self._on_delete_selected_entry)
        act.addWidget(btn_edit)
        act.addWidget(btn_del)
        act.addStretch()
        layout.addLayout(act)
        return page

    def _load_daily_table(self) -> None:
        if not hasattr(self, "daily_table"):
            return
        d_str = self.daily_date.date().toString("yyyy-MM-dd")
        entries = self.repo.list_day_entries(d_str, location_filter=self._cur_loc())
        self.daily_table.setRowCount(len(entries))
        for r_idx, e in enumerate(entries):
            vals = [
                str(e.get("pos_nr") or ""),
                str(e.get("nachname") or ""),
                str(e.get("vorname") or ""),
                str(e.get("bereich") or ""),
                str(e.get("kommen") or ""),
                str(e.get("gehen") or ""),
                f"{int(e.get('pause_min') or 0)} Min",
                str(e.get("absence_type") or format_minutes_as_hours(int(e.get("net_minutes") or 0))),
                str(e.get("note") or ""),
            ]
            is_clar = int(e.get("needs_clarification") or 0) == 1
            is_mod = int(e.get("is_modified") or 0) == 1
            for c_idx, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, e["id"])
                if is_clar:
                    it.setBackground(QColor("#7F1D1D"))
                    it.setForeground(QColor("#FFFFFF"))
                elif is_mod:
                    it.setBackground(QColor("#FEF08A"))
                self.daily_table.setItem(r_idx, c_idx, it)
        self.daily_table.resizeColumnsToContents()

    def _on_qr_scan(self) -> None:
        raw = self.qr_input.text().strip()
        self.qr_input.clear()
        if not raw:
            return
        st, msg = self.repo.scan_clock_toggle(raw, work_date=self.daily_date.date().toString("yyyy-MM-dd"))
        play_scan_sound(st)
        self.scan_feedback.setText(msg)
        self._load_daily_table()

    def _selected_employees_or_all(self) -> List[Dict[str, Any]]:
        rows = sorted({idx.row() for idx in self.daily_table.selectedIndexes()})
        all_emps = self.repo.list_employees(include_inactive=False, location_filter=self._cur_loc())
        if not rows:
            return all_emps
        selected_pnrs = set()
        for r in rows:
            it = self.daily_table.item(r, 0)
            if it:
                selected_pnrs.add(it.text().strip())
        matched = [e for e in all_emps if (e.get("pos_nr") or "").strip() in selected_pnrs]
        return matched if matched else all_emps

    def _on_bulk_shift(self) -> None:
        emps = self._selected_employees_or_all()
        if not emps:
            QMessageBox.information(self, "Hinweis", "Keine aktiven Mitarbeiter vorhanden.")
            return
        dlg = BulkShiftDialog(len(emps), self.repo.get_department_names(), default_bereich=emps[0].get("default_bereich") or "", parent=self)
        if dlg.exec() == BulkShiftDialog.Accepted:
            d_str = self.daily_date.date().toString("yyyy-MM-dd")
            for e in emps:
                self.repo.create_shift_entry(
                    self._actor(),
                    e["id"],
                    d_str,
                    dlg.bereich_cb.currentText(),
                    dlg.kommen_edit.text().strip(),
                    dlg.gehen_edit.text().strip(),
                    dlg.pause_spin.value(),
                    dlg.note_edit.text().strip(),
                )
            self._load_daily_table()

    def _on_bulk_clock_out(self) -> None:
        d_str = self.daily_date.date().toString("yyyy-MM-dd")
        open_entries = [x for x in self.repo.list_day_entries(d_str, location_filter=self._cur_loc()) if x.get("entry_type") == "SHIFT" and not (x.get("gehen") or "").strip()]
        if not open_entries:
            QMessageBox.information(self, "Hinweis", "Keine offenen Dienste an diesem Tag gefunden.")
            return
        dlg = BulkClockOutDialog(len(open_entries), datetime.now().strftime("%H:%M"), parent=self)
        if dlg.exec() == BulkClockOutDialog.Accepted:
            for oe in open_entries:
                self.repo.clock_out_shift_entry(self._actor(), oe["id"], dlg.gehen_edit.text().strip(), dlg.pause_spin.value())
            self._load_daily_table()

    def _on_bulk_absence(self) -> None:
        emps = self._selected_employees_or_all()
        if not emps:
            return
        dlg = BulkAbsenceDialog(len(emps), self.daily_date.date(), parent=self)
        if dlg.exec() == BulkAbsenceDialog.Accepted:
            for e in emps:
                self.repo.upsert_absence_range(
                    self._actor(),
                    e["id"],
                    dlg.date_from.date().toString("yyyy-MM-dd"),
                    dlg.date_to.date().toString("yyyy-MM-dd"),
                    dlg.type_cb.currentText(),
                    skip_weekends=dlg.skip_weekends_chk.isChecked(),
                    note=dlg.note_edit.text().strip(),
                )
            self._load_daily_table()

    def _on_edit_selected_entry(self) -> None:
        rows = sorted({idx.row() for idx in self.daily_table.selectedIndexes()})
        if not rows:
            return
        it = self.daily_table.item(rows[0], 0)
        entry_id = it.data(Qt.UserRole) if it else None
        if not entry_id:
            return
        d_str = self.daily_date.date().toString("yyyy-MM-dd")
        entry = next((x for x in self.repo.list_day_entries(d_str) if x["id"] == entry_id), None)
        if not entry:
            return
        dlg = EditEntryDialog(entry, self.repo.get_department_names(), parent=self)
        if dlg.exec() == EditEntryDialog.Accepted:
            self.repo.update_entry(
                self._actor(),
                entry_id,
                {
                    "entry_type": dlg.type_cb.currentData(),
                    "bereich": dlg.bereich_cb.currentText(),
                    "kommen": dlg.kommen_edit.text().strip(),
                    "gehen": dlg.gehen_edit.text().strip(),
                    "pause_min": dlg.pause_spin.value(),
                    "absence_type": dlg.absence_cb.currentText(),
                    "note": dlg.note_edit.text().strip(),
                    "clear_clarification": dlg.clear_clar_chk.isChecked(),
                },
            )
            self._load_daily_table()

    def _on_delete_selected_entry(self) -> None:
        rows = sorted({idx.row() for idx in self.daily_table.selectedIndexes()})
        if not rows:
            return
        it = self.daily_table.item(rows[0], 0)
        entry_id = it.data(Qt.UserRole) if it else None
        if not entry_id:
            return
        if QMessageBox.question(self, "Löschen", "Ausgewählte Buchung wirklich löschen?") == QMessageBox.Yes:
            self.repo.delete_entry(self._actor(), entry_id)
            self._load_daily_table()

    def _on_export_csv(self) -> None:
        dlg = CsvExportComposerDialog(self.repo, self._actor(), parent=self)
        if dlg.exec() == CsvExportComposerDialog.Accepted:
            tpl = dlg.current_template()
            exp_dir = get_default_exports_dir()
            os.makedirs(exp_dir, exist_ok=True)
            out_path, _ = QFileDialog.getSaveFileName(self, "CSV speichern", os.path.join(exp_dir, "export.csv"), "CSV (*.csv)")
            if out_path:
                ok, msg = self.repo.export_composer_csv(
                    out_path,
                    tpl,
                    work_date=self.daily_date.date().toString("yyyy-MM-dd"),
                    year=self.month_year.value(),
                    month=self.month_num.value(),
                    location_filter=self._cur_loc(),
                )
                (QMessageBox.information if ok else QMessageBox.warning)(self, "CSV-Export", msg)

    def _build_month_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        top = QHBoxLayout()
        lbl = QLabel("Monatsübersicht")
        lbl.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(lbl)
        self.month_year = QSpinBox()
        self.month_year.setRange(2020, 2099)
        self.month_year.setValue(datetime.now().year)
        self.month_year.valueChanged.connect(self._load_month_table)
        self.month_num = QSpinBox()
        self.month_num.setRange(1, 12)
        self.month_num.setValue(datetime.now().month)
        self.month_num.valueChanged.connect(self._load_month_table)
        top.addWidget(QLabel("Jahr:"))
        top.addWidget(self.month_year)
        top.addWidget(QLabel("Monat:"))
        top.addWidget(self.month_num)
        top.addStretch()
        layout.addLayout(top)

        self.month_table = QTableWidget(0, 5)
        self.month_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.month_table.setHorizontalHeaderLabels(["PNr", "Mitarbeiter", "Ist", "Soll", "Saldo"])
        layout.addWidget(self.month_table, 1)
        return page

    def _load_month_table(self) -> None:
        if not hasattr(self, "month_table"):
            return
        ov = self.repo.get_month_overview(self.month_year.value(), self.month_num.value(), location_filter=self._cur_loc())
        self.month_table.setRowCount(len(ov))
        for r_idx, item in enumerate(ov):
            emp = item["employee"]
            ist_str = format_minutes_as_hours(item["total_minutes"])
            soll_str = format_hours_signed(item["soll_hours"]).lstrip("+")
            saldo_str = format_hours_signed(item["diff_hours"])
            for c_idx, txt in enumerate([str(emp.get("pos_nr") or ""), f"{emp.get('nachname')}, {emp.get('vorname')}", ist_str, soll_str, saldo_str]):
                self.month_table.setItem(r_idx, c_idx, QTableWidgetItem(txt))
        self.month_table.resizeColumnsToContents()

    # --- Personalstammdaten & Einsatzmatrix ---
    def _build_employees_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        top = QHBoxLayout()
        lbl = QLabel("Personalstammdaten")
        lbl.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(lbl)
        self.emp_bereich_cb = QComboBox()
        self.emp_bereich_cb.addItem("Alle")
        self.emp_bereich_cb.currentTextChanged.connect(lambda _t: self._load_employees_table())
        top.addWidget(QLabel("Bereich:"))
        top.addWidget(self.emp_bereich_cb)
        btn_add = QPushButton("Mitarbeiter anlegen")
        btn_add.clicked.connect(self._on_add_emp)
        btn_edit = QPushButton("Bearbeiten")
        btn_edit.clicked.connect(self._on_edit_emp)
        btn_del = QPushButton("Löschen")
        btn_del.clicked.connect(self._on_del_emp)
        btn_bulk_emp = QPushButton("Massenbearbeitung")
        btn_bulk_emp.clicked.connect(self._on_bulk_edit_emp)
        btn_csv_imp = QPushButton("CSV importieren")
        btn_csv_imp.clicked.connect(self._on_import_emp_csv)
        top.addWidget(btn_add)
        top.addWidget(btn_edit)
        top.addWidget(btn_bulk_emp)
        top.addWidget(btn_del)
        top.addWidget(btn_csv_imp)
        top.addStretch()
        layout.addLayout(top)

        self.emp_table = QTableWidget(0, 8)
        self.emp_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.emp_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.emp_table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.emp_table.setHorizontalHeaderLabels(["PNr", "Seriennummer PSA", "Nachname", "Vorname", "Wochenstd.", "Bereich", "Unterabteilung", "Standort"])
        self._setup_persistent_table_header(self.emp_table, "employees_table", [80, 145, 145, 130, 100, 155, 140, 130])
        layout.addWidget(self.emp_table, 1)
        return page

    def _setup_persistent_table_header(self, tbl: QTableWidget, table_key: str, default_widths: List[int]) -> None:
        hdr = tbl.horizontalHeader()
        hdr.setSectionsMovable(True)
        hdr.setStretchLastSection(False)
        for i, w in enumerate(default_widths):
            if i < tbl.columnCount():
                tbl.setColumnWidth(i, w)
        saved = (load_table_layout_config() or {}).get(table_key) or {}
        widths = saved.get("widths") or []
        for i, w in enumerate(widths):
            if i < tbl.columnCount() and int(w) >= 40:
                tbl.setColumnWidth(i, int(w))
        visual_order = saved.get("visual_order") or []
        for vis_idx, log_idx in enumerate(visual_order):
            if 0 <= int(log_idx) < tbl.columnCount() and 0 <= int(vis_idx) < tbl.columnCount():
                cur_vis = hdr.visualIndex(int(log_idx))
                if cur_vis != int(vis_idx):
                    hdr.moveSection(cur_vis, int(vis_idx))

        def _persist() -> None:
            all_cfg = load_table_layout_config() or {}
            all_cfg[table_key] = {
                "widths": [tbl.columnWidth(c) for c in range(tbl.columnCount())],
                "visual_order": [hdr.logicalIndex(v) for v in range(tbl.columnCount())],
            }
            save_table_layout_config(all_cfg)

        hdr.sectionResized.connect(lambda _c, _o, _n: _persist())
        hdr.sectionMoved.connect(lambda _l, _o, _n: _persist())

    def _load_employees_table(self) -> None:
        if not hasattr(self, "emp_table"):
            return
        if hasattr(self, "emp_bereich_cb"):
            cur_b = self.emp_bereich_cb.currentText() or "Alle"
            opts = ["Alle"] + self.repo.get_department_names()
            self.emp_bereich_cb.blockSignals(True)
            self.emp_bereich_cb.clear()
            self.emp_bereich_cb.addItems(opts)
            if cur_b in opts:
                self.emp_bereich_cb.setCurrentText(cur_b)
            self.emp_bereich_cb.blockSignals(False)
        sel_bereich = self.emp_bereich_cb.currentText() if hasattr(self, "emp_bereich_cb") else "Alle"
        emps = self.repo.list_employees(include_inactive=True, location_filter=self._cur_loc())
        if sel_bereich and sel_bereich != "Alle":
            emps = [e for e in emps if (e.get("default_bereich") or "").strip() == sel_bereich]
        self.emp_table.setRowCount(len(emps))
        for r_idx, e in enumerate(emps):
            vals = [str(e.get("pos_nr") or ""), str(e.get("psa_serial") or ""), str(e.get("nachname") or ""), str(e.get("vorname") or ""), str(e.get("wochenstunden") or 40.0), str(e.get("default_bereich") or ""), str(e.get("default_subdept") or ""), str(e.get("location_name") or "")]
            for c_idx, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, e["id"])
                self.emp_table.setItem(r_idx, c_idx, it)

    def _load_matrix_tab(self) -> None:
        if not hasattr(self, "matrix_tab"):
            return
        self.matrix_tab.load_rows(self.repo.list_employee_availabilities(location_filter=self._cur_loc()))

    def _on_save_matrix_row(self, emp_id: int, payload: Dict[str, Any]) -> None:
        ok, msg = self.repo.save_employee_availability(self._actor(), emp_id, payload)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Einsatzmatrix", msg)
        self._load_matrix_tab()
        self._load_audit_table()

    def _subdepts_map(self) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for row in self.repo.list_subdepartments():
            b_name = (row.get("department_name") or "").strip()
            s_name = (row.get("name") or "").strip()
            if b_name and s_name:
                out.setdefault(b_name, []).append(s_name)
        return out

    def _load_planning_table(self) -> None:
        if hasattr(self, "planning_v2"):
            self.planning_v2.reload_all()
        if not hasattr(self, "planning_widget"):
            return
        emps = self.repo.list_employees(include_inactive=False, location_filter=self._cur_loc())
        self.planning_widget.configure_options(
            self.repo.get_department_names(),
            self._subdepts_map(),
            emps,
        )
        p_date = self.planning_widget.plan_date.date().toString("yyyy-MM-dd")
        p_band = self.planning_widget.shift_band_cb.currentData() or "F"
        rows = self.repo.list_shift_plan_entries(p_date, shift_band=p_band, location_filter=self._cur_loc())
        self.planning_widget.load_plan_rows(rows)

    def _on_auto_propose_plan(self, plan_date: str, shift_band: str, bereich: str, subdept: str) -> None:
        res = self.repo.suggest_shift_plan_candidates(
            plan_date,
            shift_band,
            bereich,
            subdept=subdept,
            location_filter=self._cur_loc(),
        )
        cands = res.get("candidates") or []
        for c in cands:
            target_b = c.get("default_bereich") if bereich == "Alle" else bereich
            target_s = c.get("default_subdept") if not subdept else subdept
            self.repo.upsert_shift_plan_entry(
                self._actor(),
                plan_date,
                shift_band,
                int(c["employee_id"]),
                target_b or "",
                subdept=target_s or "",
                source="auto",
                note=c.get("note") or "Vorplanung",
            )
        self._load_planning_table()
        self._load_audit_table()
        info_txt = f"{len(cands)} Mitarbeitende für {plan_date} ({shift_band}) in die Vorplanung übernommen."
        if res.get("notes"):
            info_txt += "\n\nHinweise:\n• " + "\n• ".join(res["notes"][:8])
        QMessageBox.information(self, "Vorplanung", info_txt)

    def _on_manual_assign_plan(self, plan_date: str, shift_band: str, emp_id: int, bereich: str, subdept: str) -> None:
        ok, msg = self.repo.upsert_shift_plan_entry(
            self._actor(),
            plan_date,
            shift_band,
            emp_id,
            bereich,
            subdept=subdept,
            source="manual",
            note="Händisch eingefügt",
        )
        if not ok:
            QMessageBox.warning(self, "Dienstplanung", msg)
        self._load_planning_table()
        self._load_audit_table()

    def _on_move_plan_entry(self, entry: Dict[str, Any], target_bereich: str, target_subdept: str) -> None:
        ok, msg = self.repo.upsert_shift_plan_entry(
            self._actor(),
            str(entry.get("plan_date") or ""),
            str(entry.get("shift_band") or "F"),
            int(entry["employee_id"]),
            target_bereich,
            subdept=target_subdept,
            source="moved",
            note=f"Verschoben nach {target_bereich}/{target_subdept}".strip("/"),
        )
        if not ok:
            QMessageBox.warning(self, "Dienstplanung", msg)
        self._load_planning_table()
        self._load_audit_table()

    def _on_delete_plan_entry(self, plan_entry_id: int) -> None:
        self.repo.delete_shift_plan_entry(self._actor(), plan_entry_id)
        self._load_planning_table()
        self._load_audit_table()


    def _on_import_emp_csv(self) -> None:
        csv_path, _ = QFileDialog.getOpenFileName(
            self,
            "Mitarbeiter-CSV importieren",
            "",
            "CSV-Dateien (*.csv);;Alle Dateien (*.*)",
        )
        if not csv_path:
            return
        cur_loc = self._cur_loc()
        loc_fb = "" if cur_loc == "Alle" else cur_loc
        ok, msg, _ = self.repo.import_employees_from_csv(
            self._actor(),
            csv_path,
            default_bereich_fallback="Bereich 1",
            default_location_fallback=loc_fb,
        )
        (QMessageBox.information if ok else QMessageBox.warning)(self, "CSV-Import", msg)
        if ok:
            self._refresh_all()

    def _on_add_emp(self) -> None:
        dlg = EmployeeDialog(self.repo.get_department_names(), standorte=self.repo.get_location_names(), subdepts_by_bereich=self._subdepts_map(), parent=self)
        if dlg.exec() == EmployeeDialog.Accepted:
            self.repo.create_employee(
                self._actor(),
                {
                    "pos_nr": dlg.pos_edit.text(),
                    "psa_serial": dlg.psa_serial_edit.text(),
                    "nachname": dlg.nachname_edit.text(),
                    "vorname": dlg.vorname_edit.text(),
                    "wochenstunden": dlg.wstd_spin.value(),
                    "abwesenheitsstunden": dlg.astd_spin.value(),
                    "default_bereich": dlg.bereich_cb.currentText(),
                    "default_subdept": dlg.subdept_cb.currentText().strip(),
                    "location_name": dlg.loc_cb.currentText(),
                    "weekday_windows": dlg.get_weekday_windows(),
                },
            )
            self._refresh_all()

    def _selected_emp_id(self) -> Optional[int]:
        rows = sorted({idx.row() for idx in self.emp_table.selectedIndexes()})
        if not rows:
            return None
        r = rows[0]
        for c in range(self.emp_table.columnCount()):
            it = self.emp_table.item(r, c)
            if it is not None:
                val = it.data(Qt.UserRole)
                if val is not None:
                    return int(val)
        return None

    def _on_edit_emp(self) -> None:
        emp_id = self._selected_emp_id()
        if emp_id is None:
            return
        emp = next((x for x in self.repo.list_employees(True) if x["id"] == emp_id), None)
        if not emp:
            return
        cur_windows = self.repo.get_employee_weekday_windows(emp_id)
        dlg = EmployeeDialog(
            self.repo.get_department_names(),
            standorte=self.repo.get_location_names(),
            emp=emp,
            weekday_windows=cur_windows,
            subdepts_by_bereich=self._subdepts_map(),
            parent=self,
        )
        if dlg.exec() == EmployeeDialog.Accepted:
            self.repo.update_employee(
                self._actor(),
                emp_id,
                {
                    "pos_nr": dlg.pos_edit.text(),
                    "psa_serial": dlg.psa_serial_edit.text(),
                    "nachname": dlg.nachname_edit.text(),
                    "vorname": dlg.vorname_edit.text(),
                    "wochenstunden": dlg.wstd_spin.value(),
                    "abwesenheitsstunden": dlg.astd_spin.value(),
                    "default_bereich": dlg.bereich_cb.currentText(),
                    "default_subdept": dlg.subdept_cb.currentText().strip(),
                    "location_name": dlg.loc_cb.currentText(),
                    "is_active": emp["is_active"],
                    "weekday_windows": dlg.get_weekday_windows(),
                },
            )
            self._refresh_all()

    def _on_del_emp(self) -> None:
        emp_id = self._selected_emp_id()
        if emp_id is None:
            return
        if QMessageBox.question(self, "Löschen", "Mitarbeiter wirklich löschen?") == QMessageBox.Yes:
            self.repo.delete_employee(self._actor(), emp_id)
            self._refresh_all()

    # --- Einstellungen: Bereiche bearbeiten/löschen & Standorte ohne Vorgaben ---
    def _build_areas_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(QLabel("Bereiche & Standorte"))

        row = QHBoxLayout()
        self.new_dept_edit = QLineEdit()
        self.new_dept_edit.setPlaceholderText("Neuer Bereich...")
        btn_d = QPushButton("Bereich hinzufügen")
        btn_d.clicked.connect(self._on_add_dept)
        btn_d_ren = QPushButton("Bereich umbenennen")
        btn_d_ren.clicked.connect(self._on_rename_dept)
        btn_d_del = QPushButton("Bereich löschen")
        btn_d_del.clicked.connect(self._on_delete_dept)
        row.addWidget(self.new_dept_edit)
        row.addWidget(btn_d)
        row.addWidget(btn_d_ren)
        row.addWidget(btn_d_del)
        layout.addLayout(row)

        self.dept_table = QTableWidget(0, 2)
        self.dept_table.setHorizontalHeaderLabels(["Bereich", "ID"])
        layout.addWidget(self.dept_table, 1)

        sub_row = QHBoxLayout()
        self.sub_parent_cb = QComboBox()
        self.new_subdept_edit = QLineEdit()
        self.new_subdept_edit.setPlaceholderText("Freie Unterabteilung unter Bereich (ohne Vorbefüllung)...")
        btn_sub_add = QPushButton("Unterabteilung hinzufügen")
        btn_sub_add.clicked.connect(self._on_add_subdept)
        btn_sub_ren = QPushButton("Umbenennen")
        btn_sub_ren.clicked.connect(self._on_rename_subdept)
        btn_sub_del = QPushButton("Löschen")
        btn_sub_del.clicked.connect(self._on_delete_subdept)
        sub_row.addWidget(QLabel("Unter Bereich:"))
        sub_row.addWidget(self.sub_parent_cb)
        sub_row.addWidget(self.new_subdept_edit, 1)
        sub_row.addWidget(btn_sub_add)
        sub_row.addWidget(btn_sub_ren)
        sub_row.addWidget(btn_sub_del)
        layout.addLayout(sub_row)

        self.subdept_table = QTableWidget(0, 2)
        self.subdept_table.setHorizontalHeaderLabels(["Übergeordneter Bereich", "Unterabteilung"])
        layout.addWidget(self.subdept_table, 1)

        row2 = QHBoxLayout()
        self.new_loc_edit = QLineEdit()
        self.new_loc_edit.setPlaceholderText("Neuer Standort (optional)...")
        self.new_loc_state = QComboBox()
        self.new_loc_state.addItems(GERMAN_STATES)
        self.new_loc_state.setCurrentText("Bundeseinheitlich (Bund)")
        btn_l = QPushButton("Standort hinzufügen")
        btn_l.clicked.connect(self._on_add_loc)
        btn_l_del = QPushButton("Standort löschen")
        btn_l_del.clicked.connect(self._on_delete_loc)
        row2.addWidget(self.new_loc_edit)
        row2.addWidget(self.new_loc_state)
        row2.addWidget(btn_l)
        row2.addWidget(btn_l_del)
        layout.addLayout(row2)

        self.loc_table = QTableWidget(0, 2)
        self.loc_table.setHorizontalHeaderLabels(["Standort", "Bundesland"])
        layout.addWidget(self.loc_table, 1)
        return page

    def _load_areas_lists(self) -> None:
        if not hasattr(self, "dept_table"):
            return
        depts = self.repo.list_departments()
        self.dept_table.setRowCount(len(depts))
        for r_idx, d in enumerate(depts):
            it_n = QTableWidgetItem(str(d.get("name") or ""))
            it_n.setData(Qt.UserRole, d["id"])
            self.dept_table.setItem(r_idx, 0, it_n)
            self.dept_table.setItem(r_idx, 1, QTableWidgetItem(str(d["id"])))
        self.dept_table.resizeColumnsToContents()
        if hasattr(self, 'sub_parent_cb'):
            cur_pid = self.sub_parent_cb.currentData()
            self.sub_parent_cb.clear()
            for d in depts:
                self.sub_parent_cb.addItem(str(d.get('name') or ''), d['id'])
            if cur_pid is not None:
                pidx = self.sub_parent_cb.findData(cur_pid)
                if pidx >= 0:
                    self.sub_parent_cb.setCurrentIndex(pidx)
        if hasattr(self, 'subdept_table'):
            subs = self.repo.list_subdepartments()
            self.subdept_table.setRowCount(len(subs))
            for r_idx, s in enumerate(subs):
                it_b = QTableWidgetItem(str(s.get('department_name') or ''))
                it_b.setData(Qt.UserRole, s['id'])
                self.subdept_table.setItem(r_idx, 0, it_b)
                self.subdept_table.setItem(r_idx, 1, QTableWidgetItem(str(s.get('name') or '')))
            self.subdept_table.resizeColumnsToContents()

        locs = self.repo.list_locations()
        self.loc_table.setRowCount(len(locs))
        for r_idx, l in enumerate(locs):
            it_l = QTableWidgetItem(str(l.get("name") or ""))
            it_l.setData(Qt.UserRole, l["id"])
            self.loc_table.setItem(r_idx, 0, it_l)
            self.loc_table.setItem(r_idx, 1, QTableWidgetItem(str(l.get("bundesland") or "")))
        self.loc_table.resizeColumnsToContents()

    def _on_add_dept(self) -> None:
        ok, msg = self.repo.create_department(self._actor(), self.new_dept_edit.text())
        if ok:
            self.new_dept_edit.clear()
            self._load_areas_lists()
        else:
            QMessageBox.warning(self, "Bereich", msg)

    def _on_rename_dept(self) -> None:
        rows = sorted({idx.row() for idx in self.dept_table.selectedIndexes()})
        if not rows:
            return
        it = self.dept_table.item(rows[0], 0)
        if not it:
            return
        dept_id = int(it.data(Qt.UserRole))
        old_name = it.text()
        new_name, ok_dlg = QInputDialog.getText(self, "Bereich umbenennen", "Neuer Name:", text=old_name)
        if ok_dlg and new_name.strip():
            ok, msg = self.repo.rename_department(self._actor(), dept_id, new_name.strip())
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Bereich", msg)
            self._load_areas_lists()

    def _on_delete_dept(self) -> None:
        rows = sorted({idx.row() for idx in self.dept_table.selectedIndexes()})
        if not rows:
            return
        it = self.dept_table.item(rows[0], 0)
        if not it:
            return
        dept_id = int(it.data(Qt.UserRole))
        if QMessageBox.question(self, "Bereich löschen", f"Bereich '{it.text()}' wirklich löschen?") == QMessageBox.Yes:
            ok, msg = self.repo.delete_department(self._actor(), dept_id)
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Bereich", msg)
            self._load_areas_lists()

    def _on_add_loc(self) -> None:
        ok, msg = self.repo.create_location(self._actor(), self.new_loc_edit.text(), self.new_loc_state.currentText())
        if ok:
            self.new_loc_edit.clear()
            self.loc_filter_cb.blockSignals(True)
            self.loc_filter_cb.clear()
            self.loc_filter_cb.addItem("Alle")
            self.loc_filter_cb.addItems(self.repo.get_location_names())
            self.loc_filter_cb.blockSignals(False)
            self._load_areas_lists()
            self._load_employees_table()
        else:
            QMessageBox.warning(self, "Standort", msg)

    def _on_delete_loc(self) -> None:
        rows = sorted({idx.row() for idx in self.loc_table.selectedIndexes()})
        if not rows:
            return
        it = self.loc_table.item(rows[0], 0)
        if not it:
            return
        loc_id = int(it.data(Qt.UserRole))
        if QMessageBox.question(self, "Standort löschen", f"Standort '{it.text()}' wirklich löschen?") == QMessageBox.Yes:
            ok, msg = self.repo.delete_location(self._actor(), loc_id)
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Standort", msg)
            self.loc_filter_cb.blockSignals(True)
            self.loc_filter_cb.clear()
            self.loc_filter_cb.addItem("Alle")
            self.loc_filter_cb.addItems(self.repo.get_location_names())
            self.loc_filter_cb.blockSignals(False)
            self._load_areas_lists()

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(QLabel("Einstellungen"))

        form = QFormLayout()
        self.title_edit = QLineEdit()
        self.logo_edit = QLineEdit()
        btn_logo = QPushButton("Logo wählen...")
        btn_logo.clicked.connect(self._choose_logo)
        logo_row = QHBoxLayout()
        logo_row.addWidget(self.logo_edit, 1)
        logo_row.addWidget(btn_logo)

        self.ap_enabled = QCheckBox("Autopause aktiv (>6h = 30 Min, >9h = 45 Min)")
        self.ap_over6_pause = QSpinBox()
        self.ap_over6_pause.setRange(0, 180)
        self.ap_over6_pause.setSuffix(" Min")
        self.ap_over9_pause = QSpinBox()
        self.ap_over9_pause.setRange(0, 240)
        self.ap_over9_pause.setSuffix(" Min")

        form.addRow("Anwendungstitel:", self.title_edit)
        form.addRow("Firmenlogo:", logo_row)
        form.addRow("", self.ap_enabled)
        form.addRow("Pause ab >6h:", self.ap_over6_pause)
        form.addRow("Pause ab >9h:", self.ap_over9_pause)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_save = QPushButton("Einstellungen speichern")
        btn_save.clicked.connect(self._save_settings)
        btn_bak = QPushButton("Sofort-Backup erstellen")
        btn_bak.clicked.connect(self._do_manual_backup)
        btn_reset_hdr = QPushButton("Spaltenköpfe zurücksetzen")
        btn_reset_hdr.clicked.connect(lambda: (reset_header_config(), QMessageBox.information(self, "Spaltenköpfe", "Zurückgesetzt.")))
        btn_row.addWidget(btn_save)
        btn_row.addWidget(btn_bak)
        btn_row.addWidget(btn_reset_hdr)
        btn_row.addStretch()
        layout.addLayout(btn_row)
        layout.addStretch()
        return page

    def _load_settings_form(self) -> None:
        if not hasattr(self, "title_edit"):
            return
        self.title_edit.setText(self.repo.get_app_title())
        self.logo_edit.setText(self.repo.get_logo_path())
        ap = self.repo.get_autopause_rules()
        self.ap_enabled.setChecked(bool(ap.get("enabled", True)))
        self.ap_over6_pause.setValue(int(ap.get("over_6h_pause_min", 30)))
        self.ap_over9_pause.setValue(int(ap.get("over_9h_pause_min", 45)))

    def _choose_logo(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Logo auswählen", "", "Bilder (*.png *.jpg *.jpeg *.bmp)")
        if p:
            self.logo_edit.setText(p)

    def _save_settings(self) -> None:
        self.repo.set_app_title(self._actor(), self.title_edit.text())
        self.repo.set_logo_path(self._actor(), self.logo_edit.text())
        ap = self.repo.get_autopause_rules()
        ap["enabled"] = self.ap_enabled.isChecked()
        ap["over_6h_pause_min"] = self.ap_over6_pause.value()
        ap["over_9h_pause_min"] = self.ap_over9_pause.value()
        self.repo.save_autopause_rules(self._actor(), ap)
        save_header_config(load_header_config())
        self._apply_branding()
        QMessageBox.information(self, "Gespeichert", "Einstellungen gespeichert.")

    def _do_manual_backup(self) -> None:
        ok, msg = self.repo.create_manual_backup(self._actor(), get_default_backup_dir())
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Backup", msg)

    def _build_audit_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(QLabel("Änderungsprotokoll (Audit-Log)"))
        self.audit_table = QTableWidget(0, 5)
        self.audit_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.audit_table.setHorizontalHeaderLabels(["Zeitpunkt", "Benutzer", "Aktion", "Ziel", "Details"])
        layout.addWidget(self.audit_table, 1)
        return page

    def _load_audit_table(self) -> None:
        if not hasattr(self, "audit_table"):
            return
        logs = self.repo.list_audit_logs(250)
        self.audit_table.setRowCount(len(logs))
        for r_idx, row in enumerate(logs):
            act_lbl = AUDIT_ACTION_LABELS.get(row.get("action") or "", row.get("action") or "")
            vals = [str(row.get("timestamp") or ""), str(row.get("username") or ""), act_lbl, str(row.get("target_label") or ""), str(row.get("diff_summary") or "")]
            for c_idx, txt in enumerate(vals):
                self.audit_table.setItem(r_idx, c_idx, QTableWidgetItem(txt))
        self.audit_table.resizeColumnsToContents()

    def _load_compat_tab(self) -> None:
        if not hasattr(self, "compat_tab"):
            return
        emps = self.repo.list_employees(include_inactive=False, location_filter=self._cur_loc())
        depts = self.repo.get_department_names()
        pairs = self.repo.list_crew_compatibility_pairs()
        self.compat_tab.load_matrix(emps, depts, pairs)

    def _on_save_compat_cell(self, a_id: int, b_id: int, state: str, reason: str) -> None:
        ok, msg = self.repo.save_crew_compatibility_pair(self._actor(), a_id, b_id, state, reason)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Kompatibilitätsmatrix", msg)
        self._load_audit_table()

    def _on_add_subdept(self) -> None:
        dept_id = self.sub_parent_cb.currentData()
        if dept_id is None:
            QMessageBox.warning(self, "Unterabteilung", "Bitte zuerst einen Bereich auswählen.")
            return
        ok, msg = self.repo.create_subdepartment(self._actor(), int(dept_id), self.new_subdept_edit.text())
        if ok:
            self.new_subdept_edit.clear()
            self._load_areas_lists()
            self._load_planning_table()
        else:
            QMessageBox.warning(self, "Unterabteilung", msg)

    def _on_rename_subdept(self) -> None:
        rows = sorted({idx.row() for idx in self.subdept_table.selectedIndexes()})
        if not rows:
            return
        sid = int(self.subdept_table.item(rows[0], 0).data(Qt.UserRole))
        old_name = self.subdept_table.item(rows[0], 1).text()
        new_name, ok_dlg = QInputDialog.getText(self, "Unterabteilung umbenennen", "Neuer Name:", text=old_name)
        if ok_dlg and new_name.strip():
            ok, msg = self.repo.rename_subdepartment(self._actor(), sid, new_name.strip())
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Unterabteilung", msg)
            self._load_areas_lists()
            self._load_planning_table()

    def _on_delete_subdept(self) -> None:
        rows = sorted({idx.row() for idx in self.subdept_table.selectedIndexes()})
        if not rows:
            return
        sid = int(self.subdept_table.item(rows[0], 0).data(Qt.UserRole))
        sname = self.subdept_table.item(rows[0], 1).text()
        if QMessageBox.question(self, "Unterabteilung löschen", f"Unterabteilung '{sname}' wirklich löschen?") == QMessageBox.Yes:
            ok, msg = self.repo.delete_subdepartment(self._actor(), sid)
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Unterabteilung", msg)
            self._load_areas_lists()
            self._load_planning_table()

    def _ensure_unlocked(self) -> bool:
        if self.auth.is_valid():
            return True
        u = self.auth.require_auth(self, "Status ist gesperrt. Bitte anmelden, um Änderungen durchzuführen.")
        if u:
            self.session_lbl.setText(f"Status: Aktiv ({u['username']} · {ROLE_LABELS.get(u['role'], u['role'])})")
            return True
        return False

    def _on_bulk_edit_emp(self) -> None:
        if not self._ensure_unlocked():
            return
        rows = sorted({idx.row() for idx in self.emp_table.selectedIndexes()})
        ids: List[int] = []
        for r in rows:
            it = self.emp_table.item(r, 0)
            if it and it.data(Qt.UserRole) is not None:
                ids.append(int(it.data(Qt.UserRole)))
        if not ids:
            QMessageBox.information(self, "Massenbearbeitung", "Bitte zuerst mindestens einen Mitarbeiter markieren (Strg/Umschalt).")
            return
        dlg = BulkEmployeeEditDialog(
            len(ids),
            self.repo.get_department_names(),
            self.repo.get_location_names(),
            self._subdepts_map(),
            parent=self,
        )
        if dlg.exec() == BulkEmployeeEditDialog.Accepted:
            updates = dlg.get_selected_updates()
            ok, msg, _ = self.repo.bulk_update_employees(self._actor(), ids, updates)
            (QMessageBox.information if ok else QMessageBox.warning)(self, "Massenbearbeitung", msg)
            if ok:
                self._refresh_all()
