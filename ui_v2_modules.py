from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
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
    """Dienst- & Urlaubsplanung: Orientierungs-Vorplanung (Bereich/Unterabteilung + F/S/N) & freies Nachschieben/Verschieben."""

    def __init__(
        self,
        on_auto_propose_cb=None,
        on_manual_assign_cb=None,
        on_move_entry_cb=None,
        on_delete_entry_cb=None,
        on_filter_changed_cb=None,
        parent=None,
    ):
        super().__init__(parent)
        self._on_auto_propose_cb = on_auto_propose_cb
        self._on_manual_assign_cb = on_manual_assign_cb
        self._on_move_entry_cb = on_move_entry_cb
        self._on_delete_entry_cb = on_delete_entry_cb
        self._on_filter_changed_cb = on_filter_changed_cb
        self._subdepts_by_bereich: Dict[str, List[str]] = {}
        self._plan_rows: List[Dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Dienst- & Urlaubsplanung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        top = QHBoxLayout()
        self.plan_date = QDateEdit(QDate.currentDate())
        self.plan_date.setCalendarPopup(True)
        self.plan_date.dateChanged.connect(lambda _d: self._trigger_reload())

        self.shift_band_cb = QComboBox()
        self.shift_band_cb.addItem("Früh (F)", "F")
        self.shift_band_cb.addItem("Spät (S)", "S")
        self.shift_band_cb.addItem("Nacht (N)", "N")
        self.shift_band_cb.currentIndexChanged.connect(lambda _i: self._trigger_reload())

        self.bereich_cb = QComboBox()
        self.bereich_cb.addItem("Alle")
        self.bereich_cb.currentTextChanged.connect(self._on_bereich_changed)

        self.subdept_cb = QComboBox()
        self.subdept_cb.addItem("Alle")

        self.absence_type_cb = QComboBox()
        self.absence_type_cb.addItems(ABWESENHEITS_TYPEN)

        btn_auto = QPushButton("Vorplanung vorschlagen & übernehmen")
        btn_auto.clicked.connect(self._emit_auto_propose)

        top.addWidget(QLabel("Tag:"))
        top.addWidget(self.plan_date)
        top.addWidget(QLabel("Schicht:"))
        top.addWidget(self.shift_band_cb)
        top.addWidget(QLabel("Bereich:"))
        top.addWidget(self.bereich_cb)
        top.addWidget(QLabel("Unterabteilung:"))
        top.addWidget(self.subdept_cb)
        top.addWidget(btn_auto)
        layout.addLayout(top)

        manual_box = QGroupBox("Händisch nachschieben / zwischen Abteilungen verschieben (z. B. Fahrer oder Post → Hauptkasse)")
        m_row = QHBoxLayout(manual_box)
        self.manual_emp_cb = QComboBox()
        self.target_bereich_cb = QComboBox()
        self.target_bereich_cb.currentTextChanged.connect(self._on_target_bereich_changed)
        self.target_subdept_cb = QComboBox()
        self.target_subdept_cb.setEditable(True)

        btn_add_manual = QPushButton("Händisch einfügen")
        btn_add_manual.clicked.connect(self._emit_manual_assign)
        btn_move = QPushButton("Markierten Eintrag verschieben")
        btn_move.clicked.connect(self._emit_move_selected)
        btn_del = QPushButton("Aus Plan entfernen")
        btn_del.clicked.connect(self._emit_delete_selected)

        m_row.addWidget(QLabel("MA:"))
        m_row.addWidget(self.manual_emp_cb, 1)
        m_row.addWidget(QLabel("Ziel-Bereich:"))
        m_row.addWidget(self.target_bereich_cb)
        m_row.addWidget(QLabel("Ziel-Unterabteilung:"))
        m_row.addWidget(self.target_subdept_cb)
        m_row.addWidget(btn_add_manual)
        m_row.addWidget(btn_move)
        m_row.addWidget(btn_del)
        layout.addWidget(manual_box)

        hint = QLabel(
            "Bereich und Unterabteilung dienen bei der automatischen Vorplanung nur als Orientierung "
            "(inkl. F/S/N-Verfügbarkeit und Kompatibilitätsmatrix). Jeder Mitarbeitende kann jederzeit händisch "
            "dazugeschoben oder in eine andere Unterabteilung verschoben werden."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(hint)

        self.plan_table = QTableWidget(0, 7)
        self.plan_table.setHorizontalHeaderLabels([
            "Schicht",
            "Bereich",
            "Unterabteilung",
            "Personal-Nr.",
            "Mitarbeiter",
            "Stamm-Zuordnung",
            "Quelle / Hinweis",
        ])
        self.plan_table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.plan_table, 1)

    def configure_options(
        self,
        bereiche: List[str],
        subdepts_by_bereich: Dict[str, List[str]],
        employees: List[Dict[str, Any]],
    ) -> None:
        self._subdepts_by_bereich = dict(subdepts_by_bereich or {})

        cur_b = self.bereich_cb.currentText() or "Alle"
        self.bereich_cb.blockSignals(True)
        self.bereich_cb.clear()
        self.bereich_cb.addItem("Alle")
        for b in (bereiche or []):
            if b and b != "Alle":
                self.bereich_cb.addItem(b)
        idx = self.bereich_cb.findText(cur_b)
        self.bereich_cb.setCurrentIndex(idx if idx >= 0 else 0)
        self.bereich_cb.blockSignals(False)
        self._refresh_filter_subdepts()

        cur_tb = self.target_bereich_cb.currentText()
        self.target_bereich_cb.blockSignals(True)
        self.target_bereich_cb.clear()
        self.target_bereich_cb.addItems(bereiche or ["Bereich 1"])
        tidx = self.target_bereich_cb.findText(cur_tb)
        if tidx >= 0:
            self.target_bereich_cb.setCurrentIndex(tidx)
        self.target_bereich_cb.blockSignals(False)
        self._refresh_target_subdepts()

        cur_eid = self.manual_emp_cb.currentData()
        self.manual_emp_cb.clear()
        for e in (employees or []):
            stamm = f"{e.get('default_bereich') or ''}/{e.get('default_subdept') or ''}".strip("/")
            self.manual_emp_cb.addItem(
                f"{e.get('pos_nr') or ''} – {e.get('nachname')}, {e.get('vorname')} [{stamm}]".strip(" –"),
                e["id"],
            )
        if cur_eid is not None:
            eidx = self.manual_emp_cb.findData(cur_eid)
            if eidx >= 0:
                self.manual_emp_cb.setCurrentIndex(eidx)

    def _on_bereich_changed(self, _txt: str) -> None:
        self._refresh_filter_subdepts()
        self._trigger_reload()

    def _refresh_filter_subdepts(self) -> None:
        sel = self.bereich_cb.currentText() or "Alle"
        cur_s = self.subdept_cb.currentText() or "Alle"
        self.subdept_cb.blockSignals(True)
        self.subdept_cb.clear()
        self.subdept_cb.addItem("Alle")
        if sel == "Alle":
            seen: List[str] = []
            for lst in self._subdepts_by_bereich.values():
                for s in lst:
                    if s not in seen:
                        seen.append(s)
                        self.subdept_cb.addItem(s)
        else:
            for s in (self._subdepts_by_bereich.get(sel) or []):
                self.subdept_cb.addItem(s)
        idx = self.subdept_cb.findText(cur_s)
        self.subdept_cb.setCurrentIndex(idx if idx >= 0 else 0)
        self.subdept_cb.blockSignals(False)

    def _on_target_bereich_changed(self, _txt: str) -> None:
        self._refresh_target_subdepts()

    def _refresh_target_subdepts(self) -> None:
        sel = self.target_bereich_cb.currentText()
        self.target_subdept_cb.blockSignals(True)
        self.target_subdept_cb.clear()
        self.target_subdept_cb.addItem("")
        for s in (self._subdepts_by_bereich.get(sel) or []):
            self.target_subdept_cb.addItem(s)
        self.target_subdept_cb.blockSignals(False)

    def _trigger_reload(self) -> None:
        if self._on_filter_changed_cb:
            self._on_filter_changed_cb()

    def load_plan_rows(self, rows: List[Dict[str, Any]]) -> None:
        self._plan_rows = list(rows or [])
        self.plan_table.setRowCount(len(self._plan_rows))
        for r_idx, r in enumerate(self._plan_rows):
            stamm = f"{r.get('default_bereich') or ''}/{r.get('default_subdept') or ''}".strip("/")
            vals = [
                str(r.get("shift_band") or ""),
                str(r.get("bereich") or ""),
                str(r.get("subdept") or ""),
                str(r.get("pos_nr") or ""),
                f"{r.get('nachname') or ''}, {r.get('vorname') or ''}",
                stamm,
                str(r.get("note") or r.get("source") or ""),
            ]
            for c_idx, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, r.get("id"))
                self.plan_table.setItem(r_idx, c_idx, it)
        self.plan_table.resizeColumnsToContents()

    def _emit_auto_propose(self) -> None:
        if self._on_auto_propose_cb:
            self._on_auto_propose_cb(
                self.plan_date.date().toString("yyyy-MM-dd"),
                self.shift_band_cb.currentData() or "F",
                self.bereich_cb.currentText() or "Alle",
                "" if self.subdept_cb.currentText() == "Alle" else self.subdept_cb.currentText(),
            )

    def _emit_manual_assign(self) -> None:
        eid = self.manual_emp_cb.currentData()
        if self._on_manual_assign_cb and eid is not None:
            self._on_manual_assign_cb(
                self.plan_date.date().toString("yyyy-MM-dd"),
                self.shift_band_cb.currentData() or "F",
                int(eid),
                self.target_bereich_cb.currentText(),
                self.target_subdept_cb.currentText().strip(),
            )

    def _emit_move_selected(self) -> None:
        if not self._on_move_entry_cb:
            return
        rows = sorted({idx.row() for idx in self.plan_table.selectedIndexes()})
        if not rows or rows[0] >= len(self._plan_rows):
            return
        rec = self._plan_rows[rows[0]]
        self._on_move_entry_cb(
            rec,
            self.target_bereich_cb.currentText(),
            self.target_subdept_cb.currentText().strip(),
        )

    def _emit_delete_selected(self) -> None:
        if not self._on_delete_entry_cb:
            return
        rows = sorted({idx.row() for idx in self.plan_table.selectedIndexes()})
        if not rows:
            return
        it = self.plan_table.item(rows[0], 0)
        pid = it.data(Qt.UserRole) if it else None
        if pid:
            self._on_delete_entry_cb(int(pid))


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
        self._dirty_pairs = set()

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
        self._dirty_pairs = set()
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
        self._dirty_pairs.add(pkey)
        self._rebuild_grid()

    def _emit_save(self) -> None:
        if not self._on_save_cell_cb:
            return
        reason_override = self.reason_edit.text().strip()
        rows = sorted({idx.row() for idx in self.matrix_table.selectedIndexes()})
        cols = sorted({idx.column() for idx in self.matrix_table.selectedIndexes()})
        if rows and cols and not (len(rows) == 1 and len(cols) == 1 and rows[0] == cols[0]):
            r, c = rows[0], cols[0]
            if r != c and r < len(self._filtered_emps) and c < len(self._filtered_emps):
                a_id = int(self._filtered_emps[r]["id"])
                b_id = int(self._filtered_emps[c]["id"])
                pkey = self._pair_key(a_id, b_id)
                info = self._pairs.get(pkey, {"state": "ok", "reason": ""})
                if reason_override:
                    info["reason"] = reason_override
                self._pairs[pkey] = info
                self._dirty_pairs.discard(pkey)
                self._on_save_cell_cb(pkey[0], pkey[1], info.get("state", "ok"), info.get("reason", ""))
                return
        for pkey in list(self._dirty_pairs):
            info = self._pairs.get(pkey, {"state": "ok", "reason": ""})
            if reason_override:
                info["reason"] = reason_override
            self._dirty_pairs.discard(pkey)
            self._on_save_cell_cb(pkey[0], pkey[1], info.get("state", "ok"), info.get("reason", ""))


class PlanningV2WorkbenchWidget(QWidget):
    """Komplettes v2.2.0-Modul für Dienst- & Urlaubsplanung (Wochenvorschlag vs. Übernehmen, Schichtvorlagen/Hilfsschichten, Urlaub & Sperrzeiten)."""

    def __init__(self, repo, get_actor_cb, get_loc_cb, ensure_unlocked_cb, on_changed_cb, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.get_actor_cb = get_actor_cb
        self.get_loc_cb = get_loc_cb
        self.ensure_unlocked_cb = ensure_unlocked_cb
        self.on_changed_cb = on_changed_cb
        self._last_proposals: List[Dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 10)
        layout.setSpacing(8)

        title = QLabel("Dienst- & Urlaubsplanung")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        from PySide6.QtWidgets import QTabWidget, QMessageBox
        self._msg = QMessageBox
        tabs = QTabWidget()
        tabs.addTab(self._build_week_plan_tab(), "Wochenplanung & Vorschlag")
        tabs.addTab(self._build_shift_templates_tab(), "Schichtvorlagen & Hilfsschichten")
        tabs.addTab(self._build_leave_tab(), "Urlaub, Resturlaub & Sperrzeiten")
        layout.addWidget(tabs, 1)

    def _build_week_plan_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        self.wk_monday = QDateEdit(QDate.currentDate())
        self.wk_monday.setCalendarPopup(True)
        self.wk_shift_cb = QComboBox()
        self.wk_bereich_cb = QComboBox()
        btn_prev = QPushButton("Vorschlag erzeugen")
        btn_prev.clicked.connect(self._on_preview_week)
        btn_commit = QPushButton("Übernehmen")
        btn_commit.clicked.connect(self._on_commit_week)
        top.addWidget(QLabel("Wochenstart (Mo):"))
        top.addWidget(self.wk_monday)
        top.addWidget(QLabel("Schicht / Hilfsschicht:"))
        top.addWidget(self.wk_shift_cb)
        top.addWidget(QLabel("Bereich:"))
        top.addWidget(self.wk_bereich_cb)
        top.addWidget(btn_prev)
        top.addWidget(btn_commit)
        top.addStretch()
        v.addLayout(top)

        self.ub_table = QTableWidget(1, 7)
        self.ub_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ub_table.setMaximumHeight(86)
        self.ub_table.cellClicked.connect(self._on_ub_day_clicked)
        self.ub_detail_lbl = QLabel("Klick auf einen Tageswert (z. B. 3/1..3 oder UB) zeigt die zugeordneten Personen.")
        self.ub_detail_lbl.setWordWrap(True)
        self.ub_detail_lbl.setStyleSheet("color: #334155; font-size: 12px; font-weight: 600;")
        v.addWidget(self.ub_table)
        v.addWidget(self.ub_detail_lbl)

        self.prop_table = QTableWidget(0, 6)
        self.prop_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.prop_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.prop_table.setHorizontalHeaderLabels(["Datum", "Schicht", "Personal-Nr.", "Mitarbeiter", "Zeitfenster", "Status / Hinweis"])
        self.prop_table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.prop_table, 1)
        return w

    def _build_shift_templates_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        form = QFormLayout()
        self.st_code = QLineEdit()
        self.st_code.setPlaceholderText("z. B. F, S, N oder H1")
        self.st_name = QLineEdit()
        self.st_name.setPlaceholderText("z. B. Frühschicht oder Hilfsschicht Vormittag")
        self.st_bereich = QComboBox()
        self.st_bereich.setEditable(True)
        self.st_start = QLineEdit("06:00")
        self.st_end = QLineEdit("14:00")
        self.st_min = QSpinBox()
        self.st_min.setRange(0, 50)
        self.st_min.setValue(1)
        self.st_max = QSpinBox()
        self.st_max.setRange(1, 50)
        self.st_max.setValue(3)
        self._editing_shift_def_id: Optional[int] = None
        self._shift_defs_cache: List[Dict[str, Any]] = []
        self.st_helper = QCheckBox("Als frei definierbare Hilfsschicht kennzeichnen")
        self.st_day_chks: Dict[str, QCheckBox] = {}
        days_row = QHBoxLayout()
        for dk, dlbl in [("mo", "Mo"), ("di", "Di"), ("mi", "Mi"), ("do", "Do"), ("fr", "Fr"), ("sa", "Sa"), ("so", "So")]:
            cb = QCheckBox(dlbl)
            cb.setChecked(True)
            self.st_day_chks[dk] = cb
            days_row.addWidget(cb)
        days_row.addStretch()
        form.addRow("Kürzel*:", self.st_code)
        form.addRow("Bezeichnung*:", self.st_name)
        form.addRow("Bereich (leer = alle):", self.st_bereich)
        form.addRow("Start (HH:MM):", self.st_start)
        form.addRow("Ende (HH:MM, inkl. Nacht):", self.st_end)
        form.addRow("Min. Besetzung (UB darunter):", self.st_min)
        form.addRow("Max. Besetzung:", self.st_max)
        form.addRow("Einsatztage (Mo–So):", days_row)
        form.addRow("", self.st_helper)
        v.addLayout(form)

        row = QHBoxLayout()
        self.btn_save_st = QPushButton("Schichtvorlage speichern")
        self.btn_save_st.clicked.connect(self._on_save_shift_def)
        btn_clear_st = QPushButton("Neu / Leeren")
        btn_clear_st.clicked.connect(self._clear_shift_def_form)
        btn_del = QPushButton("Ausgewählte Vorlage löschen")
        btn_del.clicked.connect(self._on_delete_shift_def)
        row.addWidget(self.btn_save_st)
        row.addWidget(btn_clear_st)
        row.addWidget(btn_del)
        row.addStretch()
        v.addLayout(row)

        self.st_table = QTableWidget(0, 7)
        self.st_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.st_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.st_table.setHorizontalHeaderLabels(["Kürzel", "Bezeichnung", "Bereich", "Zeit", "Min / Max", "Tage", "Typ"])
        self.st_table.horizontalHeader().setStretchLastSection(True)
        self.st_table.cellDoubleClicked.connect(self._on_shift_def_double_click)
        v.addWidget(self.st_table, 1)
        return w

    def _build_leave_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        form = QFormLayout()
        self.lv_emp = QComboBox()
        self.lv_type = QComboBox()
        self.lv_type.addItems(["U", "K", "Frei"])
        self.lv_from = QDateEdit(QDate.currentDate())
        self.lv_from.setCalendarPopup(True)
        self.lv_to = QDateEdit(QDate.currentDate())
        self.lv_to.setCalendarPopup(True)
        self.lv_status = QComboBox()
        self.lv_status.addItems(["beantragt", "genehmigt", "abgelehnt"])
        self.lv_note = QLineEdit()
        from PySide6.QtWidgets import QDoubleSpinBox
        self.lv_carryover_spin = QDoubleSpinBox()
        self.lv_carryover_spin.setRange(0.0, 60.0)
        self.lv_carryover_spin.setSingleStep(0.5)
        self.lv_carryover_spin.setDecimals(1)
        self.lv_carryover_spin.setSuffix(" AT")
        self.lv_allow_carryover_chk = QCheckBox("Resturlaub-Übertrag erlaubt")
        self.lv_allow_carryover_chk.setChecked(True)
        btn_save_co = QPushButton("Übertrag speichern")
        btn_save_co.clicked.connect(self._on_save_carryover)
        co_row = QHBoxLayout()
        co_row.addWidget(self.lv_carryover_spin)
        co_row.addWidget(self.lv_allow_carryover_chk)
        co_row.addWidget(btn_save_co)
        co_row.addStretch()
        form.addRow("Mitarbeiter:", self.lv_emp)
        form.addRow("Art (U / K / Frei):", self.lv_type)
        form.addRow("Von:", self.lv_from)
        form.addRow("Bis:", self.lv_to)
        form.addRow("Status:", self.lv_status)
        form.addRow("Resturlaub-Übertrag:", co_row)
        form.addRow("Hinweis:", self.lv_note)
        v.addLayout(form)

        row = QHBoxLayout()
        btn_add_lv = QPushButton("Urlaub / Abwesenheit speichern")
        btn_add_lv.clicked.connect(self._on_save_leave)
        btn_app = QPushButton("Markierten Antrag genehmigen")
        btn_app.clicked.connect(lambda: self._on_set_leave_status("genehmigt"))
        btn_blk = QPushButton("Sperrzeit für Zeitraum setzen")
        btn_blk.clicked.connect(self._on_add_block)
        row.addWidget(btn_add_lv)
        row.addWidget(btn_app)
        row.addWidget(btn_blk)
        row.addStretch()
        v.addLayout(row)

        self.lv_table = QTableWidget(0, 7)
        self.lv_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.lv_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.lv_table.setHorizontalHeaderLabels(["Mitarbeiter", "Art", "Von", "Bis", "AT", "Resturlaub", "Status"])
        self.lv_table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.lv_table, 1)
        return w

    def reload_all(self) -> None:
        depts = ["Alle"] + self.repo.get_department_names()
        cur_b = self.wk_bereich_cb.currentText()
        self.wk_bereich_cb.clear()
        self.wk_bereich_cb.addItems(depts)
        if cur_b in depts:
            self.wk_bereich_cb.setCurrentText(cur_b)

        self.st_bereich.clear()
        self.st_bereich.addItem("")
        self.st_bereich.addItems(self.repo.get_department_names())

        sdefs = self.repo.list_shift_definitions()
        cur_s = self.wk_shift_cb.currentData()
        self.wk_shift_cb.clear()
        for sd in sdefs:
            tag = " [Hilfsschicht]" if sd.get("is_helper") else ""
            self.wk_shift_cb.addItem(f"{sd['code']} – {sd['name']} ({sd['start_hhmm']}-{sd['end_hhmm']}){tag}", sd["code"])
        if cur_s:
            idx = self.wk_shift_cb.findData(cur_s)
            if idx >= 0:
                self.wk_shift_cb.setCurrentIndex(idx)

        self._shift_defs_cache = list(sdefs)
        self.st_table.setRowCount(len(sdefs))
        for r_i, sd in enumerate(sdefs):
            d_list = [d.strip().lower() for d in str(sd.get("active_days") or "mo,di,mi,do,fr,sa,so").split(",") if d.strip()]
            if d_list == ["mo", "di", "mi", "do", "fr", "sa", "so"]:
                days_txt = "Mo–So"
            elif d_list == ["mo", "di", "mi", "do", "fr"]:
                days_txt = "Mo–Fr"
            else:
                days_txt = ",".join(x.capitalize() for x in d_list)
            vals = [
                str(sd["code"]),
                str(sd["name"]),
                str(sd.get("bereich") or "Alle"),
                f"{sd['start_hhmm']}–{sd['end_hhmm']}",
                f"{sd['min_crew']} / {sd['max_crew']}",
                days_txt,
                "Hilfsschicht" if sd.get("is_helper") else "Regelschicht",
            ]
            for c_i, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, sd.get("id"))
                self.st_table.setItem(r_i, c_i, it)
        self.st_table.resizeColumnsToContents()

        emps = self.repo.list_employees(include_inactive=False, location_filter=self.get_loc_cb())
        self.lv_emp.clear()
        for e in emps:
            self.lv_emp.addItem(f"{e.get('pos_nr') or ''} – {e['nachname']}, {e['vorname']}".strip(" –"), e["id"])

        lvs = self.repo.list_leave_requests(location_filter=self.get_loc_cb())
        self.lv_table.setRowCount(len(lvs))
        for r_i, lv in enumerate(lvs):
            vals = [
                f"{lv['nachname']}, {lv['vorname']}",
                str(lv["leave_type"]),
                str(lv["date_from"]),
                str(lv["date_to"]),
                f"{float(lv['days_count']):.0f}",
                f"{float(lv['remaining_leave_days']):.1f}",
                str(lv["status"]),
            ]
            for c_i, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, lv["id"])
                self.lv_table.setItem(r_i, c_i, it)
        self.lv_table.resizeColumnsToContents()

    def _on_preview_week(self) -> None:
        scode = self.wk_shift_cb.currentData() or "F"
        res = self.repo.generate_week_proposal(
            self.wk_monday.date().toString("yyyy-MM-dd"),
            scode,
            bereich=self.wk_bereich_cb.currentText() or "Alle",
            location_filter=self.get_loc_cb(),
        )
        self._last_proposals = list(res.get("proposals") or [])
        self._last_day_summaries = list(res.get("day_summaries") or [])
        sums = self._last_day_summaries
        self.ub_table.setHorizontalHeaderLabels([s["date"] for s in sums])
        for c_i, s in enumerate(sums):
            it = QTableWidgetItem(s["label"])
            it.setTextAlignment(Qt.AlignCenter)
            if s.get("is_inactive_day"):
                it.setBackground(QColor("#E2E8F0"))
                it.setForeground(QColor("#475569"))
            elif s["is_ub"]:
                it.setBackground(QColor("#7F1D1D"))
                it.setForeground(QColor("#FFFFFF"))
            else:
                it.setBackground(QColor("#DCFCE7"))
                it.setForeground(QColor("#14532D"))
            self.ub_table.setItem(0, c_i, it)
        self.ub_table.resizeColumnsToContents()

        self.prop_table.setRowCount(len(self._last_proposals))
        for r_i, p in enumerate(self._last_proposals):
            vals = [
                str(p["plan_date"]),
                str(p["shift_band"]),
                str(p["pos_nr"]),
                str(p["employee_name"]),
                f"{p['cover_start']}–{p['cover_end']}",
                str(p["note"]),
            ]
            for c_i, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                if p.get("coverage_state") == "partial":
                    it.setBackground(QColor("#FEF08A"))
                    it.setForeground(QColor("#713F12"))
                self.prop_table.setItem(r_i, c_i, it)
        self.prop_table.resizeColumnsToContents()


    def _on_ub_day_clicked(self, _row: int, col: int) -> None:
        sums = getattr(self, "_last_day_summaries", []) or []
        if col < 0 or col >= len(sums):
            return
        s = sums[col]
        ds = str(s.get("date") or "")
        scode = str(s.get("shift_code") or "")
        ber = self.wk_bereich_cb.currentText() or "Alle"
        saved = [
            r for r in self.repo.list_shift_plan_entries(ds, shift_band=scode, location_filter=self.get_loc_cb())
            if ber == "Alle" or (r.get("bereich") or "") == ber
        ]
        proposed = [p for p in (self._last_proposals or []) if str(p.get("plan_date") or "") == ds]

        lines: List[str] = []
        for r in saved:
            nm = f"{r.get('nachname') or ''}, {r.get('vorname') or ''}".strip(", ")
            cs, ce = str(r.get("cover_start") or ""), str(r.get("cover_end") or "")
            win_txt = f" ({cs}-{ce})" if (cs or ce) else ""
            lines.append(f"{nm}{win_txt} [gespeichert]")
        saved_eids = {int(r["employee_id"]) for r in saved if r.get("employee_id") is not None}
        for p in proposed:
            if int(p["employee_id"]) in saved_eids:
                continue
            nm = str(p.get("employee_name") or "")
            cs, ce = str(p.get("cover_start") or ""), str(p.get("cover_end") or "")
            win_txt = f" ({cs}-{ce})" if (cs or ce) else ""
            tag = "Teilabdeckung" if p.get("coverage_state") == "partial" else "Vorschlag"
            lines.append(f"{nm}{win_txt} [{tag}]")

        who = ", ".join(lines) if lines else "Keine Personen eingeplant"
        ub_note = " — UNTERBESETZUNG (UB)!" if s.get("is_ub") else ""
        self.ub_detail_lbl.setText(f"{ds} ({scode}) · {s.get('label')}{ub_note}: {who}")

    def _on_commit_week(self) -> None:
        if not self.ensure_unlocked_cb():
            return
        ok, msg, _ = self.repo.commit_week_proposal(self.get_actor_cb(), self._last_proposals)
        (self._msg.information if ok else self._msg.warning)(self, "Wochenplanung übernehmen", msg)
        if ok:
            self.on_changed_cb()

    def _clear_shift_def_form(self) -> None:
        self._editing_shift_def_id = None
        self.st_code.clear()
        self.st_name.clear()
        self.st_bereich.setCurrentText("")
        self.st_start.setText("06:00")
        self.st_end.setText("14:00")
        self.st_min.setValue(1)
        self.st_max.setValue(3)
        self.st_helper.setChecked(False)
        for cb in self.st_day_chks.values():
            cb.setChecked(True)
        self.btn_save_st.setText("Schichtvorlage speichern")

    def _on_shift_def_double_click(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._shift_defs_cache):
            sd = self._shift_defs_cache[row]
            did = sd.get("id")
            self._editing_shift_def_id = int(did) if did else None
            self.st_code.setText(str(sd.get("code") or ""))
            self.st_name.setText(str(sd.get("name") or ""))
            self.st_bereich.setCurrentText(str(sd.get("bereich") or ""))
            self.st_start.setText(str(sd.get("start_hhmm") or "06:00"))
            self.st_end.setText(str(sd.get("end_hhmm") or "14:00"))
            self.st_min.setValue(int(sd.get("min_crew") or 1))
            self.st_max.setValue(int(sd.get("max_crew") or 3))
            self.st_helper.setChecked(bool(sd.get("is_helper")))
            d_set = {d.strip().lower() for d in str(sd.get("active_days") or "mo,di,mi,do,fr,sa,so").split(",") if d.strip()}
            for dk, cb in self.st_day_chks.items():
                cb.setChecked(dk in d_set)
            self.btn_save_st.setText("Schichtvorlage aktualisieren" if self._editing_shift_def_id else "Schichtvorlage speichern")

    def _on_save_shift_def(self) -> None:
        if not self.ensure_unlocked_cb():
            return
        sel_days = [dk for dk, cb in self.st_day_chks.items() if cb.isChecked()]
        ok, msg = self.repo.save_shift_definition(
            self.get_actor_cb(),
            {
                "code": self.st_code.text(),
                "name": self.st_name.text(),
                "bereich": self.st_bereich.currentText(),
                "start_hhmm": self.st_start.text(),
                "end_hhmm": self.st_end.text(),
                "min_crew": self.st_min.value(),
                "max_crew": self.st_max.value(),
                "is_helper": self.st_helper.isChecked(),
                "active_days": sel_days,
            },
            def_id=self._editing_shift_def_id,
        )
        (self._msg.information if ok else self._msg.warning)(self, "Schichtvorlage", msg)
        if ok:
            self._clear_shift_def_form()
            self.reload_all()
            self.on_changed_cb()

    def _on_delete_shift_def(self) -> None:
        if not self.ensure_unlocked_cb():
            return
        rows = sorted({i.row() for i in self.st_table.selectedIndexes()})
        if not rows:
            return
        did = self.st_table.item(rows[0], 0).data(Qt.UserRole)
        if did:
            ok, msg = self.repo.delete_shift_definition(self.get_actor_cb(), int(did))
            (self._msg.information if ok else self._msg.warning)(self, "Schichtvorlage", msg)
            self.reload_all()


    def _on_save_carryover(self) -> None:
        if not self.ensure_unlocked_cb():
            return
        eid = self.lv_emp.currentData()
        if eid is None:
            return
        ok, msg = self.repo.set_leave_carryover(
            self.get_actor_cb(),
            int(eid),
            float(self.lv_carryover_spin.value()),
            allow_carryover=self.lv_allow_carryover_chk.isChecked(),
        )
        (self._msg.information if ok else self._msg.warning)(self, "Resturlaub-Übertrag", msg)
        if ok:
            self.reload_all()
            self.on_changed_cb()

    def _on_save_leave(self) -> None:
        if not self.ensure_unlocked_cb():
            return
        eid = self.lv_emp.currentData()
        if eid is None:
            return
        ok, msg = self.repo.save_leave_request(
            self.get_actor_cb(),
            int(eid),
            self.lv_type.currentText(),
            self.lv_from.date().toString("yyyy-MM-dd"),
            self.lv_to.date().toString("yyyy-MM-dd"),
            status=self.lv_status.currentText(),
            note=self.lv_note.text(),
        )
        (self._msg.information if ok else self._msg.warning)(self, "Urlaubsplanung", msg)
        if ok:
            self.reload_all()
            self.on_changed_cb()

    def _on_set_leave_status(self, new_status: str) -> None:
        if not self.ensure_unlocked_cb():
            return
        rows = sorted({i.row() for i in self.lv_table.selectedIndexes()})
        if not rows:
            return
        rid = self.lv_table.item(rows[0], 0).data(Qt.UserRole)
        if rid:
            ok, msg = self.repo.update_leave_status(self.get_actor_cb(), int(rid), new_status)
            (self._msg.information if ok else self._msg.warning)(self, "Urlaubsplanung", msg)
            self.reload_all()

    def _on_add_block(self) -> None:
        if not self.ensure_unlocked_cb():
            return
        ok, msg = self.repo.add_leave_block_period(
            self.get_actor_cb(),
            self.wk_bereich_cb.currentText() or "Alle",
            self.lv_from.date().toString("yyyy-MM-dd"),
            self.lv_to.date().toString("yyyy-MM-dd"),
            self.lv_note.text() or "Sperrzeit",
        )
        (self._msg.information if ok else self._msg.warning)(self, "Urlaubssperrzeit", msg)
