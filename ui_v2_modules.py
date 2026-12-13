from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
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
    """Fuhrparkverwaltung: Fahrzeuge anlegen/pflegen + Tank-/Kostenbelege (inkl. AdBlue) übernehmen."""

    def __init__(
        self,
        on_save_vehicle_cb: Optional[Callable[[Dict[str, Any], Optional[int]], None]] = None,
        on_delete_vehicle_cb: Optional[Callable[[int], None]] = None,
        on_save_expense_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._on_save_vehicle_cb = on_save_vehicle_cb
        self._on_delete_vehicle_cb = on_delete_vehicle_cb
        self._on_save_expense_cb = on_save_expense_cb
        self._vehicles: List[Dict[str, Any]] = []
        self._editing_vehicle_id: Optional[int] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Fuhrparkverwaltung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        top_boxes = QHBoxLayout()

        # Box 1: Fahrzeug anlegen / bearbeiten
        veh_box = QGroupBox("Fahrzeug anlegen / Stammdaten")
        veh_form = QFormLayout(veh_box)
        self.plate_edit = QLineEdit()
        self.plate_edit.setPlaceholderText("z. B. C-SD 204")
        self.wclass_edit = QLineEdit()
        self.wclass_edit.setPlaceholderText("z. B. <=3,5t / >3,5t")
        self.zgg_spin = QSpinBox()
        self.zgg_spin.setRange(500, 44000)
        self.zgg_spin.setSingleStep(100)
        self.zgg_spin.setSuffix(" kg")
        self.zgg_spin.setValue(3500)
        self.odo_spin = QSpinBox()
        self.odo_spin.setRange(0, 2_500_000)
        self.odo_spin.setSuffix(" km")
        self.status_cb = QComboBox()
        self.status_cb.addItems(["einsatzbereit", "Werkstatt / Wartung", "Leihfahrzeug", "gesperrt"])

        veh_form.addRow("Kennzeichen*:", self.plate_edit)
        veh_form.addRow("Gewichtsklasse:", self.wclass_edit)
        veh_form.addRow("zGG:", self.zgg_spin)
        veh_form.addRow("Aktueller KM-Stand:", self.odo_spin)
        veh_form.addRow("Status:", self.status_cb)

        veh_btns = QHBoxLayout()
        self.btn_save_veh = QPushButton("Fahrzeug speichern")
        self.btn_save_veh.clicked.connect(self._emit_save_vehicle)
        self.btn_clear_veh = QPushButton("Neu / Leeren")
        self.btn_clear_veh.clicked.connect(self.clear_vehicle_form)
        self.btn_del_veh = QPushButton("Fahrzeug löschen")
        self.btn_del_veh.clicked.connect(self._emit_delete_vehicle)
        veh_btns.addWidget(self.btn_save_veh)
        veh_btns.addWidget(self.btn_clear_veh)
        veh_btns.addWidget(self.btn_del_veh)
        veh_form.addRow(veh_btns)

        # Box 2: Tank- & Kostenbeleg erfassen + übernehmen
        exp_box = QGroupBox("Tank- / Lade- & AdBlue-Beleg erfassen")
        exp_form = QFormLayout(exp_box)
        self.exp_vehicle_cb = QComboBox()
        self.exp_odo_spin = QSpinBox()
        self.exp_odo_spin.setRange(0, 2_500_000)
        self.exp_odo_spin.setSuffix(" km")
        self.cc_code_edit = QLineEdit()
        self.cc_code_edit.setPlaceholderText("Kostenstellen-Nr.")
        self.cc_label_edit = QLineEdit()
        self.cc_label_edit.setPlaceholderText("Kostenstellen-Bezeichnung")
        self.ext_cc_chk = QCheckBox("Fremd-Kostenstelle")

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

        exp_form.addRow("Fahrzeug:", self.exp_vehicle_cb)
        exp_form.addRow("KM-Stand bei Beleg:", self.exp_odo_spin)
        exp_form.addRow("Kostenstelle:", self.cc_code_edit)
        exp_form.addRow("KSt-Bezeichnung:", self.cc_label_edit)
        exp_form.addRow("", self.ext_cc_chk)
        exp_form.addRow("Treibstoff / Energie:", self.fuel_cb)
        exp_form.addRow("Menge / Einheit:", self._qty_unit_row())
        exp_form.addRow("Betrag Kraftstoff/Strom:", self.price_spin)
        exp_form.addRow("AdBlue-Menge:", self.adblue_qty)
        exp_form.addRow("AdBlue-Betrag:", self.adblue_price)

        self.btn_take_expense = QPushButton("Belegdaten übernehmen")
        self.btn_take_expense.clicked.connect(self._emit_save_expense)
        exp_form.addRow(self.btn_take_expense)

        top_boxes.addWidget(veh_box, 1)
        top_boxes.addWidget(exp_box, 1)
        layout.addLayout(top_boxes)

        layout.addWidget(QLabel("Fahrzeugbestand (Doppelklick zum Bearbeiten):"))
        self.vehicles_table = QTableWidget(0, 6)
        self.vehicles_table.setHorizontalHeaderLabels(["Kennzeichen", "Gewichtsklasse", "zGG", "KM-Stand", "Status", "Kraftstoff"])
        self.vehicles_table.cellDoubleClicked.connect(self._on_vehicle_row_double_click)
        layout.addWidget(self.vehicles_table, 1)

        layout.addWidget(QLabel("Erfasste Tank- / Kostenbelege:"))
        self.expenses_table = QTableWidget(0, 6)
        self.expenses_table.setHorizontalHeaderLabels(["Beleg", "Fahrzeug", "KM-Stand", "Kraftstoff / Menge", "Betrag", "AdBlue"])
        layout.addWidget(self.expenses_table, 1)

        self._on_fuel_changed()

    def _qty_unit_row(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.qty_spin, 1)
        h.addWidget(self.unit_cb)
        return w

    def _on_fuel_changed(self) -> None:
        key = self.fuel_cb.currentData() or "diesel"
        spec = FUEL_TYPES_CONFIG.get(key, FUEL_TYPES_CONFIG["diesel"])
        self.unit_cb.clear()
        self.unit_cb.addItems(spec["units"])
        self.unit_cb.setCurrentText(spec["default_unit"])

    def clear_vehicle_form(self) -> None:
        self._editing_vehicle_id = None
        self.plate_edit.clear()
        self.wclass_edit.clear()
        self.zgg_spin.setValue(3500)
        self.odo_spin.setValue(0)
        self.status_cb.setCurrentIndex(0)
        self.btn_save_veh.setText("Fahrzeug speichern")

    def load_data(self, vehicles: List[Dict[str, Any]], expenses: List[Dict[str, Any]]) -> None:
        self._vehicles = list(vehicles or [])
        cur_veh_id = self.exp_vehicle_cb.currentData()
        self.exp_vehicle_cb.clear()
        self.vehicles_table.setRowCount(len(self._vehicles))
        for r_idx, v in enumerate(self._vehicles):
            self.exp_vehicle_cb.addItem(f"{v.get('license_plate')} ({int(v.get('odometer_km') or 0)} km)", v["id"])
            vals = [
                str(v.get("license_plate") or ""),
                str(v.get("weight_class") or ""),
                f"{int(v.get('zgg_kg') or 0)} kg",
                f"{int(v.get('odometer_km') or 0)} km",
                str(v.get("status") or ""),
                str(v.get("default_fuel_type") or ""),
            ]
            for c_idx, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, v["id"])
                self.vehicles_table.setItem(r_idx, c_idx, it)
        if cur_veh_id is not None:
            idx = self.exp_vehicle_cb.findData(cur_veh_id)
            if idx >= 0:
                self.exp_vehicle_cb.setCurrentIndex(idx)
        self.vehicles_table.resizeColumnsToContents()

        exps = list(expenses or [])
        self.expenses_table.setRowCount(len(exps))
        for r_idx, ex in enumerate(exps):
            vals = [
                f"#{ex.get('id')} ({ex.get('occurred_at') or ''})",
                str(ex.get("license_plate") or ""),
                f"{int(ex.get('odometer_km') or 0)} km",
                f"{float(ex.get('fuel_qty') or 0.0):.2f} {ex.get('fuel_unit') or 'L'}",
                f"{float(ex.get('fuel_price') or 0.0):.2f} EUR",
                f"{float(ex.get('adblue_qty') or 0.0):.2f} L / {float(ex.get('adblue_price') or 0.0):.2f} EUR",
            ]
            for c_idx, txt in enumerate(vals):
                self.expenses_table.setItem(r_idx, c_idx, QTableWidgetItem(txt))
        self.expenses_table.resizeColumnsToContents()

    def _on_vehicle_row_double_click(self, row: int, col: int) -> None:
        if 0 <= row < len(self._vehicles):
            v = self._vehicles[row]
            self._editing_vehicle_id = int(v["id"])
            self.plate_edit.setText(str(v.get("license_plate") or ""))
            self.wclass_edit.setText(str(v.get("weight_class") or ""))
            self.zgg_spin.setValue(int(v.get("zgg_kg") or 3500))
            self.odo_spin.setValue(int(v.get("odometer_km") or 0))
            self.status_cb.setCurrentText(str(v.get("status") or "einsatzbereit"))
            self.btn_save_veh.setText("Fahrzeug aktualisieren")

    def _emit_save_vehicle(self) -> None:
        if not self._on_save_vehicle_cb:
            return
        self._on_save_vehicle_cb(
            {
                "license_plate": self.plate_edit.text().strip(),
                "weight_class": self.wclass_edit.text().strip(),
                "zgg_kg": self.zgg_spin.value(),
                "odometer_km": self.odo_spin.value(),
                "status": self.status_cb.currentText(),
                "default_fuel_type": self.fuel_cb.currentData() or "diesel",
            },
            self._editing_vehicle_id,
        )

    def _emit_delete_vehicle(self) -> None:
        if not self._on_delete_vehicle_cb:
            return
        rows = sorted({idx.row() for idx in self.vehicles_table.selectedIndexes()})
        if not rows:
            return
        it = self.vehicles_table.item(rows[0], 0)
        vid = it.data(Qt.UserRole) if it else None
        if vid:
            self._on_delete_vehicle_cb(int(vid))

    def _emit_save_expense(self) -> None:
        if not self._on_save_expense_cb:
            return
        self._on_save_expense_cb(
            {
                "vehicle_id": self.exp_vehicle_cb.currentData(),
                "odometer_km": self.exp_odo_spin.value(),
                "cost_center_code": self.cc_code_edit.text().strip(),
                "cost_center_label": self.cc_label_edit.text().strip(),
                "is_external_cost_center": self.ext_cc_chk.isChecked(),
                "fuel_type": self.fuel_cb.currentData() or "diesel",
                "quantity": self.qty_spin.value(),
                "quantity_unit": self.unit_cb.currentText(),
                "total_price": self.price_spin.value(),
                "adblue_qty": self.adblue_qty.value(),
                "adblue_price": self.adblue_price.value(),
            }
        )


class TourPlanningWidget(QWidget):
    """Tourenplanung: Touren anlegen/bearbeiten/löschen, Betriebswoche Mo 06:00 bis Mo 05:59 & Nachlaufzeit."""

    def __init__(
        self,
        on_save_tour_cb: Optional[Callable[[Dict[str, Any], Optional[int]], None]] = None,
        on_delete_tour_cb: Optional[Callable[[int], None]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._on_save_tour_cb = on_save_tour_cb
        self._on_delete_tour_cb = on_delete_tour_cb
        self._tours: List[Dict[str, Any]] = []
        self._editing_tour_id: Optional[int] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Tourenplanung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        form = QFormLayout()
        self.tour_code_edit = QLineEdit()
        self.tour_code_edit.setPlaceholderText("z. B. T-101")
        self.tour_name_edit = QLineEdit()
        self.tour_name_edit.setPlaceholderText("Tourenbezeichnung / Linie...")
        self.band_cb = QComboBox()
        self.band_cb.addItems(["F", "S", "N"])
        self.start_edit = QLineEdit("06:00")
        self.end_edit = QLineEdit("14:00")
        self.buffer_spin = QSpinBox()
        self.buffer_spin.setRange(0, 180)
        self.buffer_spin.setSuffix(" Min Nachlauf vor Ausstempeln")
        self.crew_spin = QSpinBox()
        self.crew_spin.setRange(1, 10)
        self.crew_spin.setValue(2)

        form.addRow("Kürzel:", self.tour_code_edit)
        form.addRow("Tourname*:", self.tour_name_edit)
        form.addRow("Schichtband (F/S/N):", self.band_cb)
        form.addRow("Geplant Start:", self.start_edit)
        form.addRow("Geplant Ende:", self.end_edit)
        form.addRow("Touren-Nachlaufzeit:", self.buffer_spin)
        form.addRow("Besatzung:", self.crew_spin)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.btn_save = QPushButton("Tour anlegen / speichern")
        self.btn_save.clicked.connect(self._emit_save)
        self.btn_clear = QPushButton("Neu / Leeren")
        self.btn_clear.clicked.connect(self.clear_form)
        self.btn_del = QPushButton("Tour löschen")
        self.btn_del.clicked.connect(self._emit_delete)
        btn_row.addWidget(self.btn_save)
        btn_row.addWidget(self.btn_clear)
        btn_row.addWidget(self.btn_del)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        info = QLabel(
            "Betriebswoche: Mo 06:00 bis Mo 05:59 · Verspätungsampel: "
            "Grün <= +10 Min · Gelb <= +30 Min · Hellrot <= +45 Min · Tiefrot > +45 Min."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(info)

        self.tours_table = QTableWidget(0, 6)
        self.tours_table.setHorizontalHeaderLabels(["Kürzel", "Tour", "Schicht", "Geplant", "Nachlauf", "Besatzung"])
        self.tours_table.cellDoubleClicked.connect(self._on_row_double_click)
        layout.addWidget(self.tours_table, 1)

    def clear_form(self) -> None:
        self._editing_tour_id = None
        self.tour_code_edit.clear()
        self.tour_name_edit.clear()
        self.band_cb.setCurrentIndex(0)
        self.start_edit.setText("06:00")
        self.end_edit.setText("14:00")
        self.buffer_spin.setValue(0)
        self.crew_spin.setValue(2)
        self.btn_save.setText("Tour anlegen / speichern")

    def load_tours(self, tours: List[Dict[str, Any]]) -> None:
        self._tours = list(tours or [])
        self.tours_table.setRowCount(len(self._tours))
        for r_idx, t in enumerate(self._tours):
            vals = [
                str(t.get("code") or ""),
                str(t.get("name") or ""),
                str(t.get("shift_band") or ""),
                f"{t.get('planned_start') or ''} - {t.get('planned_end') or ''}",
                f"{int(t.get('post_tour_buffer_min') or 0)} Min",
                str(t.get("required_crew") or 2),
            ]
            for c_idx, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, t["id"])
                self.tours_table.setItem(r_idx, c_idx, it)
        self.tours_table.resizeColumnsToContents()

    def _on_row_double_click(self, row: int, col: int) -> None:
        if 0 <= row < len(self._tours):
            t = self._tours[row]
            self._editing_tour_id = int(t["id"])
            self.tour_code_edit.setText(str(t.get("code") or ""))
            self.tour_name_edit.setText(str(t.get("name") or ""))
            self.band_cb.setCurrentText(str(t.get("shift_band") or "F"))
            self.start_edit.setText(str(t.get("planned_start") or "06:00"))
            self.end_edit.setText(str(t.get("planned_end") or "14:00"))
            self.buffer_spin.setValue(int(t.get("post_tour_buffer_min") or 0))
            self.crew_spin.setValue(int(t.get("required_crew") or 2))
            self.btn_save.setText("Tour aktualisieren")

    def _emit_save(self) -> None:
        if not self._on_save_tour_cb:
            return
        self._on_save_tour_cb(
            {
                "code": self.tour_code_edit.text().strip(),
                "name": self.tour_name_edit.text().strip(),
                "shift_band": self.band_cb.currentText(),
                "planned_start": self.start_edit.text().strip(),
                "planned_end": self.end_edit.text().strip(),
                "post_tour_buffer_min": self.buffer_spin.value(),
                "required_crew": self.crew_spin.value(),
            },
            self._editing_tour_id,
        )

    def _emit_delete(self) -> None:
        if not self._on_delete_tour_cb:
            return
        rows = sorted({idx.row() for idx in self.tours_table.selectedIndexes()})
        if not rows:
            return
        it = self.tours_table.item(rows[0], 0)
        tid = it.data(Qt.UserRole) if it else None
        if tid:
            self._on_delete_tour_cb(int(tid))


class KeyManagementWidget(QWidget):
    """Schlüsselverwaltung: Schlüssel anlegen/bearbeiten/löschen, Status & Hinweise."""

    def __init__(
        self,
        on_save_key_cb: Optional[Callable[[Dict[str, Any], Optional[int]], None]] = None,
        on_delete_key_cb: Optional[Callable[[int], None]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._on_save_key_cb = on_save_key_cb
        self._on_delete_key_cb = on_delete_key_cb
        self._keys: List[Dict[str, Any]] = []
        self._editing_key_id: Optional[int] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        self.title_lbl = QLabel("Schlüsselverwaltung")
        self.title_lbl.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(self.title_lbl)

        form = QFormLayout()
        self.key_code_edit = QLineEdit()
        self.key_code_edit.setPlaceholderText("Schlüssel-Nr. / Fach / Barcode...")
        self.key_title_edit = QLineEdit()
        self.key_title_edit.setPlaceholderText("Bezeichnung (z. B. Tresor / Tor / Fahrzeugschlüssel)*...")
        self.key_status_cb = QComboBox()
        self.key_status_cb.addItems(["verfügbar", "ausgegeben", "gesperrt", "verloren / in Klärung"])
        self.key_notes_edit = QLineEdit()
        self.key_notes_edit.setPlaceholderText("Hinweis / Zuordnung / Schließfach...")

        form.addRow("Schlüsselkennung:", self.key_code_edit)
        form.addRow("Bezeichnung*:", self.key_title_edit)
        form.addRow("Status:", self.key_status_cb)
        form.addRow("Hinweis:", self.key_notes_edit)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.btn_save = QPushButton("Schlüssel anlegen / speichern")
        self.btn_save.clicked.connect(self._emit_save)
        self.btn_clear = QPushButton("Neu / Leeren")
        self.btn_clear.clicked.connect(self.clear_form)
        self.btn_del = QPushButton("Schlüssel löschen")
        self.btn_del.clicked.connect(self._emit_delete)
        btn_row.addWidget(self.btn_save)
        btn_row.addWidget(self.btn_clear)
        btn_row.addWidget(self.btn_del)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self.keys_table = QTableWidget(0, 4)
        self.keys_table.setHorizontalHeaderLabels(["Kennung", "Bezeichnung", "Status", "Hinweis"])
        self.keys_table.cellDoubleClicked.connect(self._on_row_double_click)
        layout.addWidget(self.keys_table, 1)

    def set_module_label(self, label: str) -> None:
        clean = (label or '').strip() or 'Schlüsselverwaltung'
        self.title_lbl.setText(clean)
        self.btn_save.setText('Eintrag anlegen / speichern' if self._editing_key_id is None else 'Eintrag aktualisieren')
        self.btn_del.setText('Eintrag löschen')

    def clear_form(self) -> None:
        self._editing_key_id = None
        self.key_code_edit.clear()
        self.key_title_edit.clear()
        self.key_status_cb.setCurrentIndex(0)
        self.key_notes_edit.clear()
        self.btn_save.setText("Schlüssel anlegen / speichern")

    def load_keys(self, keys: List[Dict[str, Any]]) -> None:
        self._keys = list(keys or [])
        self.keys_table.setRowCount(len(self._keys))
        for r_idx, k in enumerate(self._keys):
            vals = [
                str(k.get("serial_number") or ""),
                str(k.get("name") or ""),
                str(k.get("status") or ""),
                str(k.get("notes") or ""),
            ]
            for c_idx, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, k["id"])
                self.keys_table.setItem(r_idx, c_idx, it)
        self.keys_table.resizeColumnsToContents()

    def _on_row_double_click(self, row: int, col: int) -> None:
        if 0 <= row < len(self._keys):
            k = self._keys[row]
            self._editing_key_id = int(k["id"])
            self.key_code_edit.setText(str(k.get("serial_number") or ""))
            self.key_title_edit.setText(str(k.get("name") or ""))
            self.key_status_cb.setCurrentText(str(k.get("status") or "verfügbar"))
            self.key_notes_edit.setText(str(k.get("notes") or ""))
            self.btn_save.setText("Schlüssel aktualisieren")

    def _emit_save(self) -> None:
        if not self._on_save_key_cb:
            return
        self._on_save_key_cb(
            {
                "serial_number": self.key_code_edit.text().strip(),
                "name": self.key_title_edit.text().strip(),
                "status": self.key_status_cb.currentText(),
                "notes": self.key_notes_edit.text().strip(),
            },
            self._editing_key_id,
        )

    def _emit_delete(self) -> None:
        if not self._on_delete_key_cb:
            return
        rows = sorted({idx.row() for idx in self.keys_table.selectedIndexes()})
        if not rows:
            return
        it = self.keys_table.item(rows[0], 0)
        kid = it.data(Qt.UserRole) if it else None
        if kid:
            self._on_delete_key_cb(int(kid))


class PlanningWidget(QWidget):
    """Dienst- & Urlaubsplanung: Schicht- und Abwesenheitsübersicht."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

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


class CompatibilityMatrixTabWidget(QWidget):
    """Kompatibilitätsmatrix: links & oben Namen, Abteilungsfilter inkl. 'Alle', grüner Haken / gelber Kreis / rotes Kreuz."""

    CYCLE_ORDER = ["ok", "qual", "conflict"]
    STATE_DISPLAY = {
        "ok": ("✓", "#DCFCE7", "#14532D", "Grüner Haken: Passt"),
        "qual": ("◐", "#FEF08A", "#713F12", "Gelber Kreis: Qualifikation / Hinweis"),
        "conflict": ("✕", "#FECACA", "#7F1D1D", "Rotes Kreuz: Konflikt"),
    }

    def __init__(self, on_save_cell_cb=None, parent=None):
        super().__init__(parent)
        self._on_save_cell_cb = on_save_cell_cb
        self._all_emps = []
        self._filtered_emps = []
        self._pairs = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(10)

        top = QHBoxLayout()
        top.addWidget(QLabel("Abteilung / Bereich:"))
        self.dept_filter_cb = QComboBox()
        self.dept_filter_cb.addItem("Alle")
        self.dept_filter_cb.currentTextChanged.connect(self._apply_filter)
        top.addWidget(self.dept_filter_cb)

        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("Optionaler Grund (z. B. Qualifikation oder Konflikt)...")
        top.addWidget(QLabel("Grund:"))
        top.addWidget(self.reason_edit, 1)

        self.btn_save = QPushButton("Matrix-Änderung speichern")
        self.btn_save.clicked.connect(self._emit_save)
        top.addWidget(self.btn_save)
        layout.addLayout(top)

        hint = QLabel(
            "Klick auf eine Zelle wechselt zwischen ✓ (grüner Haken), ◐ (gelber Kreis) und ✕ (rotes Kreuz) "
            "und spiegelt A ↔ B automatisch. Mit 'Alle' lassen sich Mitarbeitende verschiedener Abteilungen kombinieren."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(hint)

        self.matrix_table = QTableWidget(0, 0)
        self.matrix_table.cellClicked.connect(self._on_cell_clicked)
        layout.addWidget(self.matrix_table, 1)

    @staticmethod
    def _pair_key(a_id: int, b_id: int):
        return (min(a_id, b_id), max(a_id, b_id))

    def load_matrix(self, employees, departments, pair_states):
        self._all_emps = list(employees or [])
        self._pairs = {}
        for k, v in (pair_states or {}).items():
            if isinstance(k, tuple) and len(k) == 2:
                self._pairs[self._pair_key(int(k[0]), int(k[1]))] = dict(v)

        cur_dept = self.dept_filter_cb.currentText() or "Alle"
        self.dept_filter_cb.blockSignals(True)
        self.dept_filter_cb.clear()
        self.dept_filter_cb.addItem("Alle")
        for d in (departments or []):
            if d and d != "Alle":
                self.dept_filter_cb.addItem(d)
        idx = self.dept_filter_cb.findText(cur_dept)
        self.dept_filter_cb.setCurrentIndex(idx if idx >= 0 else 0)
        self.dept_filter_cb.blockSignals(False)
        self._apply_filter()

    def _apply_filter(self) -> None:
        sel = self.dept_filter_cb.currentText() or "Alle"
        if sel == "Alle":
            self._filtered_emps = list(self._all_emps)
        else:
            self._filtered_emps = [e for e in self._all_emps if (e.get("default_bereich") or "").strip() == sel]
        self._rebuild_grid()

    def _rebuild_grid(self) -> None:
        n = len(self._filtered_emps)
        labels = [f"{e.get('nachname')}, {e.get('vorname')}" for e in self._filtered_emps]
        self.matrix_table.blockSignals(True)
        self.matrix_table.setRowCount(n)
        self.matrix_table.setColumnCount(n)
        self.matrix_table.setVerticalHeaderLabels(labels)
        self.matrix_table.setHorizontalHeaderLabels(labels)

        for r in range(n):
            emp_r = self._filtered_emps[r]
            for c in range(n):
                emp_c = self._filtered_emps[c]
                it = QTableWidgetItem()
                it.setTextAlignment(Qt.AlignCenter)
                if r == c:
                    it.setText("—")
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    it.setBackground(QColor("#E2E8F0"))
                    it.setForeground(QColor("#64748B"))
                else:
                    info = self._pairs.get(self._pair_key(int(emp_r["id"]), int(emp_c["id"])), {"state": "ok", "reason": ""})
                    st = info.get("state") if info.get("state") in self.CYCLE_ORDER else "ok"
                    sym, bg, fg, desc = self.STATE_DISPLAY[st]
                    it.setText(sym)
                    it.setBackground(QColor(bg))
                    it.setForeground(QColor(fg))
                    it.setToolTip(f"{desc}{(' – ' + info['reason']) if info.get('reason') else ''}")
                self.matrix_table.setItem(r, c, it)

        self.matrix_table.blockSignals(False)
        self.matrix_table.resizeColumnsToContents()

    def _on_cell_clicked(self, row: int, col: int) -> None:
        if row == col or row >= len(self._filtered_emps) or col >= len(self._filtered_emps):
            return
        emp_a = self._filtered_emps[row]
        emp_b = self._filtered_emps[col]
        pkey = self._pair_key(int(emp_a["id"]), int(emp_b["id"]))
        cur = self._pairs.get(pkey, {"state": "ok", "reason": ""})
        cur_st = cur.get("state") if cur.get("state") in self.CYCLE_ORDER else "ok"
        next_st = self.CYCLE_ORDER[(self.CYCLE_ORDER.index(cur_st) + 1) % len(self.CYCLE_ORDER)]
        reason_txt = self.reason_edit.text().strip() or cur.get("reason") or ""
        self._pairs[pkey] = {"state": next_st, "reason": reason_txt, "a_id": pkey[0], "b_id": pkey[1]}
        self._rebuild_grid()

    def _emit_save(self) -> None:
        if not self._on_save_cell_cb:
            return
        rows = sorted({idx.row() for idx in self.matrix_table.selectedIndexes()})
        cols = sorted({idx.column() for idx in self.matrix_table.selectedIndexes()})
        if rows and cols and not (len(rows) == 1 and len(cols) == 1 and rows[0] == cols[0]):
            r, c = rows[0], cols[0]
            if r != c:
                a_id = int(self._filtered_emps[r]["id"])
                b_id = int(self._filtered_emps[c]["id"])
                pkey = self._pair_key(a_id, b_id)
                info = self._pairs.get(pkey, {"state": "ok", "reason": ""})
                info["reason"] = self.reason_edit.text().strip()
                self._pairs[pkey] = info
                self._on_save_cell_cb(pkey[0], pkey[1], info.get("state", "ok"), info.get("reason", ""))
                return
        for (a_id, b_id), info in self._pairs.items():
            self._on_save_cell_cb(a_id, b_id, info.get("state", "ok"), info.get("reason", ""))
