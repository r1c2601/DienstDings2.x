from typing import Any, Dict, List, Optional

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QGridLayout,
    QGroupBox,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config import ABWESENHEITS_TYPEN, AVAILABLE_EXPORT_COLUMNS, DEFAULT_WEEKDAY_WINDOWS, ROLE_LABELS, WEEKDAY_DEFS


class AuthSessionManager:
    def __init__(self, repo):
        self.repo = repo
        self.current_user: Optional[Dict[str, Any]] = None

    def is_valid(self) -> bool:
        return self.current_user is not None

    def logout(self) -> None:
        self.current_user = None

    def require_auth(self, parent=None, reason: str = "") -> Optional[Dict[str, Any]]:
        dlg = LoginDialog(self.repo, reason=reason, parent=parent)
        if dlg.exec() == QDialog.Accepted and dlg.authenticated_user:
            self.current_user = dlg.authenticated_user
            return self.current_user
        return None


class LoginDialog(QDialog):
    def __init__(self, repo, reason: str = "", parent=None):
        super().__init__(parent)
        self.repo = repo
        self.authenticated_user: Optional[Dict[str, Any]] = None
        self.setWindowTitle("Anmelden")
        layout = QVBoxLayout(self)
        if reason:
            layout.addWidget(QLabel(reason))
        form = QFormLayout()
        self.user_edit = QLineEdit("admin")
        self.pw_edit = QLineEdit()
        self.pw_edit.setEchoMode(QLineEdit.Password)
        form.addRow("Benutzer:", self.user_edit)
        form.addRow("Passwort:", self.pw_edit)
        layout.addLayout(form)
        self.err_lbl = QLabel("")
        self.err_lbl.setStyleSheet("color: #B91C1C;")
        layout.addWidget(self.err_lbl)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._try_login)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _try_login(self) -> None:
        u = self.repo.authenticate_user(self.user_edit.text(), self.pw_edit.text())
        if u:
            self.authenticated_user = u
            self.accept()
        else:
            self.err_lbl.setText("Anmeldung fehlgeschlagen.")


class EmployeeDialog(QDialog):
    def __init__(
        self,
        bereiche: List[str],
        standorte: Optional[List[str]] = None,
        emp: Optional[Dict[str, Any]] = None,
        weekday_windows: Optional[Dict[str, Dict[str, Any]]] = None,
        subdepts_by_bereich: Optional[Dict[str, List[str]]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Mitarbeiter bearbeiten" if emp else "Mitarbeiter anlegen")
        self.setMinimumWidth(540)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.pos_edit = QLineEdit(str(emp.get("pos_nr") or "") if emp else "")
        self.psa_serial_edit = QLineEdit(str(emp.get("psa_serial") or "") if emp else "")
        self.psa_serial_edit.setPlaceholderText("Basis für Ausgabe / Rücknahme (z. B. Waffe, Funkgerät...)")

        psa_info_text = (
            "Beispiele für Seriennummer PSA (bildet zusammen mit der Personalnummer "
            "die Basis für Ausgabe und Rücknahme):\n"
            "• Dienstwaffe / Waffenseriennummer\n"
            "• Funkgerät / TETRA-Gerät\n"
            "• Diensthandy / MDE-Scanner\n"
            "• Bodycam / Schutzweste\n"
            "• Dienstausweis- / Transponderkennung"
        )
        btn_psa_info = QPushButton("i")
        btn_psa_info.setFixedSize(20, 20)
        btn_psa_info.setCursor(Qt.PointingHandCursor)
        btn_psa_info.setToolTip(psa_info_text)
        btn_psa_info.setStyleSheet(
            "QPushButton {"
            "  border: 1px solid #475569;"
            "  border-radius: 10px;"
            "  font-weight: 700;"
            "  font-size: 11px;"
            "  color: #1E3A8A;"
            "  background-color: #E2E8F0;"
            "  padding: 0px;"
            "}"
            "QPushButton:hover { background-color: #CBD5E1; }"
        )
        btn_psa_info.clicked.connect(
            lambda: QMessageBox.information(self, "Seriennummer PSA – Beispiele", psa_info_text)
        )

        psa_label_widget = QWidget()
        psa_label_row = QHBoxLayout(psa_label_widget)
        psa_label_row.setContentsMargins(0, 0, 0, 0)
        psa_label_row.setSpacing(5)
        psa_label_row.addWidget(QLabel("Seriennummer PSA"))
        psa_label_row.addWidget(btn_psa_info)

        self.nachname_edit = QLineEdit(str(emp.get("nachname") or "") if emp else "")
        self.vorname_edit = QLineEdit(str(emp.get("vorname") or "") if emp else "")
        self.wstd_spin = QSpinBox()
        self.wstd_spin.setRange(1, 80)
        self.wstd_spin.setValue(int(float(emp.get("wochenstunden", 40) if emp else 40)))
        self.astd_spin = QSpinBox()
        self.astd_spin.setRange(0, 24)
        self.astd_spin.setValue(int(float(emp.get("abwesenheitsstunden", 8) if emp else 8)))
        self._subdepts_by_bereich = dict(subdepts_by_bereich or {})
        self.bereich_cb = QComboBox()
        self.bereich_cb.addItems(bereiche or ["Bereich 1"])
        if emp and emp.get("default_bereich"):
            self.bereich_cb.setCurrentText(emp["default_bereich"])
        self.subdept_cb = QComboBox()
        self.subdept_cb.setEditable(True)
        self._reload_subdepts(emp.get("default_subdept") if emp else "")
        self.bereich_cb.currentTextChanged.connect(lambda _t: self._reload_subdepts(""))
        self.loc_cb = QComboBox()
        self.loc_cb.addItem("")
        self.loc_cb.addItems(standorte or [])
        if emp and emp.get("location_name"):
            self.loc_cb.setCurrentText(emp["location_name"])
        form.addRow("Personal-Nr.:", self.pos_edit)
        form.addRow(psa_label_widget, self.psa_serial_edit)
        form.addRow("Nachname:", self.nachname_edit)
        form.addRow("Vorname:", self.vorname_edit)
        form.addRow("Wochenstunden:", self.wstd_spin)
        form.addRow("Abwesenheitsstd./Tag:", self.astd_spin)
        form.addRow("Standard-Bereich:", self.bereich_cb)
        form.addRow("Unterabteilung / Abteilung:", self.subdept_cb)
        form.addRow("Standort:", self.loc_cb)
        layout.addLayout(form)

        win_box = QGroupBox("Grunddefinition Arbeitszeiten (mögliche Einsatzzeiten je Wochentag)")
        win_vbox = QVBoxLayout(win_box)
        win_hint = QLabel(
            "Beispiele: 00:00 bis 24:00 = frei verfügbar für alle Schichten; "
            "Freitag 00:00 bis 12:00 oder 06:00 bis 14:00; "
            "Sonntag 22:00 bis 06:00 (Übergang in Montag)."
        )
        win_hint.setWordWrap(True)
        win_hint.setStyleSheet("color: #475569; font-size: 11px;")
        win_vbox.addWidget(win_hint)

        grid = QGridLayout()
        grid.addWidget(QLabel("Tag"), 0, 0)
        grid.addWidget(QLabel("Von (HH:MM)"), 0, 1)
        grid.addWidget(QLabel("Bis (HH:MM)"), 0, 2)

        initial_windows = weekday_windows if isinstance(weekday_windows, dict) else DEFAULT_WEEKDAY_WINDOWS
        self._day_controls: Dict[str, Any] = {}
        for r_idx, (d_key, d_label) in enumerate(WEEKDAY_DEFS, start=1):
            spec = initial_windows.get(d_key) or {"enabled": True, "from": "00:00", "to": "24:00"}
            chk = QCheckBox(d_label)
            chk.setChecked(bool(spec.get("enabled", True)))
            from_edit = QLineEdit(str(spec.get("from", "00:00")))
            from_edit.setPlaceholderText("00:00")
            from_edit.setMaximumWidth(95)
            to_edit = QLineEdit(str(spec.get("to", "24:00")))
            to_edit.setPlaceholderText("24:00")
            to_edit.setMaximumWidth(95)
            chk.toggled.connect(from_edit.setEnabled)
            chk.toggled.connect(to_edit.setEnabled)
            from_edit.setEnabled(chk.isChecked())
            to_edit.setEnabled(chk.isChecked())
            grid.addWidget(chk, r_idx, 0)
            grid.addWidget(from_edit, r_idx, 1)
            grid.addWidget(to_edit, r_idx, 2)
            self._day_controls[d_key] = (chk, from_edit, to_edit)

        win_vbox.addLayout(grid)
        layout.addWidget(win_box)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _reload_subdepts(self, preselect: str = "") -> None:
        cur_b = self.bereich_cb.currentText()
        items = list(self._subdepts_by_bereich.get(cur_b) or [])
        self.subdept_cb.blockSignals(True)
        self.subdept_cb.clear()
        self.subdept_cb.addItem("")
        for s in items:
            self.subdept_cb.addItem(s)
        if preselect:
            self.subdept_cb.setCurrentText(str(preselect))
        self.subdept_cb.blockSignals(False)

    def get_weekday_windows(self) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for d_key, (chk, from_edit, to_edit) in self._day_controls.items():
            out[d_key] = {
                "enabled": chk.isChecked(),
                "from": (from_edit.text().strip() or "00:00"),
                "to": (to_edit.text().strip() or "24:00"),
            }
        return out


class BulkShiftDialog(QDialog):
    def __init__(self, count: int, bereiche: List[str], default_bereich: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Dienst eintragen ({count} Mitarbeiter)")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.bereich_cb = QComboBox()
        self.bereich_cb.addItems(bereiche or ["Bereich 1"])
        if default_bereich:
            self.bereich_cb.setCurrentText(default_bereich)
        self.kommen_edit = QLineEdit("06:00")
        self.gehen_edit = QLineEdit("")
        self.pause_spin = QSpinBox()
        self.pause_spin.setRange(0, 240)
        self.pause_spin.setSuffix(" Min")
        self.note_edit = QLineEdit("")
        form.addRow("Bereich:", self.bereich_cb)
        form.addRow("Kommen (HH:MM):", self.kommen_edit)
        form.addRow("Gehen (HH:MM):", self.gehen_edit)
        form.addRow("Pause:", self.pause_spin)
        form.addRow("Notiz:", self.note_edit)
        layout.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)


class BulkClockOutDialog(QDialog):
    def __init__(self, count: int, default_gehen: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Offene Dienste ausstempeln ({count})")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.gehen_edit = QLineEdit(default_gehen)
        self.pause_spin = QSpinBox()
        self.pause_spin.setRange(0, 240)
        self.pause_spin.setSuffix(" Min")
        form.addRow("Gehen (HH:MM):", self.gehen_edit)
        form.addRow("Pause:", self.pause_spin)
        layout.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)


class BulkAbsenceDialog(QDialog):
    def __init__(self, count: int, cur_date: QDate, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Abwesenheit eintragen ({count} Mitarbeiter)")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.type_cb = QComboBox()
        self.type_cb.addItems(ABWESENHEITS_TYPEN)
        self.date_from = QDateEdit(cur_date)
        self.date_from.setCalendarPopup(True)
        self.date_to = QDateEdit(cur_date)
        self.date_to.setCalendarPopup(True)
        self.skip_weekends_chk = QCheckBox("Wochenenden (Sa/So) überspringen")
        self.skip_weekends_chk.setChecked(True)
        self.note_edit = QLineEdit("")
        form.addRow("Abwesenheitsart:", self.type_cb)
        form.addRow("Von:", self.date_from)
        form.addRow("Bis:", self.date_to)
        form.addRow("", self.skip_weekends_chk)
        form.addRow("Notiz:", self.note_edit)
        layout.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)


class EditEntryDialog(QDialog):
    def __init__(self, entry: Dict[str, Any], bereiche: List[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Buchung korrigieren")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.type_cb = QComboBox()
        self.type_cb.addItem("Dienst (SHIFT)", "SHIFT")
        self.type_cb.addItem("Abwesenheit (ABSENCE)", "ABSENCE")
        if entry.get("entry_type") == "ABSENCE":
            self.type_cb.setCurrentIndex(1)
        self.bereich_cb = QComboBox()
        self.bereich_cb.addItems(bereiche or ["Bereich 1"])
        if entry.get("bereich"):
            self.bereich_cb.setCurrentText(entry["bereich"])
        self.kommen_edit = QLineEdit(str(entry.get("kommen") or ""))
        self.gehen_edit = QLineEdit(str(entry.get("gehen") or ""))
        self.pause_spin = QSpinBox()
        self.pause_spin.setRange(0, 240)
        self.pause_spin.setSuffix(" Min")
        self.pause_spin.setValue(int(entry.get("pause_min") or 0))
        self.absence_cb = QComboBox()
        self.absence_cb.addItems(ABWESENHEITS_TYPEN)
        if entry.get("absence_type"):
            self.absence_cb.setCurrentText(entry["absence_type"])
        self.note_edit = QLineEdit(str(entry.get("note") or ""))
        self.clear_clar_chk = QCheckBox("'in Klärung'-Markierung aufheben")
        self.clear_clar_chk.setChecked(bool(int(entry.get("needs_clarification") or 0) == 1))
        form.addRow("Buchungstyp:", self.type_cb)
        form.addRow("Bereich:", self.bereich_cb)
        form.addRow("Kommen:", self.kommen_edit)
        form.addRow("Gehen:", self.gehen_edit)
        form.addRow("Pause:", self.pause_spin)
        form.addRow("Abwesenheit:", self.absence_cb)
        form.addRow("Notiz:", self.note_edit)
        form.addRow("", self.clear_clar_chk)
        layout.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)


class CsvExportComposerDialog(QDialog):
    """Frei konfigurierbarer CSV-Export der Stempeldaten (Spalten, Reihenfolge, Trennzeichen, Formate, Vorlagen)."""

    def __init__(self, repo, actor_username: str, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.actor_username = actor_username
        self.setWindowTitle("Frei konfigurierbarer CSV-Export (Stempeldaten)")
        self.resize(740, 520)

        layout = QVBoxLayout(self)

        tpl_row = QHBoxLayout()
        self.tpl_cb = QComboBox()
        self._templates = self.repo.get_export_templates()
        self.tpl_cb.addItems(list(self._templates.keys()))
        self.tpl_cb.currentTextChanged.connect(self._on_template_selected)
        btn_save_tpl = QPushButton("Vorlage speichern...")
        btn_save_tpl.clicked.connect(self._save_template)
        tpl_row.addWidget(QLabel("Vorlage:"))
        tpl_row.addWidget(self.tpl_cb, 1)
        tpl_row.addWidget(btn_save_tpl)
        layout.addLayout(tpl_row)

        opts = QFormLayout()
        self.mode_cb = QComboBox()
        self.mode_cb.addItem("Tagesbuchungen (Stempeldaten)", "entries")
        self.mode_cb.addItem("Monats Summenübersicht", "monthly")

        self.delim_cb = QComboBox()
        self.delim_cb.addItems([";", ","])

        self.date_fmt_cb = QComboBox()
        self.date_fmt_cb.addItems(["DD.MM.YYYY", "YYYY-MM-DD"])

        self.time_fmt_cb = QComboBox()
        self.time_fmt_cb.addItem("HH:MM", "HH:MM")
        self.time_fmt_cb.addItem("Dezimalstunden (z. B. 8,50)", "DEC")

        self.fixed_val_edit = QLineEdit()
        self.fixed_val_edit.setPlaceholderText("Optionaler fester Wert / Platzhalter...")

        self.inc_header_chk = QCheckBox("Kopfzeile (Spaltennamen) ausgeben")
        self.inc_header_chk.setChecked(True)

        opts.addRow("Exportmodus:", self.mode_cb)
        opts.addRow("Trennzeichen:", self.delim_cb)
        opts.addRow("Datumsformat:", self.date_fmt_cb)
        opts.addRow("Zeitformat:", self.time_fmt_cb)
        opts.addRow("Fester Wert / Leer:", self.fixed_val_edit)
        opts.addRow("", self.inc_header_chk)
        layout.addLayout(opts)

        cols_layout = QHBoxLayout()
        left_box = QVBoxLayout()
        left_box.addWidget(QLabel("Verfügbare Felder:"))
        self.avail_list = QListWidget()
        for code, label in AVAILABLE_EXPORT_COLUMNS:
            it = QListWidgetItem(f"{label} [{code}]")
            it.setData(Qt.UserRole, (code, label))
            self.avail_list.addItem(it)
        left_box.addWidget(self.avail_list)

        mid_box = QVBoxLayout()
        btn_add = QPushButton("->")
        btn_add.clicked.connect(self._add_col)
        btn_rem = QPushButton("<-")
        btn_rem.clicked.connect(self._rem_col)
        btn_up = QPushButton("Hoch")
        btn_up.clicked.connect(self._move_up)
        btn_down = QPushButton("Runter")
        btn_down.clicked.connect(self._move_down)
        mid_box.addStretch()
        mid_box.addWidget(btn_add)
        mid_box.addWidget(btn_rem)
        mid_box.addWidget(btn_up)
        mid_box.addWidget(btn_down)
        mid_box.addStretch()

        right_box = QVBoxLayout()
        right_box.addWidget(QLabel("Ausgewählte Exportspalten (Reihenfolge):"))
        self.sel_list = QListWidget()
        right_box.addWidget(self.sel_list)

        cols_layout.addLayout(left_box, 1)
        cols_layout.addLayout(mid_box)
        cols_layout.addLayout(right_box, 1)
        layout.addLayout(cols_layout, 1)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setText("CSV exportieren...")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

        if self._templates:
            self._on_template_selected(self.tpl_cb.currentText())

    def _on_template_selected(self, name: str) -> None:
        tpl = self._templates.get(name) or {}
        self.delim_cb.setCurrentText(tpl.get("delimiter", ";"))
        self.inc_header_chk.setChecked(bool(tpl.get("include_header", True)))
        self.date_fmt_cb.setCurrentText(tpl.get("date_format", "DD.MM.YYYY"))
        self.time_fmt_cb.setCurrentIndex(1 if tpl.get("time_format") == "DEC" else 0)
        self.fixed_val_edit.setText(str(tpl.get("fixed_value") or ""))
        mode_val = tpl.get("mode", "entries")
        self.mode_cb.setCurrentIndex(1 if mode_val == "monthly" else 0)

        label_map = dict(AVAILABLE_EXPORT_COLUMNS)
        self.sel_list.clear()
        for code in (tpl.get("columns") or []):
            lbl = label_map.get(code, code)
            it = QListWidgetItem(f"{lbl} [{code}]")
            it.setData(Qt.UserRole, (code, lbl))
            self.sel_list.addItem(it)

    def _add_col(self) -> None:
        cur = self.avail_list.currentItem()
        if not cur:
            return
        code, lbl = cur.data(Qt.UserRole)
        it = QListWidgetItem(f"{lbl} [{code}]")
        it.setData(Qt.UserRole, (code, lbl))
        self.sel_list.addItem(it)

    def _rem_col(self) -> None:
        r = self.sel_list.currentRow()
        if r >= 0:
            self.sel_list.takeItem(r)

    def _move_up(self) -> None:
        r = self.sel_list.currentRow()
        if r > 0:
            it = self.sel_list.takeItem(r)
            self.sel_list.insertItem(r - 1, it)
            self.sel_list.setCurrentRow(r - 1)

    def _move_down(self) -> None:
        r = self.sel_list.currentRow()
        if 0 <= r < self.sel_list.count() - 1:
            it = self.sel_list.takeItem(r)
            self.sel_list.insertItem(r + 1, it)
            self.sel_list.setCurrentRow(r + 1)

    def current_template(self) -> Dict[str, Any]:
        specs = []
        cols = []
        for i in range(self.sel_list.count()):
            code, lbl = self.sel_list.item(i).data(Qt.UserRole)
            cols.append(code)
            specs.append({
                "field": code,
                "header": lbl,
                "fixed_value": self.fixed_val_edit.text().strip(),
            })
        return {
            "mode": self.mode_cb.currentData(),
            "delimiter": self.delim_cb.currentText(),
            "include_header": self.inc_header_chk.isChecked(),
            "date_format": self.date_fmt_cb.currentText(),
            "time_format": self.time_fmt_cb.currentData(),
            "fixed_value": self.fixed_val_edit.text().strip(),
            "columns": cols,
            "column_specs": specs,
        }

    def _save_template(self) -> None:
        name, ok = QInputDialog.getText(self, "Vorlage speichern", "Name der CSV-Vorlage:", text=self.tpl_cb.currentText())
        if ok and name.strip():
            tpl = self.current_template()
            self.repo.save_export_template(self.actor_username, name.strip(), tpl)
            self._templates = self.repo.get_export_templates()
            self.tpl_cb.clear()
            self.tpl_cb.addItems(list(self._templates.keys()))
            self.tpl_cb.setCurrentText(name.strip())


class BulkEmployeeEditDialog(QDialog):
    """Stapelbearbeitung für ausgewählte Mitarbeiter. PNr, Name, Vorname, PSA-Seriennr. & Verfügbarkeitsmatrix sind bewusst gesperrt."""

    def __init__(self, count: int, bereiche: List[str], standorte: List[str], subdepts_by_bereich: Dict[str, List[str]], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Massenbearbeitung ({count} Mitarbeiter)")
        self.setMinimumWidth(480)
        self._subdepts_by_bereich = dict(subdepts_by_bereich or {})

        layout = QVBoxLayout(self)
        hint = QLabel(
            "Nur angehakte Felder werden auf alle markierten Personen übertragen.\n"
            "Personalnummer, Name, Vorname, Seriennummer PSA (z. B. Waffe) sowie die "
            "persönliche Verfügbarkeitsmatrix bleiben immer unverändert."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #334155; font-size: 11px; padding-bottom: 6px;")
        layout.addWidget(hint)

        form = QFormLayout()
        self.chk_bereich = QCheckBox("Standard-Bereich setzen:")
        self.cb_bereich = QComboBox()
        self.cb_bereich.addItems(bereiche or ["Bereich 1"])
        self.cb_bereich.setEnabled(False)
        self.chk_bereich.toggled.connect(self.cb_bereich.setEnabled)

        self.chk_subdept = QCheckBox("Unterabteilung setzen:")
        self.cb_subdept = QComboBox()
        self.cb_subdept.setEditable(True)
        self.cb_subdept.setEnabled(False)
        self.chk_subdept.toggled.connect(self.cb_subdept.setEnabled)
        self.cb_bereich.currentTextChanged.connect(self._reload_subdepts)
        self._reload_subdepts(self.cb_bereich.currentText())

        self.chk_loc = QCheckBox("Standort setzen:")
        self.cb_loc = QComboBox()
        self.cb_loc.addItem("")
        self.cb_loc.addItems(standorte or [])
        self.cb_loc.setEnabled(False)
        self.chk_loc.toggled.connect(self.cb_loc.setEnabled)

        self.chk_wstd = QCheckBox("Wochenstunden setzen:")
        self.sp_wstd = QSpinBox()
        self.sp_wstd.setRange(1, 80)
        self.sp_wstd.setValue(40)
        self.sp_wstd.setEnabled(False)
        self.chk_wstd.toggled.connect(self.sp_wstd.setEnabled)

        self.chk_leave = QCheckBox("Jahresurlaub (Tage) setzen:")
        self.sp_leave = QSpinBox()
        self.sp_leave.setRange(0, 60)
        self.sp_leave.setValue(30)
        self.sp_leave.setEnabled(False)
        self.chk_leave.toggled.connect(self.sp_leave.setEnabled)

        form.addRow(self.chk_bereich, self.cb_bereich)
        form.addRow(self.chk_subdept, self.cb_subdept)
        form.addRow(self.chk_loc, self.cb_loc)
        form.addRow(self.chk_wstd, self.sp_wstd)
        form.addRow(self.chk_leave, self.sp_leave)
        layout.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setText("Auf Auswahl anwenden")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _reload_subdepts(self, bereich_name: str) -> None:
        self.cb_subdept.clear()
        self.cb_subdept.addItem("")
        for s in self._subdepts_by_bereich.get(bereich_name) or []:
            self.cb_subdept.addItem(s)

    def get_selected_updates(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if self.chk_bereich.isChecked():
            out["default_bereich"] = self.cb_bereich.currentText().strip()
        if self.chk_subdept.isChecked():
            out["default_subdept"] = self.cb_subdept.currentText().strip()
        if self.chk_loc.isChecked():
            out["location_name"] = self.cb_loc.currentText().strip()
        if self.chk_wstd.isChecked():
            out["wochenstunden"] = self.sp_wstd.value()
        if self.chk_leave.isChecked():
            out["annual_leave_days"] = self.sp_leave.value()
        return out
