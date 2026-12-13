import hashlib
import os
from datetime import datetime
from typing import Any, Dict, List, Tuple

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from config import get_default_exports_dir, get_default_templates_dir


def generate_incident_report_pdf(
    out_pdf_path: str,
    app_title: str,
    report_data: Dict[str, Any],
    template_text: str = "",
) -> Tuple[bool, str]:
    os.makedirs(os.path.dirname(os.path.abspath(out_pdf_path)), exist_ok=True)
    try:
        doc = SimpleDocTemplate(
            out_pdf_path,
            pagesize=A4,
            leftMargin=15 * mm,
            rightMargin=15 * mm,
            topMargin=14 * mm,
            bottomMargin=14 * mm,
        )
        styles = getSampleStyleSheet()
        story: List[Any] = []

        r_type = report_data.get("report_type", "Mängelanzeige")
        story.append(Paragraph(f"<b>{app_title} – {r_type}</b>", styles["Heading2"]))
        story.append(Spacer(1, 4 * mm))

        rows = [
            ["Zeitpunkt:", str(report_data.get("occurred_at") or "")],
            ["Niederlassung:", str(report_data.get("branch_name") or "—")],
            ["Mitarbeiter:", str(report_data.get("employee_label") or "—")],
            [str(report_data.get("serial_label") or "Kennung:"), str(report_data.get("serial_value") or "—")],
            ["Tour-Referenz:", str(report_data.get("tour_ref") or "—")],
            ["Erfasst durch:", str(report_data.get("created_by") or "—")],
        ]
        tbl = Table(rows, colWidths=[45 * mm, 135 * mm])
        tbl.setStyle(
            TableStyle(
                [
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                    ("GRID", (0, 0), (-1, -1), 0.35, "#CBD5E1"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(tbl)
        story.append(Spacer(1, 5 * mm))

        desc_body = str(report_data.get("description") or "").replace("\n", "<br/>")
        if template_text.strip():
            rendered = template_text
            for k, v in report_data.items():
                rendered = rendered.replace(f"{{{{{k}}}}}", str(v if v is not None else ""))
            story.append(Paragraph("<b>Vorlage / Sachverhalt:</b>", styles["Heading4"]))
            story.append(Paragraph(rendered.replace("\n", "<br/>"), styles["Normal"]))
        else:
            story.append(Paragraph("<b>Sachverhalt / Feststellung:</b>", styles["Heading4"]))
            story.append(Paragraph(desc_body or "—", styles["Normal"]))

        story.append(Spacer(1, 16 * mm))
        sig_tbl = Table(
            [
                ["____________________________________", "____________________________________"],
                ["Ort / Datum, Unterschrift Mitarbeiter", "Ort / Datum, Unterschrift Ausgabe / Leitung"],
            ],
            colWidths=[90 * mm, 90 * mm],
        )
        sig_tbl.setStyle(
            TableStyle(
                [
                    ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ]
            )
        )
        story.append(sig_tbl)
        doc.build(story)

        with open(out_pdf_path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        return True, digest
    except Exception as exc:
        return False, f"PDF-Erstellung fehlgeschlagen: {exc}"


class IncidentReportDialog(QDialog):
    def __init__(
        self,
        app_title: str,
        default_report_type: str,
        serial_label: str,
        serial_value: str,
        employee_label: str,
        branch_name: str = "",
        tour_ref: str = "",
        actor_username: str = "system",
        parent=None,
    ):
        super().__init__(parent)
        self.app_title = app_title
        self.actor_username = actor_username
        self.generated_pdf_path = ""
        self.generated_sha256 = ""
        self.loaded_template_text = ""

        self.setWindowTitle("Verlust- / Mängelanzeige erstellen")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.type_cb = QComboBox()
        self.type_cb.addItems(["Mängelanzeige", "Verlustanzeige"])
        if default_report_type in ("Mängelanzeige", "Verlustanzeige"):
            self.type_cb.setCurrentText(default_report_type)

        self.emp_edit = QLineEdit(employee_label)
        self.branch_edit = QLineEdit(branch_name)
        self.serial_lbl_edit = QLineEdit(serial_label)
        self.serial_val_edit = QLineEdit(serial_value)
        self.tour_edit = QLineEdit(tour_ref)

        self.tpl_path_edit = QLineEdit("")
        self.tpl_path_edit.setPlaceholderText("Optional: Vorlage (.txt / .html) aus Vorlagenordner wählen")
        btn_browse_tpl = QPushButton("Vorlage...")
        btn_browse_tpl.clicked.connect(self._choose_template)
        tpl_row = QHBoxLayout()
        tpl_row.addWidget(self.tpl_path_edit, 1)
        tpl_row.addWidget(btn_browse_tpl)

        self.desc_edit = QTextEdit()
        self.desc_edit.setMinimumHeight(90)
        self.desc_edit.setPlaceholderText("Sachverhalt, festgestellter Mangel oder Verlustdetails beschreiben...")

        form.addRow("Anzeigeart:", self.type_cb)
        form.addRow("Mitarbeiter:", self.emp_edit)
        form.addRow("Niederlassung:", self.branch_edit)
        form.addRow("Feldbezeichnung:", self.serial_lbl_edit)
        form.addRow("Kennung / Seriennr.:", self.serial_val_edit)
        form.addRow("Tour-Referenz:", self.tour_edit)
        form.addRow("Vorlage:", tpl_row)
        form.addRow("Sachverhalt:", self.desc_edit)
        layout.addLayout(form)

        btn_bar = QHBoxLayout()
        btn_pdf = QPushButton("Als PDF speichern")
        btn_pdf.clicked.connect(self._save_pdf)
        btn_bar.addWidget(btn_pdf)
        btn_bar.addStretch()

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("Schließen")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        btn_bar.addWidget(buttons)
        layout.addLayout(btn_bar)

    def _choose_template(self) -> None:
        start_dir = get_default_templates_dir()
        os.makedirs(start_dir, exist_ok=True)
        path, _ = QFileDialog.getOpenFileName(
            self, "Vorlage auswählen", start_dir, "Vorlagen (*.txt *.html *.htm);;Alle Dateien (*.*)"
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                self.loaded_template_text = f.read()
            self.tpl_path_edit.setText(path)
        except Exception as exc:
            QMessageBox.warning(self, "Vorlage", f"Vorlage konnte nicht gelesen werden: {exc}")

    def _save_pdf(self) -> None:
        exp_dir = get_default_exports_dir()
        os.makedirs(exp_dir, exist_ok=True)
        r_type = self.type_cb.currentText()
        safe_prefix = "Verlustanzeige" if "Verlust" in r_type else "Mangelanzeige"
        ts_day = datetime.now().strftime("%Y-%m-%d_%H%M")
        default_file = os.path.join(exp_dir, f"{safe_prefix}_{ts_day}.pdf")
        out_path, _ = QFileDialog.getSaveFileName(self, "Anzeige als PDF speichern", default_file, "PDF (*.pdf)")
        if not out_path:
            return

        payload = {
            "report_type": r_type,
            "occurred_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "branch_name": self.branch_edit.text().strip(),
            "employee_label": self.emp_edit.text().strip(),
            "serial_label": self.serial_lbl_edit.text().strip(),
            "serial_value": self.serial_val_edit.text().strip(),
            "tour_ref": self.tour_edit.text().strip(),
            "description": self.desc_edit.toPlainText().strip(),
            "created_by": self.actor_username,
        }
        ok, res = generate_incident_report_pdf(out_path, self.app_title, payload, template_text=self.loaded_template_text)
        if ok:
            self.generated_pdf_path = out_path
            self.generated_sha256 = res
            QMessageBox.information(self, "PDF erstellt", f"Anzeige gespeichert:\n{out_path}\n\nSHA-256: {res[:16]}…")
        else:
            QMessageBox.warning(self, "PDF-Fehler", res)


class HandoverModuleWidget(QWidget):
    def __init__(
        self,
        app_title: str = "Zeiterfassung",
        main_asset_label: str = "Hauptobjekt",
        serial_field_label: str = "zugehörige Seriennummer",
        require_item_scan_on_return: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.app_title = app_title
        self.main_asset_label = main_asset_label
        self.serial_field_label = serial_field_label
        self.require_item_scan_on_return = require_item_scan_on_return

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        top = QHBoxLayout()
        lbl = QLabel("Ausgabe / Rücknahme")
        lbl.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(lbl)
        top.addStretch()

        self.btn_mode_main = QPushButton(self.main_asset_label)
        self.btn_mode_main.setCheckable(True)
        self.btn_mode_main.setChecked(True)
        self.btn_mode_main.clicked.connect(lambda: self._switch_mode("main"))
        top.addWidget(self.btn_mode_main)

        self.btn_mode_serial = QPushButton(self.serial_field_label)
        self.btn_mode_serial.setCheckable(True)
        self.btn_mode_serial.clicked.connect(lambda: self._switch_mode("serial"))
        top.addWidget(self.btn_mode_serial)

        btn_incident = QPushButton("Verlust- / Mängelanzeige")
        btn_incident.clicked.connect(self._open_incident_dialog)
        top.addWidget(btn_incident)
        layout.addLayout(top)

        form = QFormLayout()
        self.badge_scan_edit = QLineEdit()
        self.badge_scan_edit.setPlaceholderText("Dienstausweis / Mitarbeiter-Badge scannen oder eingeben...")

        self.asset_scan_edit = QLineEdit()
        self.asset_scan_edit.setPlaceholderText(f"{self.main_asset_label} (QR/Barcode) scannen...")

        self.seal_scan_edit = QLineEdit()
        self.seal_scan_edit.setPlaceholderText("Einmal-Plombe (Präfix/AIM-ID oder ungebrochene Sofort-Rückgabe)...")

        self.assign_tour_chk = QCheckBox("Tour zuordnen")
        self.assign_tour_chk.setChecked(False)
        self.tour_combo = QComboBox()
        self.tour_combo.setEnabled(False)
        self.assign_tour_chk.toggled.connect(self.tour_combo.setEnabled)

        self.status_cb = QComboBox()
        self.status_cb.addItems(["ausgegeben", "zurückgegeben", "gesperrt / in Werkstatt", "in Klärung"])

        form.addRow("Dienstausweis:", self.badge_scan_edit)
        form.addRow("Objekt / Kennung:", self.asset_scan_edit)
        form.addRow("Einmal-Plombe:", self.seal_scan_edit)
        form.addRow("", self.assign_tour_chk)
        form.addRow("Tour:", self.tour_combo)
        form.addRow("Vorgangsstatus:", self.status_cb)
        layout.addLayout(form)

        self.key_select_cb = QComboBox()
        form.addRow("Schlüssel / Bestandsobjekt:", self.key_select_cb)
        self.btn_book = QPushButton("Bewegung verbuchen")
        self.btn_book.clicked.connect(self._on_book_clicked)
        layout.addWidget(self.btn_book)
        self.on_book_cb = None
        self.history_table = QTableWidget(0, 6)
        self.history_table.setHorizontalHeaderLabels(["Zeitpunkt", "Schlüssel / Objekt", "Aktion", "Mitarbeiter", "Tour", "Plombe / Hinweis"])
        self.history_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(QLabel("Bewegungshistorie:"))
        layout.addWidget(self.history_table, 1)
        self.mode_info_lbl = QLabel("")
        self.mode_info_lbl.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(self.mode_info_lbl)
        self.set_dynamic_labels(main_asset_label, serial_field_label, require_item_scan_on_return)

    def set_dynamic_labels(self, main_asset_label: str, serial_field_label: str, require_item_scan: bool) -> None:
        self.main_asset_label = main_asset_label or "Hauptobjekt"
        self.serial_field_label = serial_field_label or "zugehörige Seriennummer"
        self.require_item_scan_on_return = bool(require_item_scan)
        self.btn_mode_main.setText(self.main_asset_label)
        self.btn_mode_serial.setText(self.serial_field_label)
        self.mode_info_lbl.setText(
            "Einzelscan-Pflicht bei Rückgabe: AKTIV"
            if self.require_item_scan_on_return
            else "Rückgabe-Modus: Hauptobjekt scannen + ggf. neue Plombe (Einzelscan optional)"
        )

    def _switch_mode(self, mode: str) -> None:
        is_main = mode == "main"
        self.btn_mode_main.setChecked(is_main)
        self.btn_mode_serial.setChecked(not is_main)
        self.seal_scan_edit.setEnabled(is_main)
        self.asset_scan_edit.setPlaceholderText(
            f"{self.main_asset_label} (QR/Barcode) scannen..." if is_main else f"{self.serial_field_label} scannen..."
        )

    def _open_incident_dialog(self) -> None:
        is_serial_mode = self.btn_mode_serial.isChecked()
        dlg = IncidentReportDialog(
            app_title=self.app_title,
            default_report_type="Mängelanzeige",
            serial_label=self.serial_field_label if is_serial_mode else self.main_asset_label,
            serial_value=self.asset_scan_edit.text().strip(),
            employee_label=self.badge_scan_edit.text().strip(),
            tour_ref=self.tour_combo.currentText() if self.assign_tour_chk.isChecked() else "",
            parent=self,
        )
        dlg.exec()

    def load_keys_and_history(self, keys: List[Dict[str, Any]], movements: List[Dict[str, Any]]) -> None:
        self.key_select_cb.clear()
        for k in keys or []:
            lbl = f"{k.get('serial_number') or ''} – {k.get('name') or ''} [{k.get('status') or ''}]".strip(" –")
            self.key_select_cb.addItem(lbl, k.get("id"))
        self.history_table.setRowCount(len(movements or []))
        for r_idx, m in enumerate(movements or []):
            vals = [
                str(m.get("occurred_at") or ""),
                f"{m.get('key_code') or ''} {m.get('key_name') or ''}".strip(),
                str(m.get("action") or ""),
                str(m.get("employee_label") or ""),
                str(m.get("tour_ref") or ""),
                f"{m.get('seal_code') or ''} {m.get('note') or ''}".strip(),
            ]
            for c_idx, txt in enumerate(vals):
                self.history_table.setItem(r_idx, c_idx, QTableWidgetItem(txt))
        self.history_table.resizeColumnsToContents()
        for col in range(self.history_table.columnCount()):
            if self.history_table.columnWidth(col) < 130:
                self.history_table.setColumnWidth(col, 130)

    def _on_book_clicked(self) -> None:
        if self.on_book_cb is None:
            return
        kid = self.key_select_cb.currentData()
        if kid is None:
            QMessageBox.warning(self, "Ausgabe / Rücknahme", "Bitte zuerst einen Schlüssel / ein Objekt auswählen.")
            return
        self.on_book_cb(
            int(kid),
            self.status_cb.currentText(),
            self.badge_scan_edit.text().strip(),
            self.tour_combo.currentText() if self.assign_tour_chk.isChecked() else "",
            self.seal_scan_edit.text().strip(),
            self.asset_scan_edit.text().strip(),
        )
