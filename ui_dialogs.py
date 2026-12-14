import time
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from config import ABWESENHEITS_TYPEN, AUTH_SESSION_TIMEOUT_SECONDS, AVAILABLE_EXPORT_COLUMNS
from database import DatabaseRepository
from qr_util import export_single_qr_png, generate_qr_label_image

ALL_ABSENCE_TYPES = list(ABWESENHEITS_TYPEN) + ["Feiertag"]


class AuthSessionManager:
    def __init__(self, repo: DatabaseRepository):
        self.repo = repo
        self.current_user: Optional[Dict[str, Any]] = None
        self.authenticated_at: float = 0.0

    def is_valid(self, require_admin: bool = False) -> bool:
        if not self.current_user:
            return False
        if (time.time() - self.authenticated_at) > AUTH_SESSION_TIMEOUT_SECONDS:
            self.current_user = None
            return False
        if require_admin and self.current_user.get("role") != "admin":
            return False
        return True

    def logout(self) -> None:
        self.current_user = None
        self.authenticated_at = 0.0

    def require_auth(
        self, parent, reason_text: str, require_admin: bool = False
    ) -> Optional[Dict[str, Any]]:
        if self.is_valid(require_admin=require_admin):
            self.authenticated_at = time.time()
            return self.current_user

        dlg = LoginDialog(
            self.repo,
            reason_text=reason_text,
            require_admin=require_admin,
            parent=parent,
        )
        if dlg.exec() == QDialog.Accepted and dlg.authenticated_user:
            self.current_user = dlg.authenticated_user
            self.authenticated_at = time.time()
            return self.current_user
        return None


class LoginDialog(QDialog):
    def __init__(
        self,
        repo: DatabaseRepository,
        reason_text: str,
        require_admin: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.repo = repo
        self.require_admin = require_admin
        self.authenticated_user: Optional[Dict[str, Any]] = None

        self.setWindowTitle("Anmeldung erforderlich" if not require_admin else "Administrator-Anmeldung")
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        info = QLabel(reason_text)
        info.setWordWrap(True)
        info.setStyleSheet("color: #334155; margin-bottom: 8px;")
        layout.addWidget(info)

        if require_admin:
            badge = QLabel("Erforderliche Rolle: Administrator")
            badge.setStyleSheet(
                "background: #FEF3C7; color: #92400E; padding: 6px 10px; border-radius: 6px; font-weight: bold;"
            )
            layout.addWidget(badge)

        form = QFormLayout()
        self.user_input = QLineEdit()
        self.user_input.setPlaceholderText("z. B. admin")
        self.pass_input = QLineEdit()
        self.pass_input.setEchoMode(QLineEdit.Password)
        self.pass_input.setPlaceholderText("Passwort eingeben")
        form.addRow("Benutzername:", self.user_input)
        form.addRow("Passwort:", self.pass_input)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Anmelden")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self._try_login)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.pass_input.returnPressed.connect(self._try_login)

    def _try_login(self) -> None:
        user = self.repo.authenticate_user(self.user_input.text(), self.pass_input.text())
        if not user:
            QMessageBox.warning(self, "Fehlgeschlagen", "Benutzername oder Passwort ist falsch.")
            self.pass_input.clear()
            self.pass_input.setFocus()
            return
        if self.require_admin and user["role"] != "admin":
            QMessageBox.warning(
                self,
                "Keine Berechtigung",
                "Diese Aktion darf nur von einem Administrator ausgeführt werden.",
            )
            return
        self.authenticated_user = user
        self.accept()


class BulkShiftDialog(QDialog):
    def __init__(
        self,
        count: int,
        bereiche: List[str],
        default_bereich: str = "",
        default_kommen: str = "06:00",
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Dienst eintragen ({count} Mitarbeiter)")
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        lbl = QLabel(
            f"Neuer Dienst für <b>{count} ausgewählte Mitarbeiter</b>.<br>"
            "<i>Jeder Dienst/Einsatz wird lückenlos als eigene Zeile erfasst.</i>"
        )
        lbl.setWordWrap(True)
        layout.addWidget(lbl)

        form = QFormLayout()
        self.bereich_cb = QComboBox()
        self.bereich_cb.addItems(bereiche)
        if default_bereich in bereiche:
            self.bereich_cb.setCurrentText(default_bereich)

        self.kommen_edit = QLineEdit(default_kommen)
        self.kommen_edit.setPlaceholderText("HH:MM")

        self.gehen_edit = QLineEdit("")
        self.gehen_edit.setPlaceholderText("Optional HH:MM (leer = offener Dienst)")

        self.pause_spin = QSpinBox()
        self.pause_spin.setRange(0, 240)
        self.pause_spin.setSingleStep(5)
        self.pause_spin.setSuffix(" Min")

        self.note_edit = QLineEdit("")
        self.note_edit.setPlaceholderText("Optional (z. B. Einspringer, Entstörer, Sonderfahrt)")

        form.addRow("Bereich / Art:", self.bereich_cb)
        form.addRow("Kommen:", self.kommen_edit)
        form.addRow("Gehen (optional):", self.gehen_edit)
        form.addRow("Pause:", self.pause_spin)
        form.addRow("Notiz (optional):", self.note_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Einstempeln")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate_time(self, txt: str) -> bool:
        parts = txt.strip().split(":")
        if len(parts) != 2:
            return False
        try:
            h, m = int(parts[0]), int(parts[1])
            return 0 <= h <= 23 and 0 <= m <= 59
        except ValueError:
            return False

    def _validate_and_accept(self) -> None:
        if not self._validate_time(self.kommen_edit.text()):
            QMessageBox.warning(self, "Ungültige Zeit", "Bitte 'Kommen' im Format HH:MM eingeben (z. B. 06:30).")
            return
        if self.gehen_edit.text().strip() and not self._validate_time(self.gehen_edit.text()):
            QMessageBox.warning(self, "Ungültige Zeit", "Bitte 'Gehen' im Format HH:MM eingeben oder leer lassen.")
            return
        self.accept()


class BulkClockOutDialog(QDialog):
    def __init__(self, count: int, default_gehen: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Offene Dienste ausstempeln ({count} Mitarbeiter)")
        self.setMinimumWidth(340)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Offene Dienste für <b>{count} ausgewählte Mitarbeiter</b> abschließen:"))

        form = QFormLayout()
        self.gehen_edit = QLineEdit(default_gehen)
        self.pause_spin = QSpinBox()
        self.pause_spin.setRange(0, 240)
        self.pause_spin.setSingleStep(5)
        self.pause_spin.setSuffix(" Min")

        form.addRow("Gehen-Zeit:", self.gehen_edit)
        form.addRow("Pause:", self.pause_spin)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Ausstempeln")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class BulkAbsenceDialog(QDialog):
    def __init__(self, count: int, default_date: QDate, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Abwesenheit eintragen ({count} Mitarbeiter)")
        self.setMinimumWidth(390)

        layout = QVBoxLayout(self)
        info = QLabel(
            f"Abwesenheit / Bereitschaft / Feiertag für <b>{count} ausgewählte Mitarbeiter</b> eintragen.<br>"
            "<i>Bereits gemeldete Tage werden sauber aktualisiert.</i>"
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        form = QFormLayout()
        self.type_cb = QComboBox()
        self.type_cb.addItems(ALL_ABSENCE_TYPES)

        self.date_from = QDateEdit(default_date)
        self.date_from.setCalendarPopup(True)
        self.date_from.setDisplayFormat("dd.MM.yyyy")

        self.date_to = QDateEdit(default_date)
        self.date_to.setCalendarPopup(True)
        self.date_to.setDisplayFormat("dd.MM.yyyy")

        self.skip_weekends_chk = QCheckBox("Wochenenden (Sa/So) überspringen")
        self.skip_weekends_chk.setChecked(True)

        self.note_edit = QLineEdit("")
        self.note_edit.setPlaceholderText("Optional (z. B. Tel. Meldung / AU / Bereitschaftswoche)")

        form.addRow("Art:", self.type_cb)
        form.addRow("Von Datum:", self.date_from)
        form.addRow("Bis Datum:", self.date_to)
        form.addRow("", self.skip_weekends_chk)
        form.addRow("Notiz (optional):", self.note_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Eintragen")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate_and_accept(self) -> None:
        if self.date_to.date() < self.date_from.date():
            QMessageBox.warning(self, "Ungültiger Zeitraum", "Das 'Bis'-Datum darf nicht vor dem 'Von'-Datum liegen.")
            return
        self.accept()


class EditEntryDialog(QDialog):
    def __init__(self, entry: Dict[str, Any], bereiche: List[str], parent=None):
        super().__init__(parent)
        self.entry = entry
        self.setWindowTitle(
            f"Datensatz korrigieren – {entry['pos_nr']} {entry['nachname']}, {entry['vorname']}"
        )
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        warn = QLabel(
            "Hinweis: Diese Änderung wird mit Vorher/Nachher-Werten im Änderungsprotokoll gespeichert "
            "und in der Monatsübersicht gelb markiert."
        )
        warn.setWordWrap(True)
        warn.setStyleSheet("background: #FEF9C3; color: #854D0E; padding: 8px; border-radius: 6px;")
        layout.addWidget(warn)

        form = QFormLayout()
        self.type_cb = QComboBox()
        self.type_cb.addItem("Dienst / Schicht", "SHIFT")
        self.type_cb.addItem("Abwesenheit", "ABSENCE")
        idx = self.type_cb.findData(entry["entry_type"])
        if idx >= 0:
            self.type_cb.setCurrentIndex(idx)

        self.bereich_cb = QComboBox()
        all_opts = list(bereiche)
        if entry["bereich"] not in all_opts:
            all_opts.append(entry["bereich"])
        self.bereich_cb.addItems(all_opts)
        self.bereich_cb.setCurrentText(entry["bereich"])

        self.kommen_edit = QLineEdit(entry.get("kommen") or "")
        self.gehen_edit = QLineEdit(entry.get("gehen") or "")
        self.pause_spin = QSpinBox()
        self.pause_spin.setRange(0, 240)
        self.pause_spin.setSingleStep(5)
        self.pause_spin.setValue(int(entry.get("pause_min") or 0))
        self.pause_spin.setSuffix(" Min")

        self.absence_cb = QComboBox()
        self.absence_cb.addItems(ALL_ABSENCE_TYPES)
        if entry.get("absence_type") in ALL_ABSENCE_TYPES:
            self.absence_cb.setCurrentText(entry["absence_type"])

        self.note_edit = QLineEdit(entry.get("note") or "")
        self.note_edit.setPlaceholderText("Optional (z. B. AU liegt vor, Korrekturgrund)")

        self.clear_clar_chk = QCheckBox("Status 'in Klärung' als erledigt aufheben")
        self.clear_clar_chk.setChecked(int(entry.get("needs_clarification") or 0) == 1)

        form.addRow("Buchungstyp:", self.type_cb)
        form.addRow("Bereich / Art:", self.bereich_cb)
        form.addRow("Kommen:", self.kommen_edit)
        form.addRow("Gehen:", self.gehen_edit)
        form.addRow("Pause:", self.pause_spin)
        form.addRow("Abwesenheit:", self.absence_cb)
        form.addRow("Notiz:", self.note_edit)
        if int(entry.get("needs_clarification") or 0) == 1:
            form.addRow("", self.clear_clar_chk)
        layout.addLayout(form)

        self.type_cb.currentIndexChanged.connect(self._toggle_fields)
        self._toggle_fields()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Änderung speichern")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _toggle_fields(self) -> None:
        is_shift = self.type_cb.currentData() == "SHIFT"
        self.kommen_edit.setEnabled(is_shift)
        self.gehen_edit.setEnabled(is_shift)
        self.pause_spin.setEnabled(is_shift)
        self.absence_cb.setEnabled(not is_shift)


class EmployeeDialog(QDialog):
    def __init__(
        self,
        bereiche: List[str],
        standorte: Optional[List[str]] = None,
        emp: Optional[Dict[str, Any]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Mitarbeiter bearbeiten" if emp else "Neuen Mitarbeiter anlegen")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.pos_edit = QLineEdit(emp["pos_nr"] if emp else "")
        self.nachname_edit = QLineEdit(emp["nachname"] if emp else "")
        self.vorname_edit = QLineEdit(emp["vorname"] if emp else "")

        self.wstd_spin = QDoubleSpinBox()
        self.wstd_spin.setRange(0, 80)
        self.wstd_spin.setDecimals(2)
        self.wstd_spin.setValue(float(emp["wochenstunden"]) if emp else 40.0)

        self.astd_spin = QDoubleSpinBox()
        self.astd_spin.setRange(0, 24)
        self.astd_spin.setDecimals(2)
        self.astd_spin.setValue(float(emp["abwesenheitsstunden"]) if emp else 8.0)

        self.bereich_cb = QComboBox()
        opts = list(bereiche)
        if emp and emp["default_bereich"] not in opts:
            opts.append(emp["default_bereich"])
        self.bereich_cb.addItems(opts)
        if emp:
            self.bereich_cb.setCurrentText(emp["default_bereich"])

        locs = list(standorte or ["Chemnitz"])
        cur_loc = (emp.get("location_name") if emp else "") or locs[0]
        if cur_loc not in locs:
            locs.append(cur_loc)
        self.loc_cb = QComboBox()
        self.loc_cb.addItems(locs)
        self.loc_cb.setCurrentText(cur_loc)

        form.addRow("Personal-Nr. (Pos):", self.pos_edit)
        form.addRow("Nachname:", self.nachname_edit)
        form.addRow("Vorname:", self.vorname_edit)
        form.addRow("Wochenstunden:", self.wstd_spin)
        form.addRow("Abwesenheitsstunden:", self.astd_spin)
        form.addRow("Standard-Bereich / Art:", self.bereich_cb)
        form.addRow("Standort:", self.loc_cb)
        layout.addLayout(form)

        qr_box = QVBoxLayout()
        self.qr_lbl = QLabel()
        self.qr_lbl.setAlignment(Qt.AlignCenter)
        self.qr_lbl.setStyleSheet("background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 6px; padding: 6px;")
        qr_box.addWidget(self.qr_lbl)

        qr_btn_row = QHBoxLayout()
        self.tape_cb = QComboBox()
        self.tape_cb.addItems(["12 mm", "18 mm", "24 mm"])
        self.tape_cb.setCurrentText("12 mm")
        self.tape_cb.currentTextChanged.connect(self._update_qr_preview)
        qr_btn_row.addWidget(QLabel("Bandbreite:"))
        qr_btn_row.addWidget(self.tape_cb)

        self.export_qr_btn = QPushButton("QR-Streifen (PNG) speichern")
        self.export_qr_btn.clicked.connect(self._save_qr_png)
        qr_btn_row.addWidget(self.export_qr_btn)
        qr_box.addLayout(qr_btn_row)
        layout.addLayout(qr_box)

        self.pos_edit.textChanged.connect(self._update_qr_preview)
        self.nachname_edit.textChanged.connect(self._update_qr_preview)
        self.vorname_edit.textChanged.connect(self._update_qr_preview)
        self._update_qr_preview()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Speichern")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _tape_mm(self) -> int:
        txt = self.tape_cb.currentText().replace("mm", "").strip()
        try:
            return int(txt)
        except ValueError:
            return 12

    def _current_emp_dict(self) -> Dict[str, Any]:
        return {
            "pos_nr": self.pos_edit.text(),
            "nachname": self.nachname_edit.text(),
            "vorname": self.vorname_edit.text(),
        }

    def _update_qr_preview(self) -> None:
        ok, msg, png_bytes = generate_qr_label_image(self._current_emp_dict(), tape_mm=self._tape_mm())
        if not ok:
            self.qr_lbl.setPixmap(QPixmap())
            self.qr_lbl.setText(msg)
            self.export_qr_btn.setEnabled(False)
            return
        qimg = QImage.fromData(png_bytes, "PNG")
        pix = QPixmap.fromImage(qimg).scaledToHeight(64, Qt.SmoothTransformation)
        self.qr_lbl.setText("")
        self.qr_lbl.setPixmap(pix)
        self.export_qr_btn.setEnabled(True)

    def _save_qr_png(self) -> None:
        pnr = self.pos_edit.text().strip() or "MA"
        nm = f"{self.nachname_edit.text().strip()}_{self.vorname_edit.text().strip()}".strip("_") or "QR"
        default_name = f"QR_{pnr}_{nm}_{self._tape_mm()}mm.png"
        out_path, _ = QFileDialog.getSaveFileName(self, "QR-Streifen als PNG speichern", default_name, "PNG (*.png)")
        if not out_path:
            return
        ok, msg = export_single_qr_png(self._current_emp_dict(), out_path, tape_mm=self._tape_mm())
        if ok:
            QMessageBox.information(self, "QR-Etikett", msg)
        else:
            QMessageBox.warning(self, "QR-Etikett", msg)


class CsvExportComposerDialog(QDialog):
    def __init__(self, repo: DatabaseRepository, actor_username: str, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.actor_username = actor_username
        self.templates = repo.get_export_templates()

        self.setWindowTitle("CSV-Export-Composer (z. B. Disponic, Steuerberater)")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.tpl_cb = QComboBox()
        self.tpl_cb.addItems(list(self.templates.keys()))
        self.tpl_cb.currentTextChanged.connect(self._load_selected_tpl)

        self.tpl_name_edit = QLineEdit()
        self.mode_cb = QComboBox()
        self.mode_cb.addItem("Einzelbuchungen", "entries")
        self.mode_cb.addItem("Monatssummen", "monthly")

        self.delim_cb = QComboBox()
        self.delim_cb.addItems([";", ","])

        self.date_fmt_cb = QComboBox()
        self.date_fmt_cb.addItems(["DD.MM.YYYY", "YYYY-MM-DD"])

        self.time_fmt_cb = QComboBox()
        self.time_fmt_cb.addItem("HH:MM", "HH:MM")
        self.time_fmt_cb.addItem("Dezimalstunden (z. B. 7,50)", "DEC")

        self.fixed_val_edit = QLineEdit("")
        self.fixed_val_edit.setPlaceholderText("Wert für Feld 'Fester Wert / Leer' (optional)")

        self.hdr_chk = QCheckBox("Kopfzeile mit exportieren")
        self.hdr_chk.setChecked(True)

        form.addRow("Vorlage wählen:", self.tpl_cb)
        form.addRow("Vorlagenname:", self.tpl_name_edit)
        form.addRow("Export-Modus:", self.mode_cb)
        form.addRow("Trennzeichen:", self.delim_cb)
        form.addRow("Datumsformat:", self.date_fmt_cb)
        form.addRow("Zeitformat:", self.time_fmt_cb)
        form.addRow("Fester Wert:", self.fixed_val_edit)
        form.addRow("", self.hdr_chk)
        layout.addLayout(form)

        layout.addWidget(QLabel("Export-Spalten (per Haken aktivieren, Doppelklick für eigenen Spaltennamen):"))
        self.col_list = QListWidget()
        for col_key, col_lbl in AVAILABLE_EXPORT_COLUMNS:
            it = QListWidgetItem(col_lbl)
            it.setData(Qt.UserRole, {"field": col_key, "header": col_lbl})
            it.setFlags(it.flags() | Qt.ItemIsEditable | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.col_list.addItem(it)
        layout.addWidget(self.col_list)

        btn_save_tpl = QPushButton("Vorlage speichern")
        btn_save_tpl.clicked.connect(self._save_tpl)
        layout.addWidget(btn_save_tpl)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Jetzt exportieren")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if self.tpl_cb.count() > 0:
            self._load_selected_tpl(self.tpl_cb.currentText())

    def _load_selected_tpl(self, name: str) -> None:
        tpl = self.templates.get(name)
        if not tpl:
            return
        self.tpl_name_edit.setText(name)
        m_idx = self.mode_cb.findData(tpl.get("mode", "entries"))
        if m_idx >= 0:
            self.mode_cb.setCurrentIndex(m_idx)
        self.delim_cb.setCurrentText(tpl.get("delimiter", ";") if tpl.get("delimiter", ";") in (";", ",") else ";")
        self.date_fmt_cb.setCurrentText(tpl.get("date_format", "DD.MM.YYYY"))
        t_idx = self.time_fmt_cb.findData(tpl.get("time_format", "HH:MM"))
        if t_idx >= 0:
            self.time_fmt_cb.setCurrentIndex(t_idx)
        self.fixed_val_edit.setText(str(tpl.get("fixed_value") or ""))
        self.hdr_chk.setChecked(bool(tpl.get("include_header", True)))
        selected = set(tpl.get("columns") or [])
        for i in range(self.col_list.count()):
            it = self.col_list.item(i)
            meta = it.data(Qt.UserRole)
            it.setCheckState(Qt.Checked if meta["field"] in selected else Qt.Unchecked)

    def current_template(self) -> Dict[str, Any]:
        specs = []
        cols = []
        fixed_v = self.fixed_val_edit.text()
        for i in range(self.col_list.count()):
            it = self.col_list.item(i)
            if it.checkState() == Qt.Checked:
                meta = it.data(Qt.UserRole)
                fld = meta["field"]
                hdr = it.text().strip() or meta["header"]
                cols.append(fld)
                specs.append({"field": fld, "header": hdr, "fixed_value": fixed_v if fld == "fixed_empty" else ""})
        return {
            "mode": self.mode_cb.currentData(),
            "delimiter": self.delim_cb.currentText(),
            "date_format": self.date_fmt_cb.currentText(),
            "time_format": self.time_fmt_cb.currentData(),
            "fixed_value": fixed_v,
            "include_header": self.hdr_chk.isChecked(),
            "columns": cols,
            "column_specs": specs,
        }

    def _save_tpl(self) -> None:
        name = self.tpl_name_edit.text().strip()
        tpl = self.current_template()
        ok, msg = self.repo.save_export_template(self.actor_username, name, tpl)
        if ok:
            self.templates = self.repo.get_export_templates()
            if self.tpl_cb.findText(name) < 0:
                self.tpl_cb.addItem(name)
            self.tpl_cb.setCurrentText(name)
            QMessageBox.information(self, "Export-Vorlage", msg)
        else:
            QMessageBox.warning(self, "Export-Vorlage", msg)
