from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config import ABWESENHEITS_TYPEN, FUEL_TYPES_CONFIG


class FleetManagerWidget(QWidget):
    """Reiner Fuhrparkbereich: Fahrzeuge, KM-Stand, Kostenstellen sowie Kraftstoff / AdBlue."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        title = QLabel("Fuhrparkverwaltung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        form = QFormLayout()
        self.plate_edit = QLineEdit()
        self.plate_edit.setPlaceholderText("z. B. C-SD 204")

        self.odometer_spin = QSpinBox()
        self.odometer_spin.setRange(0, 2_000_000)
        self.odometer_spin.setSuffix(" km")

        self.cost_center_edit = QLineEdit()
        self.cost_center_edit.setPlaceholderText("Kostenstelle (intern / extern)")

        self.fuel_cb = QComboBox()
        for key, spec in FUEL_TYPES_CONFIG.items():
            self.fuel_cb.addItem(spec["label"], key)
        self.fuel_cb.currentIndexChanged.connect(self._on_fuel_changed)

        self.qty_spin = QDoubleSpinBox()
        self.qty_spin.setRange(0.0, 5000.0)
        self.qty_spin.setDecimals(2)

        self.unit_cb = QComboBox()
        self.price_spin = QDoubleSpinBox()
        self.price_spin.setRange(0.0, 50000.0)
        self.price_spin.setDecimals(2)
        self.price_spin.setSuffix(" EUR")

        self.adblue_qty = QDoubleSpinBox()
        self.adblue_qty.setRange(0.0, 500.0)
        self.adblue_qty.setDecimals(2)
        self.adblue_qty.setSuffix(" L")

        self.adblue_price = QDoubleSpinBox()
        self.adblue_price.setRange(0.0, 5000.0)
        self.adblue_price.setDecimals(2)
        self.adblue_price.setSuffix(" EUR")

        form.addRow("Kennzeichen:", self.plate_edit)
        form.addRow("KM-Stand:", self.odometer_spin)
        form.addRow("Kostenstelle:", self.cost_center_edit)
        form.addRow("Treibstoff-/Energieart:", self.fuel_cb)
        form.addRow("Menge:", self.qty_spin)
        form.addRow("Einheit:", self.unit_cb)
        form.addRow("Gesamtpreis Kraftstoff/Strom:", self.price_spin)
        form.addRow("AdBlue-Menge (eigene Zeile):", self.adblue_qty)
        form.addRow("AdBlue-Gesamtpreis:", self.adblue_price)
        layout.addLayout(form)

        self.fleet_table = QTableWidget(0, 6)
        self.fleet_table.setHorizontalHeaderLabels(["Kennzeichen", "KM-Stand", "Kostenstelle", "Treibstoff/Energie", "Menge", "AdBlue"])
        layout.addWidget(self.fleet_table, 1)

        self._on_fuel_changed()

    def _on_fuel_changed(self) -> None:
        key = self.fuel_cb.currentData() or "diesel"
        spec = FUEL_TYPES_CONFIG.get(key, FUEL_TYPES_CONFIG["diesel"])
        self.unit_cb.clear()
        self.unit_cb.addItems(spec["units"])
        self.unit_cb.setCurrentText(spec["default_unit"])


class TourPlanningWidget(QWidget):
    """Tourenplanung: Betriebswoche Mo 06:00 bis Mo 05:59, Nachlaufzeit & 4-stufige Verspätungsampel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        title = QLabel("Tourenplanung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        form = QFormLayout()
        self.tour_name_edit = QLineEdit()
        self.tour_name_edit.setPlaceholderText("Tourenbezeichnung / Linie...")
        self.buffer_spin = QSpinBox()
        self.buffer_spin.setRange(0, 180)
        self.buffer_spin.setSuffix(" Min Nachlauf vor Ausstempeln")
        form.addRow("Tour:", self.tour_name_edit)
        form.addRow("Touren-Nachlaufzeit:", self.buffer_spin)
        layout.addLayout(form)

        info = QLabel(
            "Betriebswoche: Mo 06:00 bis Mo 05:59 · Verspätungsampel: "
            "Grün <= +10 Min · Gelb <= +30 Min · Hellrot <= +45 Min · Tiefrot > +45 Min."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(info)

        self.tours_table = QTableWidget(0, 6)
        self.tours_table.setHorizontalHeaderLabels(["Tour", "Schicht (F/S/N)", "Geplant", "Ist / Ende", "Nachlauf", "Ampel"])
        layout.addWidget(self.tours_table, 1)


class KeyManagementWidget(QWidget):
    """Eigene Schlüsselverwaltung: Schlüssel / Schließfächer, Bestände, Zuordnung & Sperren."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        title = QLabel("Schlüsselverwaltung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        form = QFormLayout()
        self.key_code_edit = QLineEdit()
        self.key_code_edit.setPlaceholderText("Schlüssel-Nr. / Fach / Barcode...")
        self.key_title_edit = QLineEdit()
        self.key_title_edit.setPlaceholderText("Bezeichnung (z. B. Tresor / Tor / Fahrzeugschlüssel)...")
        self.key_status_cb = QComboBox()
        self.key_status_cb.addItems(["verfügbar", "ausgegeben", "gesperrt", "verloren / in Klärung"])
        form.addRow("Schlüsselkennung:", self.key_code_edit)
        form.addRow("Bezeichnung:", self.key_title_edit)
        form.addRow("Status:", self.key_status_cb)
        layout.addLayout(form)

        self.keys_table = QTableWidget(0, 5)
        self.keys_table.setHorizontalHeaderLabels(["Kennung", "Bezeichnung", "Status", "Zugewiesen an", "Hinweis"])
        layout.addWidget(self.keys_table, 1)


class PlanningWidget(QWidget):
    """Dienst- & Urlaubsplanung: Schicht- und Abwesenheitsübersicht."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        title = QLabel("Dienst- & Urlaubsplanung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        top = QHBoxLayout()
        self.absence_type_cb = QComboBox()
        self.absence_type_cb.addItems(ABWESENHEITS_TYPEN)
        self.shift_band_cb = QComboBox()
        self.shift_band_cb.addItems(["Früh (F)", "Spät (S)", "Nacht (N)", "Abwesenheit"])
        top.addWidget(QLabel("Schichtband:"))
        top.addWidget(self.shift_band_cb)
        top.addWidget(QLabel("Abwesenheit:"))
        top.addWidget(self.absence_type_cb)
        top.addStretch()
        layout.addLayout(top)

        self.plan_table = QTableWidget(0, 5)
        self.plan_table.setHorizontalHeaderLabels(["Personal-Nr.", "Mitarbeiter", "Standort", "Standard-Bereich", "Planung / Status"])
        layout.addWidget(self.plan_table, 1)


class EmployeeMatrixTabWidget(QWidget):
    """Tab 2 bei den Personalstammdaten: Wann ein Mitarbeiter eingesetzt werden kann/darf (F/S/N + Zeitfenster)."""

    def __init__(self, on_save_cb: Optional[Callable[[int, Dict[str, Any]], None]] = None, parent=None):
        super().__init__(parent)
        self._on_save_cb = on_save_cb
        self._rows_data: List[Dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(10)

        hint = QLabel(
            "Einsatzmatrix (wann Mitarbeiter eingesetzt werden können/dürfen): "
            "F = Früh, S = Spät, N = Nacht für Mo–So sowie optionale Zeitfenster / Hinweise."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(hint)

        self.matrix_table = QTableWidget(0, 11)
        self.matrix_table.setHorizontalHeaderLabels([
            "Mitarbeiter",
            "Mo (F/S/N)",
            "Di (F/S/N)",
            "Mi (F/S/N)",
            "Do (F/S/N)",
            "Fr (F/S/N)",
            "Sa (F/S/N)",
            "So (F/S/N)",
            "Frühester Start",
            "Spätestes Ende",
            "Einsatzhinweis / Attest",
        ])
        layout.addWidget(self.matrix_table, 1)

        btn_row = QHBoxLayout()
        self.btn_save = QPushButton("Ausgewählte Zeile in Einsatzmatrix speichern")
        self.btn_save.clicked.connect(self._emit_save_selected)
        btn_row.addWidget(self.btn_save)
        btn_row.addStretch()
        layout.addLayout(btn_row)

    def load_rows(self, items: List[Dict[str, Any]]) -> None:
        self._rows_data = list(items or [])
        self.matrix_table.setRowCount(len(self._rows_data))
        days = ["mo", "di", "mi", "do", "fr", "sa", "so"]
        for r_idx, item in enumerate(self._rows_data):
            emp_lbl = f"{item.get('pos_nr') or ''} – {item.get('nachname')}, {item.get('vorname')}".strip(" –")
            it_emp = QTableWidgetItem(emp_lbl)
            it_emp.setFlags(it_emp.flags() & ~Qt.ItemIsEditable)
            self.matrix_table.setItem(r_idx, 0, it_emp)

            for d_idx, d_key in enumerate(days, start=1):
                active_flags = []
                if int(item.get(f"{d_key}_f", 1) or 0):
                    active_flags.append("F")
                if int(item.get(f"{d_key}_s", 1) or 0):
                    active_flags.append("S")
                if int(item.get(f"{d_key}_n", 1) or 0):
                    active_flags.append("N")
                self.matrix_table.setItem(r_idx, d_idx, QTableWidgetItem("/".join(active_flags) if active_flags else "-"))

            self.matrix_table.setItem(r_idx, 8, QTableWidgetItem(str(item.get("earliest_start") or "")))
            self.matrix_table.setItem(r_idx, 9, QTableWidgetItem(str(item.get("latest_end") or "")))
            self.matrix_table.setItem(r_idx, 10, QTableWidgetItem(str(item.get("medical_notes") or "")))
        self.matrix_table.resizeColumnsToContents()

    def _emit_save_selected(self) -> None:
        if not self._on_save_cb:
            return
        rows = sorted({idx.row() for idx in self.matrix_table.selectedIndexes()})
        if not rows:
            return
        r = rows[0]
        if r >= len(self._rows_data):
            return
        emp_id = int(self._rows_data[r]["employee_id"])
        days = ["mo", "di", "mi", "do", "fr", "sa", "so"]
        payload: Dict[str, Any] = {}
        for d_idx, d_key in enumerate(days, start=1):
            cell_it = self.matrix_table.item(r, d_idx)
            raw = (cell_it.text() if cell_it else "").upper()
            payload[f"{d_key}_f"] = 1 if "F" in raw else 0
            payload[f"{d_key}_s"] = 1 if "S" in raw else 0
            payload[f"{d_key}_n"] = 1 if "N" in raw else 0
        payload["earliest_start"] = (self.matrix_table.item(r, 8).text() if self.matrix_table.item(r, 8) else "").strip()
        payload["latest_end"] = (self.matrix_table.item(r, 9).text() if self.matrix_table.item(r, 9) else "").strip()
        payload["medical_notes"] = (self.matrix_table.item(r, 10).text() if self.matrix_table.item(r, 10) else "").strip()
        self._on_save_cb(emp_id, payload)
